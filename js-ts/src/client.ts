import { AckTracker, DuplicateFilter } from "./_ack";
import { NeonConfig } from "./_config";
import { Lifecycle, State } from "./_lifecycle";
import { log } from "./_log";
import { Address, NeonSocket, parseAddress, splitAddress } from "./_socket";
import {
  AckPayload,
  ConnectAcceptPayload,
  ConnectDenyPayload,
  GamePacketPayload,
  NeonPacket,
  PacketType,
  PacketTypeRegistryPayload,
  PingPayload,
  PongPayload,
  SessionConfigPayload,
  VERSION,
  buildHeader,
  isValidName,
  makePacket,
} from "./_protocol";
import type { GamePacketCallback } from "./host";

class DeniedError extends Error {
  constructor(reason: string) {
    super(`Connection denied: ${reason}`);
  }
}

/**
 * Relay-connected client for the Neon multiplayer protocol.
 *
 * Call {@link NeonClient.connect} to join a session, then drive the client with
 * {@link NeonClient.run} (or call {@link NeonClient.processPackets} from your own loop). The client
 * pings the host periodically, acknowledges SESSION_CONFIG, and can rejoin with
 * {@link NeonClient.reconnect} using the token it was issued. Its behaviour is the same in every
 * QTI Neon implementation; see ARCHITECTURE.md.
 *
 * ```ts
 * const client = new NeonClient("player1", new NeonConfig());
 * client.setUnhandledPacketCallback((type, from, payload, seq) => handle(type, from, payload));
 * if (await client.connect(42, "relay.example.com:7777")) void client.run();
 * ```
 */
export class NeonClient extends Lifecycle {
  private readonly config: NeonConfig;
  private readonly name: string;
  private socket: NeonSocket;
  private relayAddr: Address | null = null;
  private relayHost = "";
  private clientIdValue: number | null = null;
  private sessionIdValue = 0;
  private sessionToken = 0n;
  private sessionConfigValue: SessionConfigPayload | null = null;
  private readonly reliable: AckTracker;
  private readonly duplicates = new DuplicateFilter();
  private nextSequence = 0;
  private lastPingMs = 0;
  private reconnecting = false;

  private onPong: ((pong: PongPayload) => void) | null = null;
  private onSessionConfig: ((sc: SessionConfigPayload) => void) | null = null;
  private onPacketTypeRegistry: ((reg: PacketTypeRegistryPayload) => void) | null = null;
  private onUnhandledPacket: GamePacketCallback | null = null;
  private onDisconnect: ((clientId: number) => void) | null = null;
  private onDeliveryFailed: ((sequence: number) => void) | null = null;

  /**
   * Creates a client.
   *
   * @param name player name: 1–64 UTF-8 bytes, no control characters, no leading or trailing
   *   space (see {@link isValidName})
   */
  constructor(name: string, config: NeonConfig = new NeonConfig()) {
    super();
    this.name = name;
    this.config = config;
    this.reliable = new AckTracker(config.reliablePacketTimeoutMs, config.reliablePacketMaxRetries);
    this.socket = this.newSocket();
  }

  private newSocket(): NeonSocket {
    const socket = new NeonSocket(undefined, this.config);
    socket.waitBound().catch(() => { });
    return socket;
  }

  /** Called with every PONG received. */
  setPongCallback(cb: ((pong: PongPayload) => void) | null): void {
    this.onPong = cb;
  }

  /** Called with the session parameters when the host sends SESSION_CONFIG (after it is ACKed). */
  setSessionConfigCallback(cb: ((sc: SessionConfigPayload) => void) | null): void {
    this.onSessionConfig = cb;
  }

  /** Called with the host's game packet type registry. */
  setPacketTypeRegistryCallback(cb: ((reg: PacketTypeRegistryPayload) => void) | null): void {
    this.onPacketTypeRegistry = cb;
  }

  /** Called with `(packetType, senderId, payload, sequence)` for every game packet addressed to this client. */
  setUnhandledPacketCallback(cb: GamePacketCallback | null): void {
    this.onUnhandledPacket = cb;
  }

