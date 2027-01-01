import { describe, it, expect, afterEach } from "vitest";
import { NeonClient } from "../src/client";
import { AckPayload, ConnectRequestPayload, PacketType, PongPayload, SessionConfigPayload } from "../src/_protocol";
import { RawPeer, testConfig, sleep } from "./helpers";

let client: NeonClient;
let relay: RawPeer;
let clientPort = 0;

async function connect(overrides = {}, name = "alice"): Promise<boolean> {
  relay = await new RawPeer().bind();
  client = new NeonClient(name, testConfig(overrides));
  const result = client.connect(7, relay.address);
  const req = await relay.expect(PacketType.CONNECT_REQUEST).catch(() => null);
  if (!req) return result;
  clientPort = req.port;
  relay.send(PacketType.CONNECT_ACCEPT, 0, 1, 2, { clientId: 2, sessionId: 7, token: 55n }, clientPort);
  return result;
}

afterEach(async () => {
  await client?.close();
  relay?.close();
});

describe("NeonClient", () => {
  it("sends a CONNECT_REQUEST and accepts a matching CONNECT_ACCEPT", async () => {
    relay = await new RawPeer().bind();
    client = new NeonClient("alice", testConfig());
    const result = client.connect(7, relay.address);
    const req = await relay.expect(PacketType.CONNECT_REQUEST);
    expect(req.pkt.header).toMatchObject({ clientId: 0, destinationId: 1 });
    expect(req.pkt.payload as ConnectRequestPayload).toEqual({ clientVersion: 1, name: "alice", sessionId: 7, gameId: 0 });
    relay.send(PacketType.CONNECT_ACCEPT, 0, 1, 2, { clientId: 2, sessionId: 8, token: 1n }, req.port);
    relay.send(PacketType.CONNECT_ACCEPT, 0, 1, 2, { clientId: 2, sessionId: 7, token: 1n }, req.port);
    expect(await result).toBe(true);
    expect(client.clientId).toBe(2);
  });

  it("returns false on deny, timeout or an invalid name", async () => {
    relay = await new RawPeer().bind();
    client = new NeonClient("a", testConfig());
    const result = client.connect(7, relay.address);
    const req = await relay.expect(PacketType.CONNECT_REQUEST);
    relay.send(PacketType.CONNECT_DENY, 0, 0, 0, { reason: "Session not found" }, req.port);
    expect(await result).toBe(false);
    await client.close();
    client = new NeonClient("a", testConfig({ clientConnectionTimeoutMs: 100 }));
    expect(await client.connect(7, relay.address)).toBe(false);
    await client.close();
    client = new NeonClient("", testConfig());
    expect(await client.connect(7, relay.address)).toBe(false);
  });

  it("refuses a session ID outside int32 without sending", async () => {
    relay = await new RawPeer().bind();
    for (const sid of [0x80000000, -0x80000001, 1.5]) {
      client = new NeonClient("a", testConfig());
      expect(await client.connect(sid, relay.address)).toBe(false);
      await client.close();
    }
    expect(await relay.expectNone(PacketType.CONNECT_REQUEST, 200)).toBe(true);
  });

  it("acknowledges SESSION_CONFIG before the callback and enforces maxPacketSize", async () => {
    expect(await connect()).toBe(true);
    const configs: SessionConfigPayload[] = [];
    client.setSessionConfigCallback((sc) => configs.push(sc));
    relay.send(PacketType.SESSION_CONFIG, 40, 1, 2, { version: 1, tickRate: 30, maxPacketSize: 4 }, clientPort);
    void client.run();
    const ack = await relay.expect(PacketType.ACK);
    expect(ack.pkt.header).toMatchObject({ clientId: 2, destinationId: 1 });
    expect((ack.pkt.payload as AckPayload).sequences).toEqual([40]);
    await sleep(10);
    expect(configs).toEqual([{ version: 1, tickRate: 30, maxPacketSize: 4 }]);
    expect(() => client.sendPacket(Buffer.alloc(5), 0x10, 0)).toThrow();
    client.sendPacket(Buffer.alloc(4), 0x10, 0);
  });

  it("ignores packets for another client and answers PING to its sender", async () => {
    expect(await connect()).toBe(true);
    const got: number[] = [];
    client.setUnhandledPacketCallback((t, s, p, seq) => got.push(seq));
    relay.send(0x40, 1, 1, 3, { rawByte: 0x40, payload: Buffer.alloc(0) }, clientPort);
    relay.send(0x40, 2, 1, 2, { rawByte: 0x40, payload: Buffer.alloc(0) }, clientPort);
    relay.send(PacketType.PING, 0, 3, 2, { timestamp: 9n }, clientPort);
    void client.run();
    const pong = await relay.expect(PacketType.PONG);
    expect(pong.pkt.header).toMatchObject({ clientId: 2, destinationId: 3 });
    expect((pong.pkt.payload as PongPayload).originalTimestamp).toBe(9n);
    await sleep(10);
    expect(got).toEqual([2]);
  });

  it("pings the host and reports disconnects without stopping", async () => {
    expect(await connect({ clientPingIntervalMs: 20 })).toBe(true);
    const left: number[] = [];
    client.setDisconnectCallback((id) => left.push(id));
    void client.run();
    const ping = await relay.expect(PacketType.PING);
    expect(ping.pkt.header).toMatchObject({ clientId: 2, destinationId: 1 });
    relay.send(PacketType.DISCONNECT_NOTICE, 0, 3, 0, { _tag: "disconnect" }, clientPort);
    await sleep(20);
    expect(left).toEqual([3]);
    expect(client.isRunning).toBe(true);
  });

  it("reconnects after stop with its token", async () => {
    expect(await connect({ clientInitialReconnectDelayMs: 10 })).toBe(true);
    await client.stop();
    await relay.expect(PacketType.DISCONNECT_NOTICE);
    const result = client.reconnect(3);
    const req = await relay.expect(PacketType.RECONNECT_REQUEST);
    expect(req.pkt.header).toMatchObject({ clientId: 2, destinationId: 1 });
    relay.send(PacketType.CONNECT_ACCEPT, 0, 1, 2, { clientId: 2, sessionId: 7, token: 56n }, req.port);
    expect(await result).toBe(true);
    expect(client.isRunning).toBe(true);
  });

  it("stops reconnecting when denied", async () => {
    expect(await connect({ clientInitialReconnectDelayMs: 10 })).toBe(true);
    const result = client.reconnect(5);
    const req = await relay.expect(PacketType.RECONNECT_REQUEST);
    relay.send(PacketType.CONNECT_DENY, 0, 1, 2, { reason: "Reconnect denied" }, req.port);
    expect(await result).toBe(false);
    expect(await relay.expectNone(PacketType.RECONNECT_REQUEST, 100)).toBe(true);
  });
});
