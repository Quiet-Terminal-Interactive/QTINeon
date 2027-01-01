import { NeonConfig } from "./_config";
import { Lifecycle } from "./_lifecycle";
import { log } from "./_log";
import { RateLimiter } from "./_rate_limiter";
import { Peer, SessionManager } from "./_session";
import { Address, NeonSocket, addressKey } from "./_socket";
import {
  ConnectAcceptPayload,
  ConnectDenyPayload,
  ConnectRequestPayload,
  HostRegisterPayload,
  NeonPacket,
  PacketType,
  PingPayload,
  ReconnectRequestPayload,
  makePacket,
  serializePacket,
} from "./_protocol";

interface PendingConnection {
  readonly sessionId: number;
  readonly address: Address;
  readonly requestedAtMs: number;
}

interface PendingReconnect {
  readonly sessionId: number;
  readonly clientId: number;
  readonly address: Address;
  readonly requestedAtMs: number;
}

function reconnectKey(sessionId: number, clientId: number): string {
  return `${sessionId}:${clientId}`;
}

/**
 * UDP relay server for the Neon multiplayer protocol.
 *
 * A relay routes packets between session hosts and clients. It manages session membership,
 * enforces per-source rate limits, mediates the connect and reconnect handshakes, and evicts
 * silent peers. It never interprets game packets. The exact behaviour is specified in
 * ARCHITECTURE.md and is the same in every QTI Neon implementation.
 *
 * ```ts
 * const relay = new NeonRelay("0.0.0.0", new NeonConfig());
 * void relay.startAndRun(); // resolves when the relay stops
 * // ... later ...
 * await relay.stop();
 * ```
 *
 * Subclasses can intercept packets by overriding {@link NeonRelay.onPacket} and reply with
 * {@link NeonRelay.send}.
 */
export class NeonRelay extends Lifecycle {
  private readonly config: NeonConfig;
  private readonly socket: NeonSocket;
  private readonly sessions = new SessionManager();
  private readonly rateLimiters = new Map<string, RateLimiter>();
  private readonly pendingConnections = new Map<string, PendingConnection>();
  private readonly pendingBySession = new Map<number, Address[]>();
  private readonly pendingReconnects = new Map<string, PendingReconnect>();
  private lastCleanupMs = Date.now();

  /**
   * Creates a relay bound to `bindAddress` (an IP address or host name, e.g. `"0.0.0.0"`) on
   * `config.relayPort`. A bind failure is reported by {@link NeonRelay.start}.
   */
  constructor(bindAddress: string, config: NeonConfig = new NeonConfig()) {
    super();
    this.config = config;
    this.socket = new NeonSocket({ address: bindAddress, port: config.relayPort }, config);
    this.socket.waitBound().catch(() => { });
  }

  protected async doStart(): Promise<void> {
    await this.socket.waitBound();
    if (this.config.isDtlsEnabled) this.socket.enableServerDtls(this.config.dtlsConfig!);
    log.info(`NeonRelay started on port ${this.socket.localAddress().port}`);
  }

  protected async doStop(): Promise<void> {
    this.socket.close();
  }

  /** Starts the relay and runs its loop. Resolves when the relay stops. */
  async startAndRun(): Promise<void> {
    await this.start();
    await this.loop(
      this.config.relayMainLoopSleepMs,
      () => {
        this.processPackets();
        this.performCleanup(Date.now());
      },
      (e) => log.warn(`Unexpected error in relay loop; continuing: ${String(e)}`)
    );
  }

  /** Returns the local address the relay is bound to. */
  localAddress(): Address {
    return this.socket.localAddress();
  }

  /** Stops the relay if it is running, otherwise just closes its socket. */
  async close(): Promise<void> {
    if (this.isRunning) await this.stop();
    else this.socket.close();
  }

  /**
   * Called for every packet that passes rate limiting, before the relay's default handling. The
   * default implementation does nothing.
   *
   * @returns `true` to consume the packet and skip default handling.
   */
  protected onPacket(_packet: NeonPacket, _source: Address): boolean {
    return false;
  }

  /** Sends a packet to `dest`, encrypting it if a DTLS session with that address exists. */
  protected send(packet: NeonPacket, dest: Address): void {
    this.socket.sendPacket(packet, dest);
  }