  /** Called with the client ID of a peer that disconnected; 1 means the host left and the session ended. */
  setDisconnectCallback(cb: ((clientId: number) => void) | null): void {
    this.onDisconnect = cb;
  }

  /** Called with the sequence number of a reliable packet that was never acknowledged. */
  setDeliveryFailedCallback(cb: ((sequence: number) => void) | null): void {
    this.onDeliveryFailed = cb;
  }

  /**
   * Joins a session through the relay. Resolves once the host accepts or denies the request, or
   * `clientConnectionTimeoutMs` passes.
   *
   * @returns `true` if the client joined the session
   */
  async connect(sessionId: number, relayAddress: string): Promise<boolean> {
    try {
      if (!Number.isInteger(sessionId) || sessionId < -0x80000000 || sessionId > 0x7fffffff) {
        throw new Error(`sessionId must be a 32-bit integer, got ${sessionId}`);
      }
      this.sessionIdValue = sessionId;
      this.relayAddr = await parseAddress(relayAddress);
      this.relayHost = splitAddress(relayAddress).host;
      if (!isValidName(this.name)) throw new Error("Invalid player name");
      await this.start();
      return true;
    } catch (e) {
      log.warn(`Connection failed: ${(e as Error).message}`);
      return false;
    }
  }

  protected async doStart(): Promise<void> {
    const relay = this.relay();
    await this.socket.waitBound();
    this.socket.setExpectedPeer(relay);
    if (this.config.isDtlsEnabled) {
      await this.socket.performClientHandshake(this.config.dtlsConfig!, relay, this.config.clientConnectionTimeoutMs, this.relayHost);
    }
    this.socket.sendPacket(
      makePacket(PacketType.CONNECT_REQUEST, this.nextSeq(), 0, 1, {
        clientVersion: VERSION,
        name: this.name,
        sessionId: this.sessionIdValue,
        gameId: 0,
      }),
      relay
    );
    const accept = await this.awaitAccept(0);
    this.clientIdValue = accept.clientId;
    this.sessionToken = accept.token;
    this.lastPingMs = Date.now();
    log.info(`Connected as client ${accept.clientId} to session ${this.sessionIdValue}`);
  }

  /**
   * Waits for the CONNECT_ACCEPT (or CONNECT_DENY) answering a connect or reconnect request. Other
   * packets are discarded. `expectedId` is the client ID the accept must carry, or 0 for any.
   */
  private async awaitAccept(expectedId: number): Promise<ConnectAcceptPayload> {
    const deadline = Date.now() + this.config.clientConnectionTimeoutMs;
    for (; ;) {
      const remaining = deadline - Date.now();
      if (remaining <= 0) throw new Error("Connection timed out");
      const received = this.socket.receivePacket();
      if (!received) {
        await this.socket.waitForData(remaining);
        continue;
      }
      const { header, payload } = received.packet;
      if (header.packetType === PacketType.CONNECT_ACCEPT) {
        const ca = payload as ConnectAcceptPayload;
        const idOk = expectedId === 0 ? ca.clientId >= 2 && ca.clientId <= 254 : ca.clientId === expectedId;
        if (ca.sessionId === this.sessionIdValue && idOk) return ca;
      } else if (header.packetType === PacketType.CONNECT_DENY) {
        throw new DeniedError((payload as ConnectDenyPayload).reason);
      }
    }
  }

  protected async doStop(): Promise<void> {
    this.socket.sendPacket(
      makePacket(PacketType.DISCONNECT_NOTICE, this.nextSeq(), this.myId(), 0, { _tag: "disconnect" }),
      this.relay()
    );
    this.socket.close();
  }

  /** Stops the client if it is running, otherwise just closes its socket. */
  async close(): Promise<void> {
    if (this.isRunning) await this.stop();
    else this.socket.close();
  }

  /** Runs the client loop. Resolves when the client stops. */
  async run(): Promise<void> {
    await this.loop(
      this.config.clientProcessingLoopSleepMs,
      () => this.processPackets(),
      (e) => log.warn(`Unexpected error in client loop; continuing: ${String(e)}`)
    );
  }

