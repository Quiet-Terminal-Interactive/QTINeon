# Architecture: Java

This document covers how the Java implementation is organised. What the relay, host and client do (lifecycle, routing, admission, reliable delivery, error handling) is specified once, for all five implementations, in the root [ARCHITECTURE.md](../ARCHITECTURE.md). The wire format is in [PROTOCOL.md](../PROTOCOL.md) and the options in [CONFIGURATION.md](CONFIGURATION.md).

## Layout

| Package  | Class                                         | Role                                                       |
| -------- | --------------------------------------------- | ---------------------------------------------------------- |
| `relay`  | `NeonRelay`                                   | Relay loop, routing, pending connects and reconnects       |
| `relay`  | `SessionManager`                              | Hosts, members and addresses per session                   |
| `relay`  | `RateLimiter`                                 | Per-source token bucket                                    |
| `host`   | `NeonHost`                                    | Admission, client table, reservations, keepalive           |
| `client` | `NeonClient`                                  | Handshake, keepalive, reconnect                            |
| `core`   | `Lifecycle`, `AbstractLifecycle`              | The state machine every component shares                   |
| `core`   | `NeonSocket`                                  | Non-blocking `DatagramChannel` with discard rules and DTLS |
| `core`   | `NeonPacket`, `PacketHeader`, `PacketPayload` | Strict codec                                               |
| `core`   | `AckTracker`, `DuplicateFilter`               | Reliable delivery                                          |
| `core`   | `GamePacketRegistry`, `GamePacketDescriptor`  | Game packet type registry                                  |
| `core`   | `NeonConfig`                                  | Immutable configuration built with `NeonConfig.builder()`  |
| `core`   | `DtlsConfig`, `DtlsSession`                   | `SSLContext` factories and the `SSLEngine` state machine   |
| `core`   | `ByteBufferPool`                              | Reusable receive buffers                                   |
| `core`   | `NeonVersion`                                 | `LIBRARY_VERSION`                                          |

## Threading model

Each component is driven by one thread, normally a virtual thread:

```java
Thread.ofVirtual().start(() -> { try { relay.startAndRun(); } catch (Exception e) { ... } });
```

`startAndRun()` (relay, host) and `run()` (client) loop on the calling thread. An application that owns its own loop calls `processPackets()` instead. Sending methods (`sendPacket`, `sendReliablePacket`, `acknowledgePacket`, `close`) are safe from any thread: the host guards its client tables with one lock, sequences are `AtomicInteger`s, and callbacks are `volatile`.

`DatagramChannel` is always non-blocking. Waits (handshakes, receive timeouts) use a `Selector`, so a virtual thread never pins its carrier.

## Packet loop

Every loop step reads every queued datagram, handles each, then does its timed work: the relay evicts idle peers and expired pending entries, the host resends or fails tracked packets and pings, and the client pings and resends. It then sleeps `relayMainLoopSleepMs`, `hostProcessingLoopSleepMs` or `clientProcessingLoopSleepMs`. An exception from a callback is logged and the loop continues.

## Reliable delivery

Two shared pieces implement the reliable rules in the root ARCHITECTURE.md:

- **ACK tracker** (`AckTracker`): pending packets keyed by sequence, each with its destination, bytes, send time and resend count. The loop asks it each step which packets to resend and which have failed. The host keeps one tracker for `SESSION_CONFIG` (`hostAckTimeoutMs`, `hostMaxAckRetries`) and one for game packets (`reliablePacketTimeoutMs`, `reliablePacketMaxRetries`); the client keeps one for game packets.
- **Duplicate filter** (`DuplicateFilter`): the last 1024 acknowledged sequences per sender, used by `acknowledgePacket` to report duplicates.

## DTLS

When `NeonConfig.sslContext` is set, `NeonSocket` wraps each peer in a `DtlsSession` (one `SSLEngine` driving `NEED_WRAP` / `NEED_UNWRAP` / `NEED_TASK`). The relay accepts handshakes from any new address; the host and client handshake with the relay in `doStart()` before their first Neon packet. `DtlsConfig.fromKeyStore`, `withTrustStore` and `insecureTrustAll` build the contexts.