  private processPackets(): void {
    for (; ;) {
      const received = this.socket.receivePacket();
      if (!received) return;
      const { packet, source } = received;
      const now = Date.now();
      const key = addressKey(source);
      let limiter = this.rateLimiters.get(key);
      if (!limiter) {
        if (this.rateLimiters.size >= this.config.maxRateLimiters) {
          log.debug(`Rate limiter capacity reached; packet discarded from ${key}`);
          continue;
        }
        limiter = new RateLimiter(this.config.maxPacketsPerSecond, now);
        this.rateLimiters.set(key, limiter);
      }
      if (!limiter.allowPacket(now)) {
        log.debug(`Rate limited: ${key}`);
        continue;
      }
      this.sessions.touch(source, now);
      this.handlePacket(packet, source, now);
    }
  }

  private handlePacket(packet: NeonPacket, source: Address, now: number): void {
    if (this.onPacket(packet, source)) return;
    const p = packet.payload;
    switch (packet.header.packetType) {
      case PacketType.HOST_REGISTER:
        return this.handleHostRegister(p as HostRegisterPayload, source, now);
      case PacketType.CONNECT_REQUEST:
        return this.handleConnectRequest(p as ConnectRequestPayload, packet, source, now);
      case PacketType.CONNECT_ACCEPT:
        return this.handleConnectAccept(p as ConnectAcceptPayload, packet, source, now);
      case PacketType.CONNECT_DENY:
        return this.handleConnectDeny(p as ConnectDenyPayload, packet, source);
      case PacketType.RECONNECT_REQUEST:
        return this.handleReconnectRequest(p as ReconnectRequestPayload, packet, source, now);
      case PacketType.DISCONNECT_NOTICE:
        return this.handleDisconnectNotice(packet, source);
      default:
        return this.routePacket(packet, source);
    }
  }

  private handleHostRegister(req: HostRegisterPayload, source: Address, now: number): void {
    const sid = req.sessionId;
    if (sid <= 0) {
      log.warn(`Rejected HOST_REGISTER: invalid sessionId=${sid}`);
      return;
    }
    const existing = this.sessions.host(sid);
    if (existing && addressKey(existing.address) !== addressKey(source)) {
      this.sendDeny(source, "Session already exists");
      return;
    }
    if (!existing) {
      const other = this.sessions.peerAt(source);
      if (other) this.removeMember(other, 0);
      this.sessions.registerHost(sid, source, now);
      log.info(`Host registered for session ${sid} from ${addressKey(source)}`);
    }
    this.socket.sendPacket(
      makePacket(PacketType.CONNECT_ACCEPT, 0, 0, 1, { clientId: 1, sessionId: sid, token: req.hostToken }),
      source
    );
  }

  private handleConnectRequest(req: ConnectRequestPayload, packet: NeonPacket, source: Address, now: number): void {
    if (this.isHostAddress(source)) return;
    const sid = req.sessionId;
    const host = this.sessions.host(sid);
    if (!host) {
      this.sendDeny(source, "Session not found");
      return;
    }
    const key = addressKey(source);
    if (this.pendingConnections.has(key)) return;
    if (this.sessions.totalClients() >= this.config.maxTotalConnections) {
      this.sendDeny(source, "Relay full");
      return;
    }
    if (this.sessions.clientCount(sid) >= this.config.maxClientsPerSession) {
      this.sendDeny(source, "Session full");
      return;
    }
    if (this.pendingConnections.size >= this.config.maxPendingConnections) {
      this.sendDeny(source, "Relay busy");
      return;
    }
    this.pendingConnections.set(key, { sessionId: sid, address: source, requestedAtMs: now });
    let queue = this.pendingBySession.get(sid);
    if (!queue) {
      queue = [];
      this.pendingBySession.set(sid, queue);
    }
    queue.push(source);
    this.socket.sendPacket(makePacket(PacketType.CONNECT_REQUEST, packet.header.sequence, 0, 1, req), host.address);
  }

