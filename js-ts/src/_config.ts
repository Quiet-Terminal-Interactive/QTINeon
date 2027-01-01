import type { DtlsConfig } from "./dtls";

/** Options for {@link NeonConfig}. Every option is optional; omitted ones take their defaults. */
export interface NeonConfigOptions {
  /** Maximum UDP datagram size in bytes that is accepted when `enforceBufferSize` is true. Default `65535`. */
  bufferSize?: number;
  /** If true, received datagrams longer than `bufferSize` are discarded. If false, datagrams of any size up to 65535 bytes are accepted. Default `true`. */
  enforceBufferSize?: boolean;
  /** UDP port the relay binds to. 0 picks an ephemeral port. Default `7777`. */
  relayPort?: number;
  /** How often the relay evicts stale peers, pending requests and rate limiters (ms). Default `5000`. */
  relayCleanupIntervalMs?: number;
  /** How long a peer, pending connection or rate limiter may be silent before the relay evicts it (ms). Default `15000`. */
  relayClientTimeoutMs?: number;
  /** Sleep between relay loop iterations (ms). Default `1`. */
  relayMainLoopSleepMs?: number;
  /** Maximum connection requests, and separately reconnect requests, the relay holds while waiting for hosts. Default `64`. */
  maxPendingConnections?: number;
  /** Maximum number of source addresses the relay tracks for rate limiting. Packets from new sources are dropped when full. Default `1024`. */
  maxRateLimiters?: number;
  /** Maximum packets per second the relay accepts from one source address. Default `100`. */
  maxPacketsPerSecond?: number;
  /** Maximum connected clients in one session, enforced by both the relay and the host. Default `32`. */
  maxClientsPerSession?: number;
  /** Maximum connected clients across all sessions on one relay. Default `1024`. */
  maxTotalConnections?: number;
  /** How long the host waits for a SESSION_CONFIG acknowledgement before resending it (ms). Default `2000`. */
  hostAckTimeoutMs?: number;
  /** How many times the host resends an unacknowledged SESSION_CONFIG. Default `5`. */
  hostMaxAckRetries?: number;
  /** How long a disconnected client's reconnect token stays valid (ms). Default `300000`. */
  hostSessionTokenTimeoutMs?: number;
  /** How long `NeonHost.stop()` waits for outstanding acknowledgements (ms). Default `3000`. */
  hostGracefulShutdownTimeoutMs?: number;
  /** Sleep between host loop iterations (ms). Default `10`. */
  hostProcessingLoopSleepMs?: number;
  /** How often the host pings the relay to keep its session registered (ms). Default `5000`. */
  hostPingIntervalMs?: number;
  /** Tick rate advertised to clients in SESSION_CONFIG. Default `60`. */
  hostSessionTickRate?: number;
  /** Maximum game packet payload size in bytes, advertised to clients and enforced on send. Default `1200`. */
  hostSessionMaxPacketSize?: number;
  /** Timeout for the DTLS handshake, relay registration, connect and each reconnect attempt (ms). Default `5000`. */
  clientConnectionTimeoutMs?: number;
  /** How often a client pings the host (ms). Default `5000`. */
  clientPingIntervalMs?: number;
  /** Delay before the second reconnect attempt; doubles after each failed attempt (ms). Default `1000`. */
  clientInitialReconnectDelayMs?: number;
  /** Upper bound for the reconnect delay (ms). Default `30000`. */
  clientMaxReconnectDelayMs?: number;
  /** Default number of reconnect attempts. Default `6`. */
  clientMaxReconnectAttempts?: number;
  /** Sleep between client loop iterations (ms). Default `10`. */
  clientProcessingLoopSleepMs?: number;
  /** How long to wait for an ACK before resending a reliable packet (ms). Default `2000`. */
  reliablePacketTimeoutMs?: number;
  /** How many times a reliable packet is resent before delivery is reported as failed. Default `5`. */
  reliablePacketMaxRetries?: number;
  /** DTLS configuration, or `null` to disable encryption. */
  dtlsConfig?: DtlsConfig | null;
}

const INT_MAX = 2147483647;

