import { describe, it, expect } from "vitest";
import { GamePacketRegistry } from "../src/_registry";

describe("GamePacketRegistry", () => {
  it("enforces the registry rules", () => {
    const r = new GamePacketRegistry();
    expect(r.isEmpty).toBe(true);
    r.register(0x10, "POSITION", "Player position");
    expect(() => r.register(0x10, "AGAIN")).toThrow();
    expect(() => r.register(0x0f, "LOW")).toThrow();
    expect(() => r.register(0x100, "HIGH")).toThrow();
    expect(() => r.register(0x11, "n".repeat(65))).toThrow();
    r.register(0x11, "");
    expect(() => r.register(0x12, "D", "d".repeat(256))).toThrow();
    for (let id = 0x12; id < 0x12 + 98; id++) r.register(id, "T");
    expect(r.descriptors()).toHaveLength(100);
    expect(() => r.register(0xf0, "MORE")).toThrow();
    expect(r.descriptors()[0].name).toBe("POSITION");
  });

  it("rejects text that is not valid Unicode", () => {
    const r = new GamePacketRegistry();
    const lone = "bad\ud800";
    expect(() => r.register(0x10, lone)).toThrow(/^name is not valid Unicode$/);
    expect(() => r.register(0x10, "OK", lone)).toThrow(/^description is not valid Unicode$/);
    expect(r.isEmpty).toBe(true);
  });
});
