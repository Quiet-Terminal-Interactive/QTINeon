# Architecture: Python

This document covers how the Python implementation is organised. What the relay, host and client do (lifecycle, routing, admission, reliable delivery, error handling) is specified once, for all five implementations, in the root [ARCHITECTURE.md](../ARCHITECTURE.md). The wire format is in [PROTOCOL.md](../PROTOCOL.md) and the options in [CONFIGURATION.md](CONFIGURATION.md).

## Layout

| Module             | Contents                                                        |
| ------------------ | --------------------------------------------------------------- |
| `relay.py`         | `NeonRelay`: loop, routing, pending connects and reconnects     |
| `host.py`          | `NeonHost`: admission, client table, reservations, keepalive    |
| `client.py`        | `NeonClient`: handshake, keepalive, reconnect                   |
| `_lifecycle.py`    | `State` and the `Lifecycle` base class                          |
| `_socket.py`       | `NeonSocket`: UDP socket with discard rules and DTLS            |
| `_protocol.py`     | `NeonPacket`, `PacketHeader`, payload dataclasses; strict codec |
| `_ack.py`          | `AckTracker`, `DuplicateFilter`                                 |
| `_registry.py`     | `GamePacketRegistry`                                            |
| `_session.py`      | `SessionManager`                                                |
| `_rate_limiter.py` | `RateLimiter`                                                   |
| `_config.py`       | `NeonConfig`, validated keyword-only options                    |
| `dtls.py`          | `DtlsConfig`                                                    |
| `_openssl.py`      | ctypes bindings to the system OpenSSL 3, used for DTLS          |

Everything public is re-exported from `qti_neon`; `qti_neon.__version__` is the library version.

## Threading model

Each component is driven by one thread:

```python
threading.Thread(target=relay.start_and_run, daemon=True).start()
```

`start_and_run()` (relay, host) and `run()` (client) loop on the calling thread. An application that owns its own loop calls `process_packets()` instead. Sending methods and `close()` are safe from any thread: the host guards its client tables with a lock, sequence counters have their own lock, and the ACK tracker and duplicate filter are locked internally.

Sockets are non-blocking; receive timeouts use `socket.settimeout` for the single wait at the start of a loop step.

## Packet loop

Every loop step reads every queued datagram, handles each, then does its timed work: the relay evicts idle peers and expired pending entries, the host resends or fails tracked packets and pings, and the client pings and resends. It then sleeps `relay_main_loop_sleep_ms`, `host_processing_loop_sleep_ms` or `client_processing_loop_sleep_ms`. An exception from a callback is logged and the loop continues.

## Reliable delivery

Two shared pieces implement the reliable rules in the root ARCHITECTURE.md:

- **ACK tracker** (`_ack.AckTracker`): pending packets keyed by sequence, each with its destination, bytes, send time and resend count. The loop asks it each step which packets to resend and which have failed. The host keeps one tracker for `SESSION_CONFIG` (`hostAckTimeoutMs`, `hostMaxAckRetries`) and one for game packets (`reliablePacketTimeoutMs`, `reliablePacketMaxRetries`); the client keeps one for game packets.
- **Duplicate filter** (`_ack.DuplicateFilter`): the last 1024 acknowledged sequences per sender, used by `acknowledgePacket` to report duplicates.

## DTLS

With `dtls_config` set, `NeonSocket` keeps one OpenSSL DTLS session per peer, fed through memory BIOs. OpenSSL 3 is loaded from the system with `ctypes` (`_openssl.py`), binding the same functions the TypeScript implementation binds. The relay accepts handshakes from any new address; the host and client handshake with the relay in `_do_start()` before their first Neon packet.
