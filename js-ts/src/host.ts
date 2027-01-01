import { randomBytes } from "crypto";
import { AckTracker, DuplicateFilter } from "./_ack";
import { NeonConfig } from "./_config";
import { Lifecycle } from "./_lifecycle";
import { log } from "./_log";
import { GamePacketRegistry } from "./_registry";
import { Address, NeonSocket, parseAddress, splitAddress } from "./_socket";
import {
  AckPayload,
  ConnectAcceptPayload,
  ConnectDenyPayload,
  ConnectRequestPayload,
  GamePacketPayload,
  NeonPacket,
  PacketType,
  PingPayload,
  ReconnectRequestPayload,
  VERSION,
  buildHeader,
  isValidName,
  makePacket,
} from "./_protocol";

/** Called with `(packetType, senderId, payload, sequence)` for each game packet. */
export type GamePacketCallback = (packetType: number, senderId: number, payload: Buffer, sequence: number) => void;

interface Client {
  readonly name: string;
  readonly token: bigint;
}

interface ReservedClient extends Client {
  readonly disconnectedAtMs: number;
}

function newToken(): bigint {
  for (; ;) {
    const token = randomBytes(8).readBigUInt64LE(0);
    if (token !== 0n) return token;
  }
}

/**
 * Session host for the Neon multiplayer protocol.
 *
 * The host registers a session with the relay, admits clients (assigning client IDs and reconnect
 * tokens), delivers SESSION_CONFIG reliably, answers pings, and hands game packets to the
 * application. Its behaviour is the same in every QTI Neon implementation; see ARCHITECTURE.md.
 *
 * ```ts
 * const host = new NeonHost(42, "relay.example.com:7777", new NeonConfig());
 * host.setClientConnectCallback((id, name) => console.log(`${name} joined as ${id}`));
 * host.setUnhandledPacketCallback((type, from, payload, seq) => handle(type, from, payload));
 * void host.startAndRun(); // resolves when the host stops
 * ```
 */
export class NeonHost extends Lifecycle {
  private readonly config: NeonConfig;
  private readonly sessionIdValue: number;
  private readonly relayAddressText: string;
  private relayAddr: Address | null = null;
  private readonly socket: NeonSocket;
  private readonly configAcks: AckTracker;
  private readonly reliable: AckTracker;
  private readonly duplicates = new DuplicateFilter();
  private nextSequence = 0;
  private lastPingMs = 0;

  private readonly connected = new Map<number, Client>();
  private readonly reserved = new Map<number, ReservedClient>();

  private onClientConnect: ((clientId: number, name: string, sessionId: number) => void) | null = null;
  private onClientDeny: ((name: string, reason: string) => void) | null = null;
  private onClientDisconnect: ((clientId: number) => void) | null = null;
  private onPingReceived: ((clientId: number) => void) | null = null;
  private onUnhandledPacket: GamePacketCallback | null = null;
  private onDeliveryFailed: ((sequence: number) => void) | null = null;
  private gamePacketRegistry: GamePacketRegistry | null = null;

  /**
   * Creates a host for `sessionId`.
   *
   * @param sessionId session to register; must be positive
   * @param relayAddress relay address as `"host:port"`
   * @throws Error if `sessionId` is not positive or the address is malformed
   */
  constructor(sessionId: number, relayAddress: string, config: NeonConfig = new NeonConfig()) {
    super();
    if (!Number.isInteger(sessionId) || sessionId <= 0 || sessionId > 0x7fffffff) {
      throw new Error(`sessionId must be 1-2147483647, got ${sessionId}`);
    }
    splitAddress(relayAddress);
    this.sessionIdValue = sessionId;
    this.relayAddressText = relayAddress;
    this.config = config;
    this.configAcks = new AckTracker(config.hostAckTimeoutMs, config.hostMaxAckRetries);
    this.reliable = new AckTracker(config.reliablePacketTimeoutMs, config.reliablePacketMaxRetries);
    this.socket = new NeonSocket(undefined, config);
    this.socket.waitBound().catch(() => { });
  }

  /** Called with `(clientId, name, sessionId)` when a client joins or rejoins. */
  setClientConnectCallback(cb: ((clientId: number, name: string, sessionId: number) => void) | null): void {
    this.onClientConnect = cb;
  }

  /** Called with `(name, reason)` when the host denies a connection or reconnection by a known name. */
  setClientDenyCallback(cb: ((name: string, reason: string) => void) | null): void {
    this.onClientDeny = cb;
  }