  /**
   * Handles every waiting packet, then sends the periodic ping and any due reliable resends. Call
   * this from your own loop instead of {@link NeonClient.run} if you prefer.
   */
  processPackets(): void {
    if (this.reconnecting) return;
    while (this.isRunning) {
      const received = this.socket.receivePacket();
      if (!received) break;
      this.handlePacket(received.packet);
    }
    if (this.isRunning) this.tick(Date.now());
  }

  private tick(now: number): void {
    const relay = this.relay();
    if (now - this.lastPingMs >= this.config.clientPingIntervalMs) {
      this.lastPingMs = now;
      this.socket.sendPacket(
        makePacket(PacketType.PING, this.nextSeq(), this.myId(), 1, { timestamp: BigInt(Date.now()) }),
        relay
      );
    }
    const result = this.reliable.process(now);
    for (const p of result.resend) this.socket.sendPacket(p, relay);
    for (const seq of result.failed) this.onDeliveryFailed?.(seq);
  }

  private handlePacket(pkt: NeonPacket): void {
    const { header, payload } = pkt;
    if (header.destinationId !== 0 && header.destinationId !== this.myId()) return;
    const sender = header.clientId;
    const relay = this.relay();
    switch (header.packetType) {
      case PacketType.PONG:
        this.onPong?.(payload as PongPayload);
        return;
      case PacketType.SESSION_CONFIG: {
        if (sender !== 1) return;
        const sc = payload as SessionConfigPayload;
        this.sessionConfigValue = sc;
        this.socket.sendPacket(
          makePacket(PacketType.ACK, this.nextSeq(), this.myId(), 1, { sequences: [header.sequence] }),
          relay
        );
        this.onSessionConfig?.(sc);
        return;
      }
      case PacketType.PACKET_TYPE_REGISTRY:
        if (sender !== 1) return;
        this.onPacketTypeRegistry?.(payload as PacketTypeRegistryPayload);
        return;
      case PacketType.PING:
        if (sender !== 0) {
          this.socket.sendPacket(
            makePacket(PacketType.PONG, this.nextSeq(), this.myId(), sender, {
              originalTimestamp: (payload as PingPayload).timestamp,
            }),
            relay
          );
        }
        return;
      case PacketType.ACK:
        for (const seq of (payload as AckPayload).sequences) this.reliable.acknowledge(seq);
        return;
      case PacketType.DISCONNECT_NOTICE:
        this.onDisconnect?.(sender);
        return;
      default:
        if (header.packetType >= 0x10) {
          this.onUnhandledPacket?.(header.packetType, sender, (payload as GamePacketPayload).payload, header.sequence);
        }
    }
  }

  /**
   * Rejoins the session using the stored token, for example after a network change or after
   * {@link NeonClient.stop}. Attempts are spaced by an exponential backoff starting at
   * `clientInitialReconnectDelayMs`. A denial ends the attempts immediately. On success the
   * client is running again; call {@link NeonClient.run} again if its loop had finished.
   *
   * @param maxAttempts number of attempts; 0 or less (the default) uses `clientMaxReconnectAttempts`
   * @returns `true` if the client rejoined
   */
  async reconnect(maxAttempts = 0): Promise<boolean> {
    const id = this.clientIdValue;
    if (id === null || this.relayAddr === null) {
      log.warn("Cannot reconnect: never connected");
      return false;
    }
    if (this.state === State.STARTING || this.state === State.STOPPING) return false;
    const attempts = maxAttempts > 0 ? maxAttempts : this.config.clientMaxReconnectAttempts;
    this.reconnecting = true;
    try {
      let delay = this.config.clientInitialReconnectDelayMs;
      for (let attempt = 0; attempt < attempts; attempt++) {
        if (attempt > 0) {
          await new Promise((r) => setTimeout(r, delay));
          delay = Math.min(delay * 2, this.config.clientMaxReconnectDelayMs);
        }
        try {
          await this.attemptReconnect(id);
          return true;
        } catch (e) {
          if (e instanceof DeniedError) {
            log.warn(`Reconnect failed: ${e.message}`);
            return false;
          }
          log.debug(`Reconnect attempt failed: ${(e as Error).message}`);
        }
      }
      return false;
    } finally {
      this.reconnecting = false;
    }
  }

