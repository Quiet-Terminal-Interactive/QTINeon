import * as dgram from "dgram";
import { AnyPayload, NeonPacket, PacketType, makePacket, parsePacket, serializePacket } from "../src/_protocol";
import { NeonConfig, NeonConfigOptions } from "../src/_config";

export function sleep(ms: number): Promise<void> {
  return new Promise((r) => setTimeout(r, ms));
}

export function testConfig(overrides: NeonConfigOptions = {}): NeonConfig {
  return new NeonConfig({
    relayPort: 0,
    clientConnectionTimeoutMs: 2000,
    hostGracefulShutdownTimeoutMs: 100,
    clientPingIntervalMs: 60_000,
    hostPingIntervalMs: 60_000,
    hostProcessingLoopSleepMs: 2,
    clientProcessingLoopSleepMs: 2,
    relayMainLoopSleepMs: 1,
    relayCleanupIntervalMs: 60_000,
    ...overrides,
  });
}

/** A plain UDP socket that sends and receives raw Neon packets. */
export class RawPeer {
  private readonly sock = dgram.createSocket("udp4");
  private readonly inbox: Array<{ pkt: NeonPacket; port: number }> = [];
  private waiters: Array<() => void> = [];
  port = 0;

  constructor() {
    this.sock.on("message", (msg, rinfo) => {
      try {
        this.inbox.push({ pkt: parsePacket(msg), port: rinfo.port });
      } catch {
        return;
      }
      const w = this.waiters;
      this.waiters = [];
      for (const f of w) f();
    });
  }

  async bind(): Promise<this> {
    await new Promise<void>((resolve) => this.sock.bind(0, "127.0.0.1", resolve));
    this.port = (this.sock.address() as dgram.AddressInfo).port;
    return this;
  }

  get address(): string {
    return `127.0.0.1:${this.port}`;
  }

  send(type: PacketType | number, seq: number, sender: number, dest: number, payload: AnyPayload, port: number): void {
    this.sock.send(serializePacket(makePacket(type as PacketType, seq, sender, dest, payload)), port, "127.0.0.1");
  }

  sendRaw(data: Buffer, port: number): void {
    this.sock.send(data, port, "127.0.0.1");
  }

  /** Waits for the next packet of `type`, discarding others. */
  async expect(type: PacketType | number, timeoutMs = 2000): Promise<{ pkt: NeonPacket; port: number }> {
    const deadline = Date.now() + timeoutMs;
    for (; ;) {
      const i = this.inbox.findIndex((e) => e.pkt.header.packetType === type);
      if (i >= 0) return this.inbox.splice(i, 1)[0];
      const remaining = deadline - Date.now();
      if (remaining <= 0) throw new Error(`Timed out waiting for packet type 0x${type.toString(16)}`);
      await new Promise<void>((resolve) => {
        const t = setTimeout(resolve, remaining);
        this.waiters.push(() => {
          clearTimeout(t);
          resolve();
        });
      });
    }
  }

  /** Resolves `true` if no packet of `type` arrives within `ms`. */
  async expectNone(type: PacketType | number, ms = 150): Promise<boolean> {
    await sleep(ms);
    return !this.inbox.some((e) => e.pkt.header.packetType === type);
  }

  clear(): void {
    this.inbox.length = 0;
  }

  close(): void {
    this.sock.close();
  }
}
