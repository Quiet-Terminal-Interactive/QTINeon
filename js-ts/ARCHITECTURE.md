# Architecture: TypeScript

This document covers how the TypeScript implementation is organised. What the relay, host and client do (lifecycle, routing, admission, reliable delivery, error handling) is specified once, for all five implementations, in the root [ARCHITECTURE.md](../ARCHITECTURE.md). The wire format is in [PROTOCOL.md](../PROTOCOL.md) and the options in [CONFIGURATION.md](CONFIGURATION.md).

## Layout

| File               | Contents                                                        |
| ------------------ | --------------------------------------------------------------- |
| `relay.ts`         | `NeonRelay`: loop, routing, pending connects and reconnects     |
| `host.ts`          | `NeonHost`: admission, client table, reservations, keepalive    |
| `client.ts`        | `NeonClient`: handshake, keepalive, reconnect                   |
| `_lifecycle.ts`    | `State` and the `Lifecycle` base class with its loop helper     |
| `_socket.ts`       | `NeonSocket`: `dgram` socket with discard rules, queue and DTLS |
| `_protocol.ts`     | Packet and payload types; strict codec                          |
| `_ack.ts`          | `AckTracker`, `DuplicateFilter`                                 |
| `_registry.ts`     | `GamePacketRegistry`                                            |
| `_session.ts`      | `SessionManager`                                                |
| `_rate_limiter.ts` | `RateLimiter`                                                   |
| `_config.ts`       | `NeonConfig`, validated options                                 |
| `dtls.ts`          | `DtlsConfig`, OpenSSL 3 through `koffi` (optional)              |
| `_log.ts`          | Logger                                                          |

`index.ts` re-exports the public API and `LIBRARY_VERSION`.

## Concurrency model

Node runs everything on one event loop, so there are no locks. The socket's `message` handler applies the discard rules and pushes accepted datagrams onto a queue. `startAndRun()` (relay, host) and `run()` (client) return promises that resolve when the component stops; each step drains the queue and does the timed work, then waits on a timer that `close()` can cut short. An application that owns its own loop calls `processPackets()` instead.

Calls that wait (`start`, `connect`, `reconnect`, `close`) are `async`. Sending methods are synchronous and return the sequence number.

## Packet loop

Every loop step reads every queued datagram, handles each, then does its timed work: the relay evicts idle peers and expired pending entries, the host resends or fails tracked packets and pings, and the client pings and resends. It then sleeps `relayMainLoopSleepMs`, `hostProcessingLoopSleepMs` or `clientProcessingLoopSleepMs`. An exception from a callback is logged and the loop continues.

## Reliable delivery

Two shared pieces implement the reliable rules in the root ARCHITECTURE.md:

- **ACK tracker** (`AckTracker`): pending packets keyed by sequence, each with its destination, bytes, send time and resend count. The loop asks it each step which packets to resend and which have failed. The host keeps one tracker for `SESSION_CONFIG` (`hostAckTimeoutMs`, `hostMaxAckRetries`) and one for game packets (`reliablePacketTimeoutMs`, `reliablePacketMaxRetries`); the client keeps one for game packets.
- **Duplicate filter** (`DuplicateFilter`): the last 1024 acknowledged sequences per sender, used by `acknowledgePacket` to report duplicates.

## DTLS

With `dtlsConfig` set, `NeonSocket` keeps one OpenSSL DTLS session per peer, loaded with `koffi` from the system `libssl.so.3` and fed through memory BIOs. The relay accepts handshakes from any new address; the host and client handshake with the relay before their first Neon packet.
