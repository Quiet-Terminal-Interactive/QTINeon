import * as dgram from "dgram";
import * as dns from "dns";
import type { AddressInfo } from "net";
import { NeonConfig } from "./_config";
import { DtlsConfig, DtlsContext, DtlsSession } from "./dtls";
import { log } from "./_log";
import { HEADER_SIZE, NeonPacket, isDtlsRecord, parsePacket, serializePacket } from "./_protocol";

/** An IPv4 address and port. */
export interface Address {
  readonly address: string;
  readonly port: number;
}

/** Returns `"address:port"`, used as a map key. */
export function addressKey(a: Address): string {
  return `${a.address}:${a.port}`;
}

/**
 * Checks the format of `"host:port"` without resolving the host.
 *
 * @throws Error if there is no port or the port is not 1–65535.
 */
export function splitAddress(s: string): { host: string; port: number } {
  const idx = typeof s === "string" ? s.lastIndexOf(":") : -1;
  if (idx <= 0 || idx === s.length - 1) throw new Error(`Address must be host:port, got ${s}`);
  const portText = s.slice(idx + 1);
  if (!/^\d+$/.test(portText)) throw new Error(`Invalid port in ${s}`);
  const port = Number(portText);
  if (port < 1 || port > 65535) throw new Error(`Port must be 1-65535, got ${port}`);
  return { host: s.slice(0, idx), port };
}

/**
 * Parses `"host:port"` and resolves the host to an IPv4 address.
 *
 * @throws Error if the format is invalid (see {@link splitAddress}) or the host cannot be resolved.
 */
export async function parseAddress(s: string): Promise<Address> {
  const { host, port } = splitAddress(s);
  const { address } = await dns.promises.lookup(host, { family: 4 });
  return { address, port };
}

/** Largest UDP payload. */
const MAX_DATAGRAM_BYTES = 65535;
/** Kernel receive buffer requested for every socket (SO_RCVBUF). */
const RECEIVE_BUFFER_BYTES = 4 * 1024 * 1024;

interface Datagram {
  readonly data: Buffer;
  readonly source: Address;
}

/**
 * UDP socket with optional per-peer DTLS. Accepted datagrams are queued until read with
 * {@link NeonSocket.receivePacket}, so components process packets only in their own loop.
 *
 * Datagrams are discarded when they are empty or shorter than a header, longer than `bufferSize`
 * while `enforceBufferSize` is set, from a source other than the expected peer, or plaintext
 * while DTLS is in use.
 */
export class NeonSocket {
  private readonly socket: dgram.Socket;
  private readonly config: NeonConfig;
  private closed = false;
  private inflight = 0;
  private readonly queue: Datagram[] = [];
  private waiters: Array<() => void> = [];
  private readonly bound: Promise<void>;

  private dtlsCtx: DtlsContext | null = null;
  private readonly dtlsSessions = new Map<string, DtlsSession>();
  private isDtlsServer = false;
  private dtlsRequired = false;
  private expectedPeer: string | null = null;

  constructor(bindAddress: Address | undefined, config: NeonConfig) {
    this.config = config;
    this.socket = dgram.createSocket({ type: "udp4", recvBufferSize: RECEIVE_BUFFER_BYTES });
    this.socket.on("message", (msg, rinfo) => this.onRaw(msg, { address: rinfo.address, port: rinfo.port }));
    this.socket.on("error", (err) => {
      if (!this.closed) log.warn(`Socket error: ${err.message}`);
    });
    this.bound = new Promise<void>((resolve, reject) => {
      this.socket.once("listening", () => {
        try {
          this.socket.setRecvBufferSize(RECEIVE_BUFFER_BYTES);
        } catch {
          // The OS may cap or refuse the request
        }
        resolve();
      });
      this.socket.once("error", reject);
    });
    if (bindAddress) this.socket.bind(bindAddress.port, bindAddress.address);
    else this.socket.bind();
  }

  /** Resolves once the socket is bound; rejects if binding fails. */
  waitBound(): Promise<void> {
    return this.bound;
  }

  /** Discards every datagram that does not come from `peer` (`null` accepts any source). */
  setExpectedPeer(peer: Address | null): void {
    this.expectedPeer = peer ? addressKey(peer) : null;
  }

  enableServerDtls(dtlsCfg: DtlsConfig): void {
    this.dtlsCtx = dtlsCfg.buildContext();
    this.isDtlsServer = true;
    this.dtlsRequired = true;
  }

  /**
   * Performs a DTLS client handshake with `peer`; rejects on failure or after `timeoutMs`. Unless
   * `dtlsCfg` trusts every certificate, the peer's certificate must match `serverName`, the relay
   * host as given in the relay address.
   */
  async performClientHandshake(dtlsCfg: DtlsConfig, peer: Address, timeoutMs: number, serverName?: string): Promise<void> {
    this.dtlsCtx = dtlsCfg.buildContext();
    this.dtlsRequired = true;
    const session = this.dtlsCtx.newSession(false, serverName);
    this.dtlsSessions.set(addressKey(peer), session);
    const initial = session.initiate();
    if (initial.length > 0) this.sendRaw(initial, peer);
    const deadline = Date.now() + timeoutMs;
    while (!session.isReady) {
      if (!this.dtlsSessions.has(addressKey(peer))) throw new Error("DTLS handshake failed");
      const remaining = deadline - Date.now();
      if (remaining <= 0) throw new Error("DTLS handshake timed out");
      await this.waitForData(Math.min(remaining, 50));
    }
  }

