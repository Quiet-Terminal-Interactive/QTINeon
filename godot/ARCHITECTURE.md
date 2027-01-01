# Architecture: Godot

This document covers how the Godot implementation is organised. What the relay, host and client do (lifecycle, routing, admission, reliable delivery, error handling) is specified once, for all five implementations, in the root [ARCHITECTURE.md](../ARCHITECTURE.md). The wire format is in [PROTOCOL.md](../PROTOCOL.md) and the options in [CONFIGURATION.md](CONFIGURATION.md).

## Layout

| Script                  | Contents                                                               |
| ----------------------- | ---------------------------------------------------------------------- |
| `NeonRelay.gd`          | Loop, routing, pending connects and reconnects                         |
| `NeonHost.gd`           | Admission, client table, reservations, keepalive                       |
| `NeonClient.gd`         | Handshake, keepalive, reconnect                                        |
| `NeonLifecycle.gd`      | `State` and the lifecycle base class; `LIBRARY_VERSION`                |
| `_socket.gd`            | Host and client socket: `PacketPeerUDP` or `PacketPeerDTLS`            |
| `_relay_socket.gd`      | Relay socket: one bound `PacketPeerUDP`, or `UDPServer` + `DTLSServer` |
| `_protocol.gd`          | Strict codec; packets and payloads are Dictionaries                    |
| `_ack.gd`               | ACK tracker and its inner `DuplicateFilter`                            |
| `GamePacketRegistry.gd` | Game packet type registry                                              |
| `_session.gd`           | Session manager                                                        |
| `_rate_limiter.gd`      | Per-source token bucket                                                |
| `NeonConfig.gd`         | Options, validated by `validate()`                                     |
| `DtlsConfig.gd`         | `TLSOptions` from PEM files                                            |

Public classes have a `class_name`; scripts starting with `_` are internal.

## Threading model

A component runs either on its own `Thread`:

```gdscript
var thread := Thread.new()
thread.start(relay.start_and_run)
```

or from a node's `_process`, calling `process_packets()` once a frame. Sending methods and `close()` may be called from any thread: sockets, the host's client table, the ACK tracker and the lifecycle are guarded by `Mutex`es, and one loop step runs at a time.

GDScript has no `connect` override (Object already defines it), so the client joins with `join(session_id, relay_address)`. Failures are reported with `push_error` and a `false` or `-1` return, as GDScript has no exceptions.

## Packet loop

Every loop step reads every queued datagram, handles each, then does its timed work: the relay evicts idle peers and expired pending entries, the host resends or fails tracked packets and pings, and the client pings and resends. It then sleeps `relay_main_loop_sleep_ms`,
`host_processing_loop_sleep_ms` or `client_processing_loop_sleep_ms`.

## Reliable delivery

Two shared pieces implement the reliable rules in the root ARCHITECTURE.md:

- **ACK tracker** (`_ack.gd`): pending packets keyed by sequence, each with its destination, bytes, send time and resend count. The loop asks it each step which packets to resend and which have failed. The host keeps one tracker for `SESSION_CONFIG` (`hostAckTimeoutMs`, `hostMaxAckRetries`) and one for game packets (`reliablePacketTimeoutMs`, `reliablePacketMaxRetries`); the client keeps one for game packets.
- **Duplicate filter** (`_ack.gd` `DuplicateFilter`): the last 1024 acknowledged sequences per sender, used by `acknowledgePacket` to report duplicates.

## DTLS

With `dtls_config` set, the relay accepts connections through `UDPServer` and `DTLSServer`, keyed by `"ip:port"`, and the host and client wrap their socket in `PacketPeerDTLS` and handshake with the relay (verifying its certificate against the relay host name) before their first Neon packet.