/** Range of every integer option: `[name, min, max]`. */
const RANGES: ReadonlyArray<readonly [keyof NeonConfigOptions, number, number]> = [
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

const KNOWN_OPTIONS = new Set<string>([
  "bufferSize",
  "enforceBufferSize",
  "relayPort",
  "relayCleanupIntervalMs",
  "relayClientTimeoutMs",
  "relayMainLoopSleepMs",
  "maxPendingConnections",
  "maxRateLimiters",
  "maxPacketsPerSecond",
  "maxClientsPerSession",
  "maxTotalConnections",
  "hostAckTimeoutMs",
  "hostMaxAckRetries",
  "hostSessionTokenTimeoutMs",
  "hostGracefulShutdownTimeoutMs",
  "hostProcessingLoopSleepMs",
  "hostPingIntervalMs",
  "hostSessionTickRate",
  "hostSessionMaxPacketSize",
  "clientConnectionTimeoutMs",
  "clientPingIntervalMs",
  "clientInitialReconnectDelayMs",
  "clientMaxReconnectDelayMs",
  "clientMaxReconnectAttempts",
  "clientProcessingLoopSleepMs",
  "reliablePacketTimeoutMs",
  "reliablePacketMaxRetries",
  "dtlsConfig",
]);

/**
 * Immutable configuration shared by {@link NeonRelay}, {@link NeonHost} and {@link NeonClient}.
 *
 * Every option, its default and its valid range are the same in every QTI Neon implementation
 * (see CONFIGURATION.md). The constructor throws a `RangeError` for an out-of-range value and a
 * `TypeError` for an unknown option or a value of the wrong type.
 *
 * ```ts
 * const cfg = new NeonConfig({ relayPort: 9001, hostSessionTickRate: 30 });
 * ```
 */
export class NeonConfig {
  /** Maximum UDP datagram size in bytes that is accepted when `enforceBufferSize` is true. */
  readonly bufferSize: number;
  /** If true, received datagrams longer than `bufferSize` are discarded. If false, datagrams of any size up to 65535 bytes are accepted. */
  readonly enforceBufferSize: boolean;
  /** UDP port the relay binds to. 0 picks an ephemeral port. */
  readonly relayPort: number;
  /** How often the relay evicts stale peers, pending requests and rate limiters (ms). */
  readonly relayCleanupIntervalMs: number;
  /** How long a peer, pending connection or rate limiter may be silent before the relay evicts it (ms). */
  readonly relayClientTimeoutMs: number;
  /** Sleep between relay loop iterations (ms). */
  readonly relayMainLoopSleepMs: number;
  /** Maximum connection requests, and separately reconnect requests, the relay holds while waiting for hosts. */
  readonly maxPendingConnections: number;
  /** Maximum number of source addresses the relay tracks for rate limiting. Packets from new sources are dropped when full. */
  readonly maxRateLimiters: number;
  /** Maximum packets per second the relay accepts from one source address. */
  readonly maxPacketsPerSecond: number;
  /** Maximum connected clients in one session, enforced by both the relay and the host. */
  readonly maxClientsPerSession: number;
  /** Maximum connected clients across all sessions on one relay. */
  readonly maxTotalConnections: number;
  /** How long the host waits for a SESSION_CONFIG acknowledgement before resending it (ms). */
  readonly hostAckTimeoutMs: number;
  /** How many times the host resends an unacknowledged SESSION_CONFIG. */
  readonly hostMaxAckRetries: number;
  /** How long a disconnected client's reconnect token stays valid (ms). */
  readonly hostSessionTokenTimeoutMs: number;
  /** How long `NeonHost.stop()` waits for outstanding acknowledgements (ms). */
  readonly hostGracefulShutdownTimeoutMs: number;
  /** Sleep between host loop iterations (ms). */
  readonly hostProcessingLoopSleepMs: number;
  /** How often the host pings the relay to keep its session registered (ms). */
  readonly hostPingIntervalMs: number;
  /** Tick rate advertised to clients in SESSION_CONFIG. */
  readonly hostSessionTickRate: number;
  /** Maximum game packet payload size in bytes, advertised to clients and enforced on send. */
  readonly hostSessionMaxPacketSize: number;
  /** Timeout for the DTLS handshake, relay registration, connect and each reconnect attempt (ms). */
  readonly clientConnectionTimeoutMs: number;
  /** How often a client pings the host (ms). */
  readonly clientPingIntervalMs: number;
  /** Delay before the second reconnect attempt; doubles after each failed attempt (ms). */
  readonly clientInitialReconnectDelayMs: number;
  /** Upper bound for the reconnect delay (ms). */
  readonly clientMaxReconnectDelayMs: number;
  /** Default number of reconnect attempts. */
  readonly clientMaxReconnectAttempts: number;
  /** Sleep between client loop iterations (ms). */
  readonly clientProcessingLoopSleepMs: number;
  /** How long to wait for an ACK before resending a reliable packet (ms). */
  readonly reliablePacketTimeoutMs: number;
  /** How many times a reliable packet is resent before delivery is reported as failed. */
  readonly reliablePacketMaxRetries: number;
  /** DTLS configuration, or `null` when encryption is disabled. */
  readonly dtlsConfig: DtlsConfig | null;

  constructor(opts: NeonConfigOptions = {}) {
    for (const key of Object.keys(opts)) {
      if (!KNOWN_OPTIONS.has(key)) throw new TypeError(`Unknown NeonConfig option: ${key}`);
    }
    this.bufferSize = opts.bufferSize ?? 65535;
    this.enforceBufferSize = opts.enforceBufferSize ?? true;
    this.relayPort = opts.relayPort ?? 7777;
    this.relayCleanupIntervalMs = opts.relayCleanupIntervalMs ?? 5000;
    this.relayClientTimeoutMs = opts.relayClientTimeoutMs ?? 15000;
    this.relayMainLoopSleepMs = opts.relayMainLoopSleepMs ?? 1;
    this.maxPendingConnections = opts.maxPendingConnections ?? 64;
    this.maxRateLimiters = opts.maxRateLimiters ?? 1024;
    this.maxPacketsPerSecond = opts.maxPacketsPerSecond ?? 100;
    this.maxClientsPerSession = opts.maxClientsPerSession ?? 32;
    this.maxTotalConnections = opts.maxTotalConnections ?? 1024;
    this.hostAckTimeoutMs = opts.hostAckTimeoutMs ?? 2000;
    this.hostMaxAckRetries = opts.hostMaxAckRetries ?? 5;
    this.hostSessionTokenTimeoutMs = opts.hostSessionTokenTimeoutMs ?? 300000;
    this.hostGracefulShutdownTimeoutMs = opts.hostGracefulShutdownTimeoutMs ?? 3000;
    this.hostProcessingLoopSleepMs = opts.hostProcessingLoopSleepMs ?? 10;
    this.hostPingIntervalMs = opts.hostPingIntervalMs ?? 5000;
    this.hostSessionTickRate = opts.hostSessionTickRate ?? 60;
    this.hostSessionMaxPacketSize = opts.hostSessionMaxPacketSize ?? 1200;
    this.clientConnectionTimeoutMs = opts.clientConnectionTimeoutMs ?? 5000;
    this.clientPingIntervalMs = opts.clientPingIntervalMs ?? 5000;
    this.clientInitialReconnectDelayMs = opts.clientInitialReconnectDelayMs ?? 1000;
    this.clientMaxReconnectDelayMs = opts.clientMaxReconnectDelayMs ?? 30000;
    this.clientMaxReconnectAttempts = opts.clientMaxReconnectAttempts ?? 6;
    this.clientProcessingLoopSleepMs = opts.clientProcessingLoopSleepMs ?? 10;
    this.reliablePacketTimeoutMs = opts.reliablePacketTimeoutMs ?? 2000;
    this.reliablePacketMaxRetries = opts.reliablePacketMaxRetries ?? 5;
    this.dtlsConfig = opts.dtlsConfig ?? null;

    if (typeof this.enforceBufferSize !== "boolean") throw new TypeError("enforceBufferSize must be a boolean");
    for (const [name, min, max] of RANGES) {
      const value = this[name as keyof this] as unknown;
      if (typeof value !== "number" || !Number.isInteger(value)) {
        throw new TypeError(`${name} must be an integer, got ${String(value)}`);
      }
      if (value < min || value > max) throw new RangeError(`${name} must be ${min}-${max}, got ${value}`);
    }
    Object.freeze(this);
  }

  /** `true` if a {@link DtlsConfig} has been set. */
  get isDtlsEnabled(): boolean {
    return this.dtlsConfig !== null;
  }
}
