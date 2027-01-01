import { describe, it, expect, afterEach } from "vitest";
import { NeonRelay } from "../src/relay";
import { NeonHost } from "../src/host";
import { NeonClient } from "../src/client";
import { GamePacketRegistry } from "../src/_registry";
import { PacketTypeRegistryPayload, SessionConfigPayload } from "../src/_protocol";
import { testConfig, sleep } from "./helpers";

const closers: Array<() => Promise<void>> = [];

afterEach(async () => {
  for (const c of closers.reverse()) await c();
  closers.length = 0;
});

async function stack(): Promise<{ relayAddr: string; host: NeonHost }> {
  const relay = new NeonRelay("127.0.0.1", testConfig());
  void relay.startAndRun();
  while (!relay.isRunning) await sleep(1);
  closers.push(() => relay.close());
  const relayAddr = `127.0.0.1:${relay.localAddress().port}`;
  const host = new NeonHost(11, relayAddr, testConfig());
  const registry = new GamePacketRegistry();
  registry.register(0x10, "MOVE");
  host.setGamePacketRegistry(registry);
  void host.startAndRun().catch(() => { });
  while (!host.isRunning) await sleep(1);
  closers.push(() => host.close());
  return { relayAddr, host };
}

async function client(relayAddr: string, name: string): Promise<NeonClient> {
  const c = new NeonClient(name, testConfig());
  closers.push(() => c.close());
  expect(await c.connect(11, relayAddr)).toBe(true);
  void c.run();
  return c;
}

describe("relay + host + clients", () => {
  it("delivers SESSION_CONFIG, the registry and game packets end to end", async () => {
    const { relayAddr, host } = await stack();
    const configs: SessionConfigPayload[] = [];
    const registries: PacketTypeRegistryPayload[] = [];
    const c = new NeonClient("alice", testConfig());
    closers.push(() => c.close());
    c.setSessionConfigCallback((sc) => configs.push(sc));
    c.setPacketTypeRegistryCallback((r) => registries.push(r));
    expect(await c.connect(11, relayAddr)).toBe(true);
    void c.run();
    const b = await client(relayAddr, "bob");
    const atHost: Array<[number, number]> = [];
    host.setUnhandledPacketCallback((t, s) => atHost.push([t, s]));
    const atBob: Array<[number, number]> = [];
    b.setUnhandledPacketCallback((t, s) => atBob.push([t, s]));
    await sleep(50);
    c.sendPacket(Buffer.from([1]), 0x10, 1);
    c.sendPacket(Buffer.from([2]), 0x11, 0);
    host.sendPacket(Buffer.from([3]), 0x12, 3);
    await sleep(100);
    expect(configs).toHaveLength(1);
    expect(registries[0].entries[0].name).toBe("MOVE");
    expect(atHost).toEqual([
      [0x10, 2],
      [0x11, 2],
    ]);
    expect(atBob).toEqual([
      [0x11, 2],
      [0x12, 1],
    ]);
  });

  it("delivers reliable packets exactly once to the application", async () => {
    const { relayAddr, host } = await stack();
    const c = await client(relayAddr, "alice");
    const handled: number[] = [];
    host.setUnhandledPacketCallback((t, s, p, seq) => {
      if (host.acknowledgePacket(s, seq)) handled.push(p[0]);
    });
    const failed: number[] = [];
    c.setDeliveryFailedCallback((seq) => failed.push(seq));
    await sleep(30);
    c.sendReliablePacket(Buffer.from([9]), 0x20, 1);
    await sleep(150);
    expect(handled).toEqual([9]);
    expect(failed).toEqual([]);
  });

  it("tells clients when another client leaves and when the host stops", async () => {
    const { relayAddr, host } = await stack();
    const a = await client(relayAddr, "alice");
    const b = await client(relayAddr, "bob");
    const seen: number[] = [];
    b.setDisconnectCallback((id) => seen.push(id));
    await a.stop();
    await sleep(50);
    await host.stop();
    await sleep(50);
    expect(seen).toEqual([2, 1]);
  });
});