  /** Called with the client ID when a client disconnects or the relay evicts it. */
  setClientDisconnectCallback(cb: ((clientId: number) => void) | null): void {
    this.onClientDisconnect = cb;
  }

  /** Called with the sender's client ID for every PING received from a client. */
  setPingReceivedCallback(cb: ((clientId: number) => void) | null): void {
    this.onPingReceived = cb;
  }

  /** Called with `(packetType, senderId, payload, sequence)` for every game packet (type `>= 0x10`). */
  setUnhandledPacketCallback(cb: GamePacketCallback | null): void {
    this.onUnhandledPacket = cb;
  }

  /** Called with the sequence number of a reliable packet that was never acknowledged. */
  setDeliveryFailedCallback(cb: ((sequence: number) => void) | null): void {
    this.onDeliveryFailed = cb;
  }

  /** Sets the game packet types advertised to clients. Without one, an empty registry is sent. */
  setGamePacketRegistry(registry: GamePacketRegistry | null): void {
    this.gamePacketRegistry = registry;
  }

  protected async doStart(): Promise<void> {
    await this.socket.waitBound();
    const relay = await parseAddress(this.relayAddressText);
    this.relayAddr = relay;
    this.socket.setExpectedPeer(relay);
    const cfg = this.config;
    if (cfg.isDtlsEnabled) {
      await this.socket.performClientHandshake(
        cfg.dtlsConfig!,
        relay,
        cfg.clientConnectionTimeoutMs,
        splitAddress(this.relayAddressText).host,
      );
    }
    this.socket.sendPacket(
      makePacket(PacketType.HOST_REGISTER, this.nextSeq(), 1, 0, { sessionId: this.sessionIdValue, hostToken: newToken() }),
      relay
    );
    const deadline = Date.now() + cfg.clientConnectionTimeoutMs;
    for (; ;) {
      const remaining = deadline - Date.now();
      if (remaining <= 0) throw new Error("Relay registration timed out");
      const received = this.socket.receivePacket();
      if (!received) {
        await this.socket.waitForData(remaining);
        continue;
      }
      const { header, payload } = received.packet;
      if (header.packetType === PacketType.CONNECT_ACCEPT) {
        const ca = payload as ConnectAcceptPayload;
        if (ca.clientId === 1 && ca.sessionId === this.sessionIdValue) {
          log.info(`Registered with relay for session ${this.sessionIdValue}`);
          this.lastPingMs = Date.now();
          return;
        }
      } else if (header.packetType === PacketType.CONNECT_DENY) {
        throw new Error(`Registration denied: ${(payload as ConnectDenyPayload).reason}`);
      }
    }
  }

  protected async doStop(): Promise<void> {
    const deadline = Date.now() + this.config.hostGracefulShutdownTimeoutMs;
    while (this.configAcks.hasPending && Date.now() < deadline) {
      this.processPackets();
      this.retransmit(Date.now());
      await new Promise((r) => setTimeout(r, 10));
    }
    this.socket.sendPacket(
      makePacket(PacketType.DISCONNECT_NOTICE, this.nextSeq(), 1, 0, { _tag: "disconnect" }),
      this.relay()
    );
    this.socket.close();
  }

  /** Starts the host and runs its loop. Resolves when the host stops; rejects if registration fails. */
  async startAndRun(): Promise<void> {
    await this.start();
    await this.loop(
      this.config.hostProcessingLoopSleepMs,
      () => {
        this.processPackets();
        this.tick(Date.now());
      },
      (e) => log.warn(`Unexpected error in host loop; continuing: ${String(e)}`)
    );
  }

  /** Stops the host if it is running, otherwise just closes its socket. */
  async close(): Promise<void> {
    if (this.isRunning) await this.stop();
    else this.socket.close();
  }

  private relay(): Address {
    if (!this.relayAddr) throw new Error("Host has not started");
    return this.relayAddr;
  }

  private processPackets(): void {
    for (; ;) {
      const received = this.socket.receivePacket();
      if (!received) return;
      this.handlePacket(received.packet);
    }
  }

  private tick(now: number): void {
    this.retransmit(now);
    this.expireReservations(now);
    if (now - this.lastPingMs >= this.config.hostPingIntervalMs) {
      this.lastPingMs = now;
      this.socket.sendPacket(
        makePacket(PacketType.PING, this.nextSeq(), 1, 0, { timestamp: BigInt(Date.now()) }),
        this.relay()
      );
    }
  }

