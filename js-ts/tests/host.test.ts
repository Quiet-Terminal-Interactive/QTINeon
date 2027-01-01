import { describe, it, expect, afterEach } from "vitest";
import { NeonHost } from "../src/host";
import { GamePacketRegistry } from "../src/_registry";
import {
  AckPayload,
  ConnectAcceptPayload,
  ConnectDenyPayload,
  PacketType,
  PacketTypeRegistryPayload,
  SessionConfigPayload,
} from "../src/_protocol";
import { RawPeer, testConfig, sleep } from "./helpers";

let host: NeonHost;
let relay: RawPeer;

async function startHost(overrides = {}, registry?: GamePacketRegistry): Promise<number> {
  relay = await new RawPeer().bind();
  host = new NeonHost(7, relay.address, testConfig(overrides));
  if (registry) host.setGamePacketRegistry(registry);
  const running = host.startAndRun();
  running.catch(() => { });
  const reg = await relay.expect(PacketType.HOST_REGISTER);
  relay.send(PacketType.CONNECT_ACCEPT, 0, 0, 1, { clientId: 1, sessionId: 7, token: 1n }, reg.port);
  while (!host.isRunning) await sleep(1);
  return reg.port;
}

function request(port: number, name: string): void {
  relay.send(PacketType.CONNECT_REQUEST, 0, 0, 1, { clientVersion: 1, name, sessionId: 7, gameId: 0 }, port);
}

afterEach(async () => {
  await host?.close();
  relay?.close();
});

