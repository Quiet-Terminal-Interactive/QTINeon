/** Checks the codec against conformance/vectors.json, shared by every implementation. */

import { describe, it, expect } from "vitest";
import { readFileSync } from "fs";
import { join } from "path";
import { AnyPayload, buildHeader, parsePacket, serializePacket } from "../src/_protocol";

interface Vector {
  name: string;
  bytes: string;
  header?: { packet_type: number; sequence: number; client_id: number; destination_id: number };
  payload?: Record<string, unknown>;
}

const vectors = JSON.parse(readFileSync(join(__dirname, "..", "..", "conformance", "vectors.json"), "utf8")) as {
  valid: Vector[];
  invalid: Vector[];
};

function payloadOf(p: Record<string, unknown>, packetType: number): AnyPayload {
  const n = (k: string) => p[k] as number;
  const big = (k: string) => BigInt(p[k] as string);
  switch (p.type) {
    case "connect_request":
      return { clientVersion: n("client_version"), name: p.name as string, sessionId: n("session_id"), gameId: n("game_id") };
    case "connect_accept":
      return { clientId: n("client_id"), sessionId: n("session_id"), token: big("token") };
    case "connect_deny":
      return { reason: p.reason as string };
    case "session_config":
      return { version: n("version"), tickRate: n("tick_rate"), maxPacketSize: n("max_packet_size") };
    case "packet_type_registry":
      return {
        entries: (p.entries as Array<Record<string, unknown>>).map((e) => ({
          packetId: e.packet_id as number,
          name: e.name as string,
          description: e.description as string,
        })),
      };
    case "host_register":
      return { sessionId: n("session_id"), hostToken: big("host_token") };
    case "ping":
      return { timestamp: big("timestamp") };
    case "pong":
      return { originalTimestamp: big("original_timestamp") };
    case "disconnect_notice":
      return { _tag: "disconnect" };
    case "ack":
      return { sequences: p.sequences as number[] };
    case "reconnect_request":
      return { token: big("token"), sessionId: n("session_id"), previousClientId: n("previous_client_id") };
    case "game_packet":
      return { rawByte: packetType, payload: Buffer.from(p.payload as string, "hex") };
    default:
      throw new Error(`unknown payload type ${String(p.type)}`);
  }
}

describe("conformance: valid vectors", () => {
  for (const v of vectors.valid) {
    it(v.name, () => {
      const bytes = Buffer.from(v.bytes, "hex");
      const h = v.header!;
      const expected = payloadOf(v.payload!, h.packet_type);
      const pkt = parsePacket(bytes);
      expect(pkt.header.packetType).toBe(h.packet_type);
      expect(pkt.header.sequence).toBe(h.sequence);
      expect(pkt.header.clientId).toBe(h.client_id);
      expect(pkt.header.destinationId).toBe(h.destination_id);
      expect(pkt.payload).toEqual(expected);
      const built = serializePacket({
        header: buildHeader(h.packet_type, h.sequence, h.client_id, h.destination_id),
        payload: expected,
      });
      expect(built.toString("hex")).toBe(v.bytes);
    });
  }
});

describe("conformance: invalid vectors", () => {
  for (const v of vectors.invalid) {
    it(v.name, () => {
      expect(() => parsePacket(Buffer.from(v.bytes, "hex"))).toThrow();
    });
  }
});