  private handlePacket(pkt: NeonPacket): void {
    const { header, payload } = pkt;
    switch (header.packetType) {
      case PacketType.CONNECT_REQUEST:
        return this.handleConnectRequest(payload as ConnectRequestPayload);
      case PacketType.RECONNECT_REQUEST:
        return this.handleReconnectRequest(payload as ReconnectRequestPayload);
      case PacketType.PING:
        return this.handlePing(payload as PingPayload, header.clientId);
      case PacketType.ACK:
        for (const seq of (payload as AckPayload).sequences) {
          this.configAcks.acknowledge(seq);
          this.reliable.acknowledge(seq);
        }
        return;
      case PacketType.DISCONNECT_NOTICE:
        return this.handleDisconnect(header.clientId);
      default:
        if (header.packetType >= 0x10) {
          this.onUnhandledPacket?.(header.packetType, header.clientId, (payload as GamePacketPayload).payload, header.sequence);
        }
    }
  }

  private handleConnectRequest(req: ConnectRequestPayload): void {
    const name = req.name;
    let reason: string | null = null;
    if (!isValidName(name)) reason = "Invalid name";
    else if (this.connected.size >= this.config.maxClientsPerSession) reason = "Session full";
    else if (this.nameInUse(name)) reason = "Name taken";
    const id = reason === null ? this.lowestFreeId() : 0;
    if (reason === null && id === 0) reason = "Session full";
    if (reason !== null) {
      this.deny(name, reason, 0);
      return;
    }
    const token = newToken();
    this.connected.set(id, { name, token });
    this.duplicates.forget(id);
    this.admit(id, name, token);
    log.info(`Client ${id} (${name}) connected to session ${this.sessionIdValue}`);
  }

  private handleReconnectRequest(req: ReconnectRequestPayload): void {
    const id = req.previousClientId;
    const current = this.connected.get(id);
    const held = this.reserved.get(id);
    const known = current ?? held;
    if (req.sessionId !== this.sessionIdValue || !known || known.token !== req.token) {
      this.deny(known?.name ?? null, "Reconnect denied", id);
      return;
    }
    if (!current && held && Date.now() - held.disconnectedAtMs > this.config.hostSessionTokenTimeoutMs) {
      this.reserved.delete(id);
      this.deny(known.name, "Token expired", id);
      return;
    }
    const token = newToken();
    this.reserved.delete(id);
    this.connected.set(id, { name: known.name, token });
    this.configAcks.forgetDestination(id);
    this.admit(id, known.name, token);
    log.info(`Client ${id} (${known.name}) reconnected to session ${this.sessionIdValue}`);
  }

  /** Sends CONNECT_ACCEPT, SESSION_CONFIG and PACKET_TYPE_REGISTRY, then fires the connect callback. */
  private admit(id: number, name: string, token: bigint): void {
    const relay = this.relay();
    this.socket.sendPacket(
      makePacket(PacketType.CONNECT_ACCEPT, this.nextSeq(), 1, 0, { clientId: id, sessionId: this.sessionIdValue, token }),
      relay
    );
    const cfg = makePacket(PacketType.SESSION_CONFIG, this.nextSeq(), 1, id, {
      version: VERSION,
      tickRate: this.config.hostSessionTickRate,
      maxPacketSize: this.config.hostSessionMaxPacketSize,
    });
    this.socket.sendPacket(cfg, relay);
    this.configAcks.track(cfg, Date.now());
    const types = this.gamePacketRegistry?.buildRegistry() ?? { entries: [] };
    this.socket.sendPacket(makePacket(PacketType.PACKET_TYPE_REGISTRY, this.nextSeq(), 1, id, types), relay);
    this.onClientConnect?.(id, name, this.sessionIdValue);
  }

  private handlePing(ping: PingPayload, sender: number): void {
    if (sender === 0) return;
    this.socket.sendPacket(
      makePacket(PacketType.PONG, this.nextSeq(), 1, sender, { originalTimestamp: ping.timestamp }),
      this.relay()
    );
    this.onPingReceived?.(sender);
  }

  private handleDisconnect(id: number): void {
    const client = this.connected.get(id);
    if (!client) return;
    this.connected.delete(id);
    this.reserved.set(id, { ...client, disconnectedAtMs: Date.now() });
    this.configAcks.forgetDestination(id);
    this.reliable.forgetDestination(id);
    this.onClientDisconnect?.(id);
    log.info(`Client ${id} (${client.name}) disconnected from session ${this.sessionIdValue}`);
  }