  private handleConnectAccept(accept: ConnectAcceptPayload, packet: NeonPacket, source: Address, now: number): void {
    const sid = accept.sessionId;
    const cid = accept.clientId;
    const host = this.sessions.host(sid);
    if (!host || addressKey(host.address) !== addressKey(source)) {
      log.debug(`Ignoring CONNECT_ACCEPT from non-host ${addressKey(source)}`);
      return;
    }
    if (cid < 2 || cid > 254) return;
    const forward = makePacket(PacketType.CONNECT_ACCEPT, packet.header.sequence, 1, cid, accept);

    const rkey = reconnectKey(sid, cid);
    const reconnect = this.pendingReconnects.get(rkey);
    if (reconnect) {
      this.pendingReconnects.delete(rkey);
      this.sessions.bind(sid, cid, reconnect.address, now);
      this.socket.sendPacket(forward, reconnect.address);
      log.info(`Reconnect confirmed: client ${cid} session ${sid}`);
      return;
    }

    const clientAddr = this.popPending(sid);
    if (!clientAddr) {
      log.warn(`CONNECT_ACCEPT for session ${sid} but no pending clients`);
      return;
    }
    this.sessions.bind(sid, cid, clientAddr, now);
    this.socket.sendPacket(forward, clientAddr);
    log.info(`Client ${cid} joined session ${sid}`);
  }

  private handleConnectDeny(deny: ConnectDenyPayload, packet: NeonPacket, source: Address): void {
    const sender = this.sessions.peerAt(source);
    if (!sender || !sender.isHost) return;
    const sid = sender.sessionId;
    const dest = packet.header.destinationId;
    if (dest >= 2 && dest <= 254) {
      const rkey = reconnectKey(sid, dest);
      const reconnect = this.pendingReconnects.get(rkey);
      if (reconnect) {
        this.pendingReconnects.delete(rkey);
        this.socket.sendPacket(
          makePacket(PacketType.CONNECT_DENY, packet.header.sequence, 1, dest, deny),
          reconnect.address
        );
        return;
      }
    }
    const clientAddr = this.popPending(sid);
    if (clientAddr) {
      this.socket.sendPacket(makePacket(PacketType.CONNECT_DENY, packet.header.sequence, 1, 0, deny), clientAddr);
    }
  }

  private handleReconnectRequest(req: ReconnectRequestPayload, packet: NeonPacket, source: Address, now: number): void {
    if (this.isHostAddress(source)) return;
    const sid = req.sessionId;
    const host = this.sessions.host(sid);
    if (!host) {
      this.sendDeny(source, "Session not found");
      return;
    }
    const rkey = reconnectKey(sid, req.previousClientId);
    const isNew = !this.pendingReconnects.has(rkey);
    if (isNew && this.pendingReconnects.size >= this.config.maxPendingConnections) {
      this.sendDeny(source, "Relay busy");
      return;
    }
    this.pendingReconnects.set(rkey, {
      sessionId: sid,
      clientId: req.previousClientId,
      address: source,
      requestedAtMs: now,
    });
    if (isNew) {
      this.socket.sendPacket(
        makePacket(PacketType.RECONNECT_REQUEST, packet.header.sequence, req.previousClientId, 1, req),
        host.address
      );
    }
  }

  private handleDisconnectNotice(packet: NeonPacket, source: Address): void {
    const peer = this.sessions.peerAt(source);
    if (peer) this.removeMember(peer, packet.header.sequence);
    const key = addressKey(source);
    const pending = this.pendingConnections.get(key);
    if (pending) {
      this.pendingConnections.delete(key);
      this.discardPending(pending.sessionId, key);
    }
    for (const [rkey, r] of [...this.pendingReconnects]) {
      if (addressKey(r.address) === key) this.pendingReconnects.delete(rkey);
    }
    this.rateLimiters.delete(key);
    this.socket.removeDtlsSession(source);
  }