  /**
   * Discards DTLS sessions, handshaking or established, that have received nothing for `idleMs`
   * milliseconds. The relay calls this on every cleanup pass. Returns how many were discarded.
   */
  expireDtlsSessions(idleMs: number): number {
    const cutoff = Date.now() - idleMs;
    let expired = 0;
    for (const [key, session] of this.dtlsSessions) {
      if (session.lastActive < cutoff) {
        session.destroy();
        this.dtlsSessions.delete(key);
        expired++;
      }
    }
    return expired;
  }

  removeDtlsSession(addr: Address): void {
    const key = addressKey(addr);
    const session = this.dtlsSessions.get(key);
    if (session) {
      session.destroy();
      this.dtlsSessions.delete(key);
    }
  }

  /**
   * Sends `data` to `addr`, encrypting it if a DTLS session with `addr` is established. Packets
   * sent just before {@link NeonSocket.close} are still delivered.
   */
  send(data: Buffer, addr: Address): void {
    if (this.closed) return;
    const session = this.dtlsSessions.get(addressKey(addr));
    if (session?.isReady) {
      const encrypted = session.wrap(data);
      if (encrypted.length > 0) this.sendRaw(encrypted, addr);
      return;
    }
    this.sendRaw(data, addr);
  }

  sendPacket(pkt: NeonPacket, addr: Address): void {
    this.send(serializePacket(pkt), addr);
  }

  /** Returns the next valid packet, or `null` if none is waiting. Malformed packets are discarded. */
  receivePacket(): { packet: NeonPacket; source: Address } | null {
    for (; ;) {
      const next = this.queue.shift();
      if (!next) return null;
      try {
        return { packet: parsePacket(next.data), source: next.source };
      } catch (e) {
        log.debug(`Discarded malformed packet from ${addressKey(next.source)}: ${(e as Error).message}`);
      }
    }
  }

  /** Resolves `true` as soon as a datagram is waiting, or `false` after `timeoutMs`. */
  waitForData(timeoutMs: number): Promise<boolean> {
    if (this.queue.length > 0) return Promise.resolve(true);
    if (this.closed) return Promise.resolve(false);
    return new Promise((resolve) => {
      const wake = () => {
        clearTimeout(timer);
        resolve(true);
      };
      const timer = setTimeout(() => {
        this.waiters = this.waiters.filter((w) => w !== wake);
        resolve(this.queue.length > 0);
      }, Math.max(0, timeoutMs));
      this.waiters.push(wake);
    });
  }

  private sendRaw(data: Buffer, addr: Address): void {
    this.inflight++;
    try {
      this.socket.send(data, addr.port, addr.address, (err) => {
        if (err) log.debug(`Send to ${addressKey(addr)} failed: ${err.message}`);
        this.sendDone();
      });
    } catch (e) {
      log.debug(`Send to ${addressKey(addr)} failed: ${(e as Error).message}`);
      this.sendDone();
    }
  }

  private sendDone(): void {
    this.inflight--;
    if (this.closed && this.inflight === 0) this.closeSocket();
  }

  private closeSocket(): void {
    try {
      this.socket.close();
    } catch {
      // Already closed
    }
  }

  private onRaw(data: Buffer, source: Address): void {
    if (this.closed || data.length === 0 || data.length > MAX_DATAGRAM_BYTES) return;
    if (this.config.enforceBufferSize && data.length > this.config.bufferSize) return;
    if (this.expectedPeer !== null && addressKey(source) !== this.expectedPeer) return;
    if (isDtlsRecord(data[0])) {
      const plaintext = this.handleDtls(data, source);
      if (plaintext) this.enqueue(plaintext, source);
      else this.wake();
      return;
    }
    if (this.dtlsRequired || data.length < HEADER_SIZE) return;
    this.enqueue(Buffer.from(data), source);
  }

  private enqueue(data: Buffer, source: Address): void {
    if (data.length < HEADER_SIZE) return;
    this.queue.push({ data, source });
    this.wake();
  }

  private wake(): void {
    const waiters = this.waiters;
    this.waiters = [];
    for (const w of waiters) w();
  }

  private handleDtls(data: Buffer, addr: Address): Buffer | null {
    const key = addressKey(addr);
    let session = this.dtlsSessions.get(key);
    if (!session) {
      if (!this.isDtlsServer || !this.dtlsCtx) return null;
      try {
        session = this.dtlsCtx.newSession(true);
        this.dtlsSessions.set(key, session);
      } catch (e) {
        log.warn(`Failed to create DTLS session for ${key}: ${(e as Error).message}`);
        return null;
      }
    }
    try {
      const { plaintext, outbound } = session.receive(data);
      if (outbound.length > 0) this.sendRaw(outbound, addr);
      if (session.failed) {
        session.destroy();
        this.dtlsSessions.delete(key);
        return null;
      }
      return plaintext && plaintext.length > 0 ? plaintext : null;
    } catch (e) {
      log.warn(`DTLS session error from ${key}: ${(e as Error).message}`);
      session.destroy();
      this.dtlsSessions.delete(key);
      return null;
    }
  }

  localAddress(): Address {
    const a = this.socket.address() as AddressInfo;
    return { address: a.address, port: a.port };
  }

  get isClosed(): boolean {
    return this.closed;
  }

  close(): void {
    if (this.closed) return;
    this.closed = true;
    this.queue.length = 0;
    this.wake();
    for (const session of this.dtlsSessions.values()) session.destroy();
    this.dtlsSessions.clear();
    this.dtlsCtx?.destroy();
    this.dtlsCtx = null;
    if (this.inflight === 0) this.closeSocket();
  }
}
