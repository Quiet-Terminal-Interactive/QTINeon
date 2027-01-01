import { describe, it, expect, afterEach } from "vitest";
import { NeonRelay } from "../src/relay";
import { ConnectAcceptPayload, ConnectDenyPayload, GamePacketPayload, PacketType, PongPayload } from "../src/_protocol";
import { RawPeer, testConfig, sleep } from "./helpers";

let relay: NeonRelay;
let peers: RawPeer[] = [];

async function startRelay(overrides = {}): Promise<number> {
  relay = new NeonRelay("127.0.0.1", testConfig(overrides));
  void relay.startAndRun();
  while (!relay.isRunning) await sleep(1);
  return relay.localAddress().port;
}

async function peer(): Promise<RawPeer> {
  const p = await new RawPeer().bind();
  peers.push(p);
  return p;
}

afterEach(async () => {
  await relay?.close();
  for (const p of peers) p.close();
  peers = [];
});

async function registerHost(port: number, sid = 7): Promise<RawPeer> {
  const host = await peer();
  host.send(PacketType.HOST_REGISTER, 0, 1, 0, { sessionId: sid, hostToken: 5n }, port);
  await host.expect(PacketType.CONNECT_ACCEPT);
  return host;
}

async function join(port: number, host: RawPeer, cid: number, sid = 7, name = `p${cid}`): Promise<RawPeer> {
  const c = await peer();
  c.send(PacketType.CONNECT_REQUEST, 3, 0, 1, { clientVersion: 1, name, sessionId: sid, gameId: 0 }, port);
  await host.expect(PacketType.CONNECT_REQUEST);
  host.send(PacketType.CONNECT_ACCEPT, 4, 1, 0, { clientId: cid, sessionId: sid, token: 9n }, port);
  await c.expect(PacketType.CONNECT_ACCEPT);
  return c;
}