describe("NeonHost", () => {
  it("rejects a non-positive session ID and a malformed address", () => {
    expect(() => new NeonHost(0, "127.0.0.1:1")).toThrow();
    expect(() => new NeonHost(1, "127.0.0.1")).toThrow();
  });

  it("fails to start when the relay denies registration", async () => {
    relay = await new RawPeer().bind();
    host = new NeonHost(7, relay.address, testConfig());
    const started = host.start();
    const reg = await relay.expect(PacketType.HOST_REGISTER);
    relay.send(PacketType.CONNECT_DENY, 0, 0, 0, { reason: "Session already exists" }, reg.port);
    await expect(started).rejects.toThrow("Session already exists");
  });

  it("admits a client: ACCEPT, SESSION_CONFIG, registry, then the callback", async () => {
    const registry = new GamePacketRegistry();
    registry.register(0x10, "MOVE", "Movement");
    const port = await startHost({}, registry);
    const joined: Array<[number, string, number]> = [];
    host.setClientConnectCallback((id, name, sid) => joined.push([id, name, sid]));
    request(port, "alice");
    const acc = await relay.expect(PacketType.CONNECT_ACCEPT);
    expect(acc.pkt.header).toMatchObject({ clientId: 1, destinationId: 0 });
    expect((acc.pkt.payload as ConnectAcceptPayload).clientId).toBe(2);
    const cfg = await relay.expect(PacketType.SESSION_CONFIG);
    expect(cfg.pkt.header.destinationId).toBe(2);
    expect(cfg.pkt.payload as SessionConfigPayload).toEqual({ version: 1, tickRate: 60, maxPacketSize: 1200 });
    const reg = await relay.expect(PacketType.PACKET_TYPE_REGISTRY);
    expect((reg.pkt.payload as PacketTypeRegistryPayload).entries).toEqual([
      { packetId: 0x10, name: "MOVE", description: "Movement" },
    ]);
    await sleep(20);
    expect(joined).toEqual([[2, "alice", 7]]);
    expect([...host.connectedClients()]).toEqual([[2, "alice"]]);
  });

  it("denies invalid and duplicate names and reports them", async () => {
    const port = await startHost();
    const denied: Array<[string, string]> = [];
    host.setClientDenyCallback((name, reason) => denied.push([name, reason]));
    request(port, " bad");
    expect(((await relay.expect(PacketType.CONNECT_DENY)).pkt.payload as ConnectDenyPayload).reason).toBe("Invalid name");
    request(port, "bob");
    await relay.expect(PacketType.CONNECT_ACCEPT);
    request(port, "bob");
    expect(((await relay.expect(PacketType.CONNECT_DENY)).pkt.payload as ConnectDenyPayload).reason).toBe("Name taken");
    expect(denied).toEqual([
      [" bad", "Invalid name"],
      ["bob", "Name taken"],
    ]);
  });

  it("denies when the session is full and reuses the lowest free ID", async () => {
    const port = await startHost({ maxClientsPerSession: 2 });
    request(port, "a");
    request(port, "b");
    request(port, "c");
    const ids = [
      ((await relay.expect(PacketType.CONNECT_ACCEPT)).pkt.payload as ConnectAcceptPayload).clientId,
      ((await relay.expect(PacketType.CONNECT_ACCEPT)).pkt.payload as ConnectAcceptPayload).clientId,
    ];
    expect(ids).toEqual([2, 3]);
    expect(((await relay.expect(PacketType.CONNECT_DENY)).pkt.payload as ConnectDenyPayload).reason).toBe("Session full");
  });

  it("resends SESSION_CONFIG until it is acknowledged", async () => {
    const port = await startHost({ hostAckTimeoutMs: 30 });
    request(port, "a");
    const first = await relay.expect(PacketType.SESSION_CONFIG);
    const again = await relay.expect(PacketType.SESSION_CONFIG);
    expect(again.pkt.header.sequence).toBe(first.pkt.header.sequence);
    relay.send(PacketType.ACK, 0, 2, 1, { sequences: [first.pkt.header.sequence] }, port);
    await sleep(40);
    relay.clear();
    expect(await relay.expectNone(PacketType.SESSION_CONFIG, 100)).toBe(true);
  });

  it("answers PING with PONG to the sender and reports it", async () => {
    const port = await startHost();
    const pings: number[] = [];
    host.setPingReceivedCallback((id) => pings.push(id));
    relay.send(PacketType.PING, 0, 2, 1, { timestamp: 77n }, port);
    const { pkt } = await relay.expect(PacketType.PONG);
    expect(pkt.header).toMatchObject({ clientId: 1, destinationId: 2 });
    expect(pings).toEqual([2]);
  });

  it("delivers game packets with their sequence and supports reliable delivery", async () => {
    const port = await startHost({ reliablePacketTimeoutMs: 30, reliablePacketMaxRetries: 1 });
    const got: Array<[number, number, string, number]> = [];
    host.setUnhandledPacketCallback((t, s, p, seq) => got.push([t, s, p.toString("hex"), seq]));
    relay.send(0x30, 321, 2, 1, { rawByte: 0x30, payload: Buffer.from([0xab]) }, port);
    await sleep(30);
    expect(got).toEqual([[0x30, 2, "ab", 321]]);
    expect(host.acknowledgePacket(2, 321)).toBe(true);
    expect(((await relay.expect(PacketType.ACK)).pkt.payload as AckPayload).sequences).toEqual([321]);
    expect(host.acknowledgePacket(2, 321)).toBe(false);

    const failed: number[] = [];
    host.setDeliveryFailedCallback((seq) => failed.push(seq));
    const seq = host.sendReliablePacket(Buffer.from([1]), 0x31, 2);
    await relay.expect(0x31);
    await relay.expect(0x31);
    await sleep(80);
    expect(failed).toEqual([seq]);
    expect(() => host.sendReliablePacket(Buffer.from([1]), 0x31, 0)).toThrow();
    expect(() => host.sendPacket(Buffer.alloc(1201), 0x31, 0)).toThrow();
    expect(() => host.sendPacket(Buffer.from([1]), 0x05, 0)).toThrow();
  });

  it("lets a client reconnect with its token and refuses a bad token", async () => {
    const port = await startHost();
    const gone: number[] = [];
    host.setClientDisconnectCallback((id) => gone.push(id));
    request(port, "a");
    const token = ((await relay.expect(PacketType.CONNECT_ACCEPT)).pkt.payload as ConnectAcceptPayload).token;
    relay.send(PacketType.DISCONNECT_NOTICE, 0, 2, 0, { _tag: "disconnect" }, port);
    await sleep(20);
    expect(gone).toEqual([2]);
    request(port, "a");
    expect(((await relay.expect(PacketType.CONNECT_DENY)).pkt.payload as ConnectDenyPayload).reason).toBe("Name taken");
    relay.send(PacketType.RECONNECT_REQUEST, 0, 2, 1, { token: token + 1n, sessionId: 7, previousClientId: 2 }, port);
    const bad = await relay.expect(PacketType.CONNECT_DENY);
    expect(bad.pkt.header.destinationId).toBe(2);
    expect((bad.pkt.payload as ConnectDenyPayload).reason).toBe("Reconnect denied");
    relay.send(PacketType.RECONNECT_REQUEST, 0, 2, 1, { token, sessionId: 7, previousClientId: 2 }, port);
    const ok = await relay.expect(PacketType.CONNECT_ACCEPT);
    expect((ok.pkt.payload as ConnectAcceptPayload).clientId).toBe(2);
    expect((ok.pkt.payload as ConnectAcceptPayload).token).not.toBe(token);
  });

  it("expires reconnect tokens", async () => {
    const port = await startHost({ hostSessionTokenTimeoutMs: 0 });
    request(port, "a");
    const token = ((await relay.expect(PacketType.CONNECT_ACCEPT)).pkt.payload as ConnectAcceptPayload).token;
    relay.send(PacketType.DISCONNECT_NOTICE, 0, 2, 0, { _tag: "disconnect" }, port);
    await sleep(20);
    relay.send(PacketType.RECONNECT_REQUEST, 0, 2, 1, { token, sessionId: 7, previousClientId: 2 }, port);
    const deny = await relay.expect(PacketType.CONNECT_DENY);
    expect(["Token expired", "Reconnect denied"]).toContain((deny.pkt.payload as ConnectDenyPayload).reason);
  });

  it("sends DISCONNECT_NOTICE when it stops", async () => {
    await startHost();
    await host.stop();
    const { pkt } = await relay.expect(PacketType.DISCONNECT_NOTICE);
    expect(pkt.header).toMatchObject({ clientId: 1, destinationId: 0 });
  });
});
