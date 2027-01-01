# Architecture: Go

This document covers how the Go implementation is organised. What the relay, host and client do (lifecycle, routing, admission, reliable delivery, error handling) is specified once, for all five implementations, in the root [ARCHITECTURE.md](../ARCHITECTURE.md). The wire format is in [PROTOCOL.md](../PROTOCOL.md) and the options in [CONFIGURATION.md](CONFIGURATION.md).

## Layout

| File             | Contents                                                      |
| ---------------- | ------------------------------------------------------------- |
| `relay.go`       | `NeonRelay`: loop, routing, pending connects and reconnects   |
| `host.go`        | `NeonHost`: admission, client table, reservations, keepalive  |
| `client.go`      | `NeonClient`: handshake, keepalive, reconnect                 |
| `lifecycle.go`   | `State` and the embedded `lifecycle` state machine            |
| `socket.go`      | `neonSocket`: UDP socket, read goroutine, discard rules       |
| `dtls.go`        | `DTLSConfig` and DTLS connections (`github.com/pion/dtls/v2`) |
| `protocol.go`    | `NeonPacket`, `PacketHeader`, payload structs; strict codec   |
| `ack.go`         | `ackTracker`, `duplicateFilter`                               |
| `registry.go`    | `GamePacketRegistry`                                          |
| `session.go`     | `sessionManager`                                              |
| `ratelimiter.go` | `rateLimiter`                                                 |
| `config.go`      | `NeonConfig`, `DefaultConfig()`, `Validate()`                 |
| `doc.go`         | Package documentation and quick start                         |

`LibraryVersion` is the library version.

## Concurrency model

Each socket has one read goroutine. It applies the discard rules and sends accepted datagrams to a buffered channel (4096 entries; more are dropped). `StartAndRun()` (relay, host) and `Run()` (client) loop on the calling goroutine, normally started with `go`. An application that owns its own loop calls `ProcessPackets()` instead.

Sending methods and `Close()` are safe from any goroutine. The host guards its client tables with a mutex, the client guards its socket (which reconnect may replace) with another, and the ACK tracker, duplicate filter, registry and lifecycle lock internally. Callbacks run on the loop goroutine; a panic in one is recovered and logged. `go test -race ./...` passes.

## Packet loop

Every loop step reads every queued datagram, handles each, then does its timed work: the relay evicts idle peers and expired pending entries, the host resends or fails tracked packets and pings, and the client pings and resends. It then sleeps `RelayMainLoopSleepMs`, `HostProcessingLoopSleepMs` or `ClientProcessingLoopSleepMs`.

## Reliable delivery

Two shared pieces implement the reliable rules in the root ARCHITECTURE.md:

- **ACK tracker** (`ackTracker`): pending packets keyed by sequence, each with its destination, bytes, send time and resend count. The loop asks it each step which packets to resend and which have failed. The host keeps one tracker for `SESSION_CONFIG` (`hostAckTimeoutMs`, `hostMaxAckRetries`) and one for game packets (`reliablePacketTimeoutMs`, `reliablePacketMaxRetries`); the client keeps one for game packets.
- **Duplicate filter** (`duplicateFilter`): the last 1024 acknowledged sequences per sender, used by `acknowledgePacket` to report duplicates.

## DTLS

With `DTLS` set in the config, the relay listens through pion's DTLS listener and the host and client dial the relay with a DTLS client before their first Neon packet. `FromKeyStore`, `WithTrustStore` and `InsecureTrustAll` build the configuration.