  private routePacket(packet: NeonPacket, source: Address): void {
    const sender = this.sessions.peerAt(source);
    if (!sender) {
      log.debug(`Unroutable from ${addressKey(source)}: not in any session`);
      return;
    }
    const { header } = packet;
    if (header.clientId !== sender.clientId) {
      log.debug(`Dropped packet with spoofed sender ID from ${addressKey(source)}`);
      return;
    }
    if (
      (header.packetType === PacketType.SESSION_CONFIG || header.packetType === PacketType.PACKET_TYPE_REGISTRY) &&
      !sender.isHost
    ) {
      return;
    }
    if (header.packetType === PacketType.PING && header.destinationId === 0) {
      const ping = packet.payload as PingPayload;
      this.socket.sendPacket(
        makePacket(PacketType.PONG, 0, 0, sender.clientId, { originalTimestamp: ping.timestamp }),
        source
      );
      return;
    }
    const data = serializePacket(packet);
    if (header.destinationId === 0) {
      for (const member of this.sessions.members(sender.sessionId)) {
        if (member !== sender) this.socket.send(data, member.address);
      }
      return;
    }
    const dest = this.sessions.member(sender.sessionId, header.destinationId);
    if (!dest || dest === sender) {
      log.debug(`Unroutable from ${addressKey(source)}: destination ${header.destinationId} not found`);
      return;
    }
    this.socket.send(data, dest.address);
  }

  /** Removes a member and tells the rest of its session; removing a host ends the session. */
  private removeMember(peer: Peer, sequence: number): void {
    const notice = serializePacket(
      makePacket(PacketType.DISCONNECT_NOTICE, sequence, peer.clientId, 0, { _tag: "disconnect" })
    );
    const members = this.sessions.members(peer.sessionId);
    if (peer.isHost) {
      const sid = peer.sessionId;
      this.sessions.removeSession(sid);
      this.pendingBySession.delete(sid);
      for (const [k, p] of [...this.pendingConnections]) if (p.sessionId === sid) this.pendingConnections.delete(k);
      for (const [k, r] of [...this.pendingReconnects]) if (r.sessionId === sid) this.pendingReconnects.delete(k);
      log.info(`Session ${sid} closed`);
    } else {
      this.sessions.remove(peer);
      log.info(`Client ${peer.clientId} left session ${peer.sessionId}`);
    }
    for (const member of members) {
      if (member !== peer) this.socket.send(notice, member.address);
    }
  }

  private isHostAddress(address: Address): boolean {
    return this.sessions.peerAt(address)?.isHost ?? false;
  }

  private popPending(sessionId: number): Address | undefined {
    const queue = this.pendingBySession.get(sessionId);
    if (!queue || queue.length === 0) return undefined;
    const addr = queue.shift()!;
    if (queue.length === 0) this.pendingBySession.delete(sessionId);
    this.pendingConnections.delete(addressKey(addr));
    return addr;
  }

  private discardPending(sessionId: number, key: string): void {
    const queue = this.pendingBySession.get(sessionId);
    if (!queue) return;
    const i = queue.findIndex((a) => addressKey(a) === key);
    if (i >= 0) queue.splice(i, 1);
    if (queue.length === 0) this.pendingBySession.delete(sessionId);
  }

  private sendDeny(dest: Address, reason: string): void {
    this.socket.sendPacket(makePacket(PacketType.CONNECT_DENY, 0, 0, 0, { reason }), dest);
  }

  private performCleanup(now: number): void {
    if (now - this.lastCleanupMs < this.config.relayCleanupIntervalMs) return;
    this.lastCleanupMs = now;
    const timeout = this.config.relayClientTimeoutMs;
    this.socket.expireDtlsSessions(timeout);

    for (const peer of this.sessions.stalePeers(now, timeout)) {
      if (this.sessions.peerAt(peer.address) === peer) {
        log.info(`Evicting silent ${peer.isHost ? "host" : `client ${peer.clientId}`} of session ${peer.sessionId}`);
        this.removeMember(peer, 0);
      }
    }
    for (const [key, p] of [...this.pendingConnections]) {
      if (now - p.requestedAtMs > timeout) {
        this.pendingConnections.delete(key);
        this.discardPending(p.sessionId, key);
      }
    }
    for (const [key, r] of [...this.pendingReconnects]) {
      if (now - r.requestedAtMs > timeout) this.pendingReconnects.delete(key);
    }
    for (const [key, l] of [...this.rateLimiters]) {
      if (now - l.lastAccessMs > timeout) this.rateLimiters.delete(key);
    }
  }
}