describe("NeonRelay", () => {
  it("accepts HOST_REGISTER with header (0, 0, 1)", async () => {
    const port = await startRelay();
    const host = await peer();
    host.send(PacketType.HOST_REGISTER, 9, 1, 0, { sessionId: 7, hostToken: 5n }, port);
    const { pkt } = await host.expect(PacketType.CONNECT_ACCEPT);
    expect(pkt.header).toMatchObject({ sequence: 0, clientId: 0, destinationId: 1 });
    expect(pkt.payload).toEqual({ clientId: 1, sessionId: 7, token: 5n });
  });

  it("denies a second host for an existing session", async () => {
    const port = await startRelay();
    await registerHost(port);
    const other = await peer();
    other.send(PacketType.HOST_REGISTER, 0, 1, 0, { sessionId: 7, hostToken: 1n }, port);
    const { pkt } = await other.expect(PacketType.CONNECT_DENY);
    expect((pkt.payload as ConnectDenyPayload).reason).toBe("Session already exists");
  });

  it("denies CONNECT_REQUEST for an unknown session", async () => {
    const port = await startRelay();
    const c = await peer();
    c.send(PacketType.CONNECT_REQUEST, 0, 0, 1, { clientVersion: 1, name: "a", sessionId: 99, gameId: 0 }, port);
    const { pkt } = await c.expect(PacketType.CONNECT_DENY);
    expect(pkt.header).toMatchObject({ sequence: 0, clientId: 0, destinationId: 0 });
    expect((pkt.payload as ConnectDenyPayload).reason).toBe("Session not found");
  });

  it("forwards the connect handshake with the documented headers", async () => {
    const port = await startRelay();
    const host = await registerHost(port);
    const c = await peer();
    c.send(PacketType.CONNECT_REQUEST, 3, 0, 1, { clientVersion: 1, name: "a", sessionId: 7, gameId: 0 }, port);
    const req = await host.expect(PacketType.CONNECT_REQUEST);
    expect(req.pkt.header).toMatchObject({ sequence: 3, clientId: 0, destinationId: 1 });
    host.send(PacketType.CONNECT_ACCEPT, 4, 1, 0, { clientId: 2, sessionId: 7, token: 9n }, port);
    const acc = await c.expect(PacketType.CONNECT_ACCEPT);
    expect(acc.pkt.header).toMatchObject({ sequence: 4, clientId: 1, destinationId: 2 });
    expect((acc.pkt.payload as ConnectAcceptPayload).clientId).toBe(2);
  });

  it("delivers a host's CONNECT_DENY to the pending client", async () => {
    const port = await startRelay();
    const host = await registerHost(port);
    const c = await peer();
    c.send(PacketType.CONNECT_REQUEST, 0, 0, 1, { clientVersion: 1, name: "a", sessionId: 7, gameId: 0 }, port);
    await host.expect(PacketType.CONNECT_REQUEST);
    host.send(PacketType.CONNECT_DENY, 6, 1, 0, { reason: "Name taken" }, port);
    const { pkt } = await c.expect(PacketType.CONNECT_DENY);
    expect(pkt.header).toMatchObject({ sequence: 6, clientId: 1, destinationId: 0 });
    expect((pkt.payload as ConnectDenyPayload).reason).toBe("Name taken");
  });

  it("ignores CONNECT_ACCEPT from anyone but the host", async () => {
    const port = await startRelay();
    const host = await registerHost(port);
    const c = await peer();
    c.send(PacketType.CONNECT_REQUEST, 0, 0, 1, { clientVersion: 1, name: "a", sessionId: 7, gameId: 0 }, port);
    await host.expect(PacketType.CONNECT_REQUEST);
    const intruder = await peer();
    intruder.send(PacketType.CONNECT_ACCEPT, 0, 1, 0, { clientId: 2, sessionId: 7, token: 1n }, port);
    expect(await c.expectNone(PacketType.CONNECT_ACCEPT)).toBe(true);
  });

  it("routes unicast and broadcast, and drops spoofed senders", async () => {
    const port = await startRelay();
    const host = await registerHost(port);
    const a = await join(port, host, 2);
    const b = await join(port, host, 3);
    a.send(0x20, 1, 2, 3, { rawByte: 0x20, payload: Buffer.from([1]) }, port);
    const uni = await b.expect(0x20);
    expect((uni.pkt.payload as GamePacketPayload).payload).toEqual(Buffer.from([1]));
    a.send(0x21, 2, 2, 0, { rawByte: 0x21, payload: Buffer.from([2]) }, port);
    await b.expect(0x21);
    await host.expect(0x21);
    expect(await a.expectNone(0x21)).toBe(true);
    a.send(0x22, 3, 3, 1, { rawByte: 0x22, payload: Buffer.alloc(0) }, port);
    expect(await host.expectNone(0x22)).toBe(true);
  });

  it("answers a dest-0 PING itself", async () => {
    const port = await startRelay();
    const host = await registerHost(port);
    host.send(PacketType.PING, 8, 1, 0, { timestamp: 42n }, port);
    const { pkt } = await host.expect(PacketType.PONG);
    expect(pkt.header).toMatchObject({ sequence: 0, clientId: 0, destinationId: 1 });
    expect((pkt.payload as PongPayload).originalTimestamp).toBe(42n);
  });

  it("notifies the session when a client leaves and ends it when the host leaves", async () => {
    const port = await startRelay();
    const host = await registerHost(port);
    const a = await join(port, host, 2);
    const b = await join(port, host, 3);
    a.send(PacketType.DISCONNECT_NOTICE, 5, 2, 0, { _tag: "disconnect" }, port);
    const left = await host.expect(PacketType.DISCONNECT_NOTICE);
    expect(left.pkt.header).toMatchObject({ sequence: 5, clientId: 2, destinationId: 0 });
    await b.expect(PacketType.DISCONNECT_NOTICE);
    host.send(PacketType.DISCONNECT_NOTICE, 6, 1, 0, { _tag: "disconnect" }, port);
    const ended = await b.expect(PacketType.DISCONNECT_NOTICE);
    expect(ended.pkt.header.clientId).toBe(1);
    const c = await peer();
    c.send(PacketType.CONNECT_REQUEST, 0, 0, 1, { clientVersion: 1, name: "x", sessionId: 7, gameId: 0 }, port);
    expect(((await c.expect(PacketType.CONNECT_DENY)).pkt.payload as ConnectDenyPayload).reason).toBe(
      "Session not found"
    );
  });

  it("evicts silent peers", async () => {
    const port = await startRelay({ relayCleanupIntervalMs: 20, relayClientTimeoutMs: 150 });
    const host = await registerHost(port);
    await join(port, host, 2);
    const keepAlive = setInterval(() => host.send(PacketType.PING, 0, 1, 0, { timestamp: 1n }, port), 30);
    try {
      const { pkt } = await host.expect(PacketType.DISCONNECT_NOTICE, 2000);
      expect(pkt.header.clientId).toBe(2);
    } finally {
      clearInterval(keepAlive);
    }
  });
});
