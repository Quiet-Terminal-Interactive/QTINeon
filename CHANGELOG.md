# Changelog

All notable changes to QTI Neon are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.0.0/).
Versioning follows [Semantic Versioning](https://semver.org/).

## [2.0.0] — 2026-12-31

A clean-slate release: Java, Python, TypeScript, Go and GDScript (Godot) are now all 2.0.0 and behave identically. The behaviour is specified once, in [ARCHITECTURE.md](ARCHITECTURE.md), and checked by shared conformance vectors (`conformance/vectors.json`) and a cross-implementation behaviour suite (`conformance/behaviour.py`). The wire protocol is unchanged (version byte `1`), so 2.0.0 peers interoperate with 1.x peers; the library APIs have breaking changes.

### Breaking
- **Config** — every implementation has the same 27 options with the same defaults and ranges ([CONFIGURATION.md](CONFIGURATION.md)), validated on construction (every integer is capped at 2147483647).
  - Removed: `bufferPoolInitSize`, `bufferPoolMaxSize`, `relaySocketTimeoutMs`, `hostSocketTimeoutMs`, `clientSocketTimeoutMs`, `clientDisconnectNoticeDelayMs`.
  - Added: `hostPingIntervalMs` (relay keepalive sent by hosts, default 5000).
  - `enforceBufferSize` now drops datagrams *longer* than `bufferSize` (it used to drop ones exactly equal to it).
  - Python and TypeScript reject unknown option names and values of the wrong type; Godot's `NeonConfig.validate()` reports them.
- **Game packet callbacks** take a fourth argument, the packet's sequence number: `(type, sender, payload, sequence)`.
- **Reliable delivery** is built into hosts and clients: `sendReliablePacket` (resent until acknowledged), `acknowledgePacket(sender, sequence)` (returns whether it is the first time) and a delivery-failed callback. `ReliablePacketManager`, `BatchAckManager`, `AckStateMachine` and the Java `util` package are removed.
- `sendPacket` returns the packet's sequence number and refuses core types (below `0x10`), destination 255, and payloads over the session's `maxPacketSize`.
- `GamePacketRegistry.register` validates its arguments (ID `0x10`-`0xFF`, unique, well-formed Unicode, name up to 64 bytes, description up to 255 bytes, at most 100 types). Before, text that could not be encoded was accepted and broke the host's registry packet later.
- Lifecycle is the same everywhere: `CREATED -> STARTING -> RUNNING | FAILED`, `RUNNING -> STOPPING -> STOPPED | FAILED`. `start` works only from `CREATED`, `stop` only from `RUNNING`.
- Hosts require a session ID of 1-2147483647, and clients refuse one outside int32. Clients validate their name locally (1-64 UTF-8 bytes, no control characters, no leading or trailing space).
- DTLS: a host or client using a trust store now also checks that the relay certificate matches the host name or IP address in the relay address (Godot already did).
- Python: DTLS uses the system OpenSSL 3 through `ctypes`, as TypeScript does through `koffi`. The `qti-neon[dtls]` extra and the pyOpenSSL dependency are gone. (pyOpenSSL's bindings no longer include the functions DTLS needs, so 1.x DTLS fails with current `cryptography` releases.)
- Addresses are IPv4 `host:port` with a port of 1-65535.
- TypeScript: `NeonHost`, `NeonClient` and `NeonRelay` no longer extend `EventEmitter`. `connectedClientSnapshot` became `connectedClients()`. The relay binds `config.relayPort` only. Node 20 or newer is required.
- Go: the module path is now `github.com/Quiet-Terminal-Interactive/QTINeon/go/v2`, as Go requires for major version 2. Constructors return errors for invalid config. `SendPacket` returns `(uint16, error)`. `ConnectedClients` returns `[]ClientInfo` ordered by ID.
- Godot: classes extend the new `NeonLifecycle`. Callbacks are set with `set_*_callback` methods. Payloads reach callbacks as dictionaries. `start()` and `join()` return `bool`.
- Java: removed `NeonSocket.registerWithSelector`, `PayloadRegistry`, `PayloadDeserializer`, `PayloadSizeEnforcer`, `SessionState` and `EventDrivenReceiver`.

### Added
- `conformance/vectors.json`: 19 valid and 31 invalid packets, checked by every implementation's tests.
- `conformance/behaviour.py` and `conformance/runners/`: one runner per implementation, and a driver that checks relays, hosts and clients over raw UDP, plus a full interop matrix. `test_compliance.py` and `godot/compliance/` are replaced by it.
- `isValidName` / `is_valid_name` / `IsValidName` and the `MAX_*` protocol limits are public.
- Clients expose the received session config, and hosts expose their session ID.
- Hosts send a keepalive `PING` to the relay every `hostPingIntervalMs`, so idle hosts are no longer evicted.
- A Godot headless test suite (`godot/tests/run_tests.gd`).
- Go: `WithTrustStore(caFile)`, matching the other implementations.
- Java `NeonVersion.LIBRARY_VERSION` and Godot `NeonLifecycle.LIBRARY_VERSION`, next to Python's `__version__`, TypeScript's `LIBRARY_VERSION` and Go's `LibraryVersion`; `conformance/check_versions.py` checks that every manifest and constant agree.
- The behaviour suite runs over DTLS too: certificate verification for every implementation, and every relay with every host and every client over DTLS.

### Changed (now the same everywhere)
- Strict decoding: a wrong magic number, wrong version, reserved type, invalid UTF-8 or a limit violation rejects the packet. Encoders refuse anything a decoder would reject.
- Sequence numbers, ACK sequences, tokens and timestamps are unsigned. PING timestamps are wall-clock milliseconds.
- Relay: one rule set for deny reasons and their order, header conventions, routing, spoof protection, eviction (hosts first, with `DISCONNECT_NOTICE` to the remaining members) and rate limiting. Connect and reconnect requests from a host's address are ignored.
- Host: assigns the lowest free client ID, reserves the ID and name of a disconnected client until its token expires, and accepts reconnects from a still-connected ID (an address change).
- Client: drops packets for other client IDs, acknowledges `SESSION_CONFIG` only from the host, and ends reconnect attempts as soon as one is denied.
- Sockets request a 4 MiB receive buffer. Host and client sockets accept datagrams only from the relay. A socket with DTLS enabled drops plaintext.
- Processing loops log errors raised by callbacks and keep running.
- DTLS: relays discard sessions, handshaking or established, that have received nothing for `relayClientTimeoutMs` (before, only a `DISCONNECT_NOTICE` removed one, so sessions of peers that vanished, and handshakes that never finished, were kept forever; Go capped handshakes at 30 seconds). A failed handshake now fails at once in every implementation instead of waiting out the timeout, and the relay drops the failed session. With DTLS, each reconnect attempt opens a new socket and handshakes again.

### Fixed
- Godot: ACK sequences above 32767 were decoded as negative numbers. Reason, registry and ACK limits were not enforced.
- Python: PING timestamps were monotonic time instead of wall-clock time.
- TypeScript: the final `DISCONNECT_NOTICE` could be lost when closing. The DTLS handshake fed records twice.
- Go: data race on the relay's state.
- Go: a failed DTLS handshake never returned (the in-memory transport ignored a deadline set while a read was waiting), hanging hosts and clients and leaking a goroutine per failed relay handshake. Trust-store verification ignored IP-address relay addresses.
- Godot: `DtlsConfig` loaded PEM files with the resource loader, so certificates and keys outside the project's imported resources (such as absolute paths) failed to load.
- Godot: `DtlsConfig.client_insecure()` still verified the relay certificate on Godot 4.3, which skips verification only when `TLSOptions.client_unsafe` is given a chain (4.4 and newer skip it only without one).

## [1.2.2] — 2026-11-19 (Java)

### Fixed
- `NeonSocket` no longer sets the OS receive buffer (`SO_RCVBUF`) to `bufferSize`. `bufferSize` is the maximum datagram size, so a relay with `bufferSize(1400)` got a receive queue of about two packets, and the OS silently dropped the rest whenever the receive loop slept. The receive buffer now requests 4 MiB (the OS may cap it, for example at `net.core.rmem_max` on Linux).

## [1.2.1] — 2026-11-19 (Java)

### Fixed
- DTLS: the relay now processes every record in an inbound datagram. Before, `SSLEngine` unwrapped only the first, so peers that pack several records into one datagram (such as mbedtls/Godot sending ClientKeyExchange + ChangeCipherSpec + Finished) never completed the handshake.

### Security
- DTLS: a relay with server DTLS enabled now drops plaintext UDP from sources without a DTLS session, instead of accepting it.

## [1.2.0] — 2026-10-25

### Added
- `NeonRelay` packet hook for custom relay handling, called for every packet that passes rate limiting before default handling; return `true` to consume the packet. The default hook does nothing, so existing relays are unaffected.
  - Java: override `protected boolean onPacket(NeonPacket, SocketAddress)` (`NeonRelay` is no longer `final`)
  - Python: override `on_packet(packet, source)`
  - TypeScript: override `protected onPacket(packet, source)`
  - Godot: override `_on_packet(hdr, data, peer_key)` in a script that `extends NeonRelay`
  - Go: `NeonRelay.SetPacketHandler(func(NeonPacket, net.UDPAddr) bool)`
- `NeonRelay` send helper for replying from the hook: `send` (Java, Python, TypeScript, Godot) and `Send` (Go)

## [1.0.0] — 2026-05-26

### Added
- `NeonRelay` — relay server with session management, FIFO connection queuing, and rate limiting
- `NeonHost` — session host with atomic client ID assignment, reliable `SESSION_CONFIG` delivery, and token-based reconnect
- `NeonClient` — relay-connected client with auto-ping, automatic socket recreation on reconnect, and game loop integration
- `NeonConfig` / `NeonConfig.Builder` — immutable, fully documented configuration with sensible defaults
- `AckStateMachine` — reliable delivery tracking for `SESSION_CONFIG` retransmit
- `ReliablePacketManager` — opt-in reliable delivery for game packets with correct 16-bit wrap-around duplicate detection
- `GamePacketRegistry` / `GamePacketDescriptor` — registration and advertisement of application-defined packet types
- `PacketPayload.PacketTypeRegistry` — host-to-client packet type manifest
- `AbstractLifecycle` — thread-safe CAS-based lifecycle state machine
- `ByteBufferPool` — bounded pool of reusable `ByteBuffer`s
- `NeonSocket` — NIO `DatagramChannel` wrapper with virtual-thread-safe blocking semantics via `Selector`
- `SessionState` enum — client-side session state for game code
- `HOST_REGISTER` packet type (`0x06`) — explicit host registration replacing the old clientId=1 hack
- Integration tests — full relay + host + client stack over loopback UDP
- DTLS 1.2/1.3 encryption — relay-terminated, opt-in via `NeonConfig.sslContext(SSLContext)`
- `DtlsSession` — per-peer `SSLEngine` wrapper handling the full DTLS handshake state machine including `NEED_UNWRAP_AGAIN`
- `DtlsConfig` — factory for relay server contexts (`fromKeyStore`) and development client contexts (`insecureTrustAll`)
- DTLS integration tests — full encrypted stack over loopback with a self-signed EC certificate

### Fixed
- Relay no longer updates peer address before host validates a reconnect token
- Name reservation uses `ConcurrentHashMap.putIfAbsent` to eliminate TOCTOU race
- Client socket field is non-final, allowing socket recreation without requiring it to be closed first before reconnect
- Duplicate detection uses `(short)(sequence - lastSeq) <= 0` for correct 16-bit wrap-around
- `SESSION_CONFIG` ACK uses an `AtomicInteger` sequence counter instead of hardcoded `0`
- Relay FIFO connection queue (`pendingBySession`) eliminates race when multiple clients connect to the same session simultaneously