  private async attemptReconnect(id: number): Promise<void> {
    const relay = this.relay();
    if (this.socket.isClosed || this.config.isDtlsEnabled) {
      if (!this.socket.isClosed) this.socket.close();
      this.socket = this.newSocket();
      await this.socket.waitBound();
      this.socket.setExpectedPeer(relay);
      if (this.config.isDtlsEnabled) {
        await this.socket.performClientHandshake(this.config.dtlsConfig!, relay, this.config.clientConnectionTimeoutMs, this.relayHost);
      }
    }
    this.socket.sendPacket(
      makePacket(PacketType.RECONNECT_REQUEST, this.nextSeq(), id, 1, {
        token: this.sessionToken,
        sessionId: this.sessionIdValue,
        previousClientId: id,
      }),
      relay
    );
    const accept = await this.awaitAccept(id);
    this.sessionToken = accept.token;
    this.lastPingMs = Date.now();
    this.forceRunning();
    log.info(`Reconnected as client ${id}`);
  }

  /**
   * Sends a game packet.
   *
   * @param payload payload bytes, at most the session's `maxPacketSize` once SESSION_CONFIG has arrived
   * @param packetType type byte, `0x10`–`0xFF`
   * @param destId 0 broadcasts to the whole session, 1 is the host, 2–254 a client
   * @returns the packet's sequence number (0–65535)
   */
  sendPacket(payload: Buffer, packetType: number, destId: number): number {
    const pkt = this.buildGamePacket(payload, packetType, destId);
    this.socket.sendPacket(pkt, this.relay());
    return pkt.header.sequence;
  }

  /**
   * Sends a game packet to one peer and resends it until the peer acknowledges it with
   * `acknowledgePacket`. If it is never acknowledged, the delivery failed callback fires.
   *
   * @param destId 1 is the host, 2–254 a client
   * @returns the packet's sequence number (0–65535)
   */
  sendReliablePacket(payload: Buffer, packetType: number, destId: number): number {
    if (destId === 0) throw new Error("Reliable packets need a single destination (1-254)");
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
    this.requireConnected();
    this.socket.sendPacket(
      makePacket(PacketType.ACK, this.nextSeq(), this.myId(), senderId, { sequences: [sequence & 0xffff] }),
      this.relay()
    );
    return this.duplicates.firstTime(senderId, sequence);
  }

  private buildGamePacket(payload: Buffer, packetType: number, destId: number): NeonPacket {
    this.requireConnected();
    if (!Number.isInteger(packetType) || packetType < 0x10 || packetType > 0xff) {
      throw new Error("Game packet types must be 0x10-0xFF");
    }
    if (!Number.isInteger(destId) || destId < 0 || destId > 254) throw new Error(`Invalid destination: ${destId}`);
    const sc = this.sessionConfigValue;
    if (sc && payload.length > sc.maxPacketSize) {
      throw new Error(`Payload of ${payload.length} bytes exceeds maxPacketSize ${sc.maxPacketSize}`);
    }
    return {
      header: buildHeader(packetType, this.nextSeq(), this.myId(), destId),
      payload: { rawByte: packetType, payload: Buffer.from(payload) },
    };
  }

  private requireConnected(): void {
    if (this.clientIdValue === null) throw new Error("Not connected");
  }

  private relay(): Address {
    if (!this.relayAddr) throw new Error("Not connected");
    return this.relayAddr;
  }

  /** The client ID assigned by the host, or `null` before the first successful connect. */
  get clientId(): number | null {
    return this.clientIdValue;
  }

  /** The last SESSION_CONFIG received, or `null` if none has arrived yet. */
  get sessionConfig(): SessionConfigPayload | null {
    return this.sessionConfigValue;
  }

  /** Returns the local address of the client's socket. */
  localAddress(): Address {
    return this.socket.localAddress();
  }

  private myId(): number {
    return this.clientIdValue ?? 0;
  }

  private nextSeq(): number {
    const seq = this.nextSequence & 0xffff;
    this.nextSequence++;
    return seq;
  }
}