  private retransmit(now: number): void {
    const relay = this.relay();
    const cfg = this.configAcks.process(now);
    for (const p of cfg.resend) this.socket.sendPacket(p, relay);
    for (const seq of cfg.failed) log.warn(`SESSION_CONFIG with sequence ${seq} was never acknowledged`);
    const rel = this.reliable.process(now);
    for (const p of rel.resend) this.socket.sendPacket(p, relay);
    for (const seq of rel.failed) this.onDeliveryFailed?.(seq);
  }

  private expireReservations(now: number): void {
    for (const [id, r] of [...this.reserved]) {
      if (now - r.disconnectedAtMs > this.config.hostSessionTokenTimeoutMs) this.reserved.delete(id);
    }
  }

  private nameInUse(name: string): boolean {
    for (const c of this.connected.values()) if (c.name === name) return true;
    for (const r of this.reserved.values()) if (r.name === name) return true;
    return false;
  }

  private lowestFreeId(): number {
    for (let id = 2; id <= 254; id++) {
      if (!this.connected.has(id) && !this.reserved.has(id)) return id;
    }
    return 0;
  }

  private deny(name: string | null, reason: string, destId: number): void {
    this.socket.sendPacket(makePacket(PacketType.CONNECT_DENY, this.nextSeq(), 1, destId, { reason }), this.relay());
    if (name) this.onClientDeny?.(name, reason);
  }

  /**
   * Sends a game packet.
   *
   * @param payload payload bytes, at most `hostSessionMaxPacketSize`
   * @param packetType type byte, `0x10`–`0xFF`
   * @param destId destination client ID, or 0 to broadcast to every client
   * @returns the packet's sequence number (0–65535)
   */
  sendPacket(payload: Buffer, packetType: number, destId: number): number {
    const pkt = this.buildGamePacket(payload, packetType, destId);
    this.socket.sendPacket(pkt, this.relay());
    return pkt.header.sequence;
  }

  /**
   * Sends a game packet to one client and resends it until that client acknowledges it with
   * `acknowledgePacket`. If it is never acknowledged, the delivery failed callback fires.
   *
   * @param destId destination client ID, 2–254
   * @returns the packet's sequence number (0–65535)
   */
  sendReliablePacket(payload: Buffer, packetType: number, destId: number): number {
    if (!Number.isInteger(destId) || destId < 2 || destId > 254) {
      throw new Error(`Reliable packets need a single client destination (2-254), got ${destId}`);
    }
    const pkt = this.buildGamePacket(payload, packetType, destId);
    this.socket.sendPacket(pkt, this.relay());
    this.reliable.track(pkt, Date.now());
    return pkt.header.sequence;
  }

  /**
   * Acknowledges a packet received from `senderId`, so a sender using `sendReliablePacket` stops
   * resending it.
   *
   * @returns `true` the first time this packet is acknowledged, `false` for a duplicate
   */
  acknowledgePacket(senderId: number, sequence: number): boolean {
    this.socket.sendPacket(
      makePacket(PacketType.ACK, this.nextSeq(), 1, senderId, { sequences: [sequence & 0xffff] }),
      this.relay()
    );
    return this.duplicates.firstTime(senderId, sequence);
  }

  private buildGamePacket(payload: Buffer, packetType: number, destId: number): NeonPacket {
    if (!Number.isInteger(packetType) || packetType < 0x10 || packetType > 0xff) {
      throw new Error("Game packet types must be 0x10-0xFF");
    }
    if (!Number.isInteger(destId) || destId < 0 || destId > 254 || destId === 1) {
      throw new Error(`Invalid destination: ${destId}`);
    }
    if (payload.length > this.config.hostSessionMaxPacketSize) {
      throw new Error(`Payload of ${payload.length} bytes exceeds maxPacketSize ${this.config.hostSessionMaxPacketSize}`);
    }
    return {
      header: buildHeader(packetType, this.nextSeq(), 1, destId),
      payload: { rawByte: packetType, payload: Buffer.from(payload) },
    };
  }

  /** Returns a snapshot of connected clients, client ID to name, ordered by ID. */
  connectedClients(): Map<number, string> {
    const ids = [...this.connected.keys()].sort((a, b) => a - b);
    return new Map(ids.map((id) => [id, this.connected.get(id)!.name]));
  }

  /** The session this host serves. */
  get sessionId(): number {
    return this.sessionIdValue;
  }

  /** Returns the local address of the host's socket. */
  localAddress(): Address {
    return this.socket.localAddress();
  }

  private nextSeq(): number {
    const seq = this.nextSequence & 0xffff;
    this.nextSequence++;
    return seq;
  }
}
