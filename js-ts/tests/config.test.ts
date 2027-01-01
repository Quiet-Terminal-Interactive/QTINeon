/** NeonConfig defaults and validation; the same table is checked in every implementation. */

import { describe, it, expect } from "vitest";
import { NeonConfig, NeonConfigOptions } from "../src/_config";

const INT_MAX = 2147483647;

const DEFAULTS: Record<string, number | boolean> = {
  bufferSize: 65535,
  enforceBufferSize: true,
  relayPort: 7777,
  relayCleanupIntervalMs: 5000,
  relayClientTimeoutMs: 15000,
  relayMainLoopSleepMs: 1,
  maxPendingConnections: 64,
  maxRateLimiters: 1024,
  maxPacketsPerSecond: 100,
  maxClientsPerSession: 32,
  maxTotalConnections: 1024,
  hostAckTimeoutMs: 2000,
  hostMaxAckRetries: 5,
  hostSessionTokenTimeoutMs: 300000,
  hostGracefulShutdownTimeoutMs: 3000,
  hostProcessingLoopSleepMs: 10,
  hostPingIntervalMs: 5000,
  hostSessionTickRate: 60,
  hostSessionMaxPacketSize: 1200,
  clientConnectionTimeoutMs: 5000,
  clientPingIntervalMs: 5000,
  clientInitialReconnectDelayMs: 1000,
  clientMaxReconnectDelayMs: 30000,
  clientMaxReconnectAttempts: 6,
  clientProcessingLoopSleepMs: 10,
  reliablePacketTimeoutMs: 2000,
  reliablePacketMaxRetries: 5,
};

const RANGES: Array<[keyof NeonConfigOptions, number, number]> = [
  ["bufferSize", 8, 65535],
  ["relayPort", 0, 65535],
  ["relayCleanupIntervalMs", 0, INT_MAX],
  ["relayClientTimeoutMs", 0, INT_MAX],
  ["relayMainLoopSleepMs", 0, INT_MAX],
  ["maxPendingConnections", 1, INT_MAX],
  ["maxRateLimiters", 1, INT_MAX],
  ["maxPacketsPerSecond", 1, INT_MAX],
  ["maxClientsPerSession", 1, 253],
  ["maxTotalConnections", 1, INT_MAX],
  ["hostAckTimeoutMs", 0, INT_MAX],
  ["hostMaxAckRetries", 0, INT_MAX],
  ["hostSessionTokenTimeoutMs", 0, INT_MAX],
  ["hostGracefulShutdownTimeoutMs", 0, INT_MAX],
  ["hostProcessingLoopSleepMs", 0, INT_MAX],
  ["hostPingIntervalMs", 0, INT_MAX],
  ["hostSessionTickRate", 1, 32767],
  ["hostSessionMaxPacketSize", 1, 32767],
  ["clientConnectionTimeoutMs", 0, INT_MAX],
  ["clientPingIntervalMs", 0, INT_MAX],
  ["clientInitialReconnectDelayMs", 0, INT_MAX],
  ["clientMaxReconnectDelayMs", 0, INT_MAX],
  ["clientMaxReconnectAttempts", 0, INT_MAX],
  ["clientProcessingLoopSleepMs", 0, INT_MAX],
  ["reliablePacketTimeoutMs", 0, INT_MAX],
  ["reliablePacketMaxRetries", 0, INT_MAX],
];

describe("NeonConfig", () => {
  it("has the documented defaults", () => {
    const cfg = new NeonConfig();
    for (const [name, value] of Object.entries(DEFAULTS)) expect(cfg[name as keyof NeonConfig], name).toBe(value);
    expect(cfg.dtlsConfig).toBeNull();
    expect(cfg.isDtlsEnabled).toBe(false);
  });

  it("has exactly the documented options", () => {
    const keys = Object.keys(new NeonConfig()).filter((k) => k !== "dtlsConfig");
    expect(keys.sort()).toEqual(Object.keys(DEFAULTS).sort());
  });

  it("is frozen", () => {
    const cfg = new NeonConfig();
    expect(() => {
      (cfg as unknown as { relayPort: number }).relayPort = 1;
    }).toThrow();
  });

  it("rejects unknown options", () => {
    expect(() => new NeonConfig({ bufferPoolInitSize: 16 } as unknown as NeonConfigOptions)).toThrow(TypeError);
  });

  for (const [name, min, max] of RANGES) {
    it(`bounds ${name}`, () => {
      expect(new NeonConfig({ [name]: min })[name as keyof NeonConfig]).toBe(min);
      expect(new NeonConfig({ [name]: max })[name as keyof NeonConfig]).toBe(max);
      expect(() => new NeonConfig({ [name]: min - 1 })).toThrow(RangeError);
      expect(() => new NeonConfig({ [name]: max + 1 })).toThrow(RangeError);
      expect(() => new NeonConfig({ [name]: 1.5 })).toThrow(TypeError);
      expect(() => new NeonConfig({ [name]: true } as unknown as NeonConfigOptions)).toThrow(TypeError);
    });
  }

  it("requires enforceBufferSize to be a boolean", () => {
    expect(() => new NeonConfig({ enforceBufferSize: 1 } as unknown as NeonConfigOptions)).toThrow(TypeError);
  });
});
