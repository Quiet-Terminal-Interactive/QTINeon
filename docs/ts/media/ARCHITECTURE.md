# Architecture and behaviour

This document is the behaviour specification of QTI Neon 2.0.0. The Java, Python, TypeScript,
Go and GDScript implementations all follow it exactly. `conformance/behaviour.py` checks each one
against it over raw UDP, and `conformance/vectors.json` pins the wire format (see
[PROTOCOL.md](PROTOCOL.md)). For implementation details such as threading and class structure,
see the ARCHITECTURE.md in each implementation's directory.

## Topology

```
                    ┌──────────────────────────────────┐
                    │             Relay                │
                    │  sessions: id → members          │
                    │  pending connects (FIFO/session) │
                    │  pending reconnects              │
                    │  rate limiters (per source)      │
                    └──────────────┬───────────────────┘
                                   │ UDP
               ┌───────────────────┼───────────────────┐
        ┌──────┴──────┐    ┌───────┴──────┐     ┌──────┴──────┐
        │   Client    │    │    Client    │     │    Host     │
        │    (id 2)   │    │    (id 3)    │     │   (id 1)    │
        └─────────────┘    └──────────────┘     └─────────────┘
```

All traffic flows through the relay. Clients and the host never talk directly. The relay's public
address is the only one anyone needs, and the host's address is never revealed. Client ID 1 is
always the host. IDs 2-254 are clients. In a header's destination field, 0 means broadcast.

## Common rules

### Lifecycle

Relays, hosts and clients share one lifecycle:

```
CREATED ──start──► STARTING ──► RUNNING ──stop──► STOPPING ──► STOPPED
                       └──────► FAILED               └───────► FAILED
```

`start` works only from `CREATED`, and `stop` only from `RUNNING`; otherwise they fail without
changing state. A client's reconnect may move it from `RUNNING`, `STOPPED` or `FAILED` back to
`RUNNING`. Constructors validate the config ([CONFIGURATION.md](CONFIGURATION.md)). Hosts also
require a session ID of 1-2147483647.

### Sockets

- IPv4 only. Addresses are `host:port` with a port of 1-65535. The host name is resolved at start.
- Every socket requests a 4 MiB kernel receive buffer. The OS may cap this.
- A datagram is discarded if it is shorter than the 8-byte header, if `enforceBufferSize` is set and
  it is longer than `bufferSize`, or if it fails to decode (see PROTOCOL.md). Receiving continues
  with the next datagram.
- Host and client sockets accept datagrams only from the relay's address.
- With DTLS configured, every peer completes a DTLS handshake with the relay before any Neon
  packet, and plaintext datagrams are discarded. DTLS is terminated at the relay, so peers never
  negotiate DTLS with each other.
- DTLS 1.2 is used. The relay presents its certificate (`fromKeyStore`). A host or client using
  `withTrustStore` requires the relay certificate to chain to the trusted CA and to match the
  host in the relay address: a DNS name against the certificate's DNS names, an IP literal against
  its IP addresses. Either failure fails `start` or `connect`. `insecureTrustAll` skips both
  checks and is for development only. The handshake must finish within
  `clientConnectionTimeoutMs`.

### Loops and callbacks

Each component handles packets in a loop: `startAndRun` for relays and hosts, `run` for clients.
Every implementation also exposes the single iteration, for game-loop integration. Callbacks run
on the thread or task that handles packets. If a callback throws, the error is logged and the
loop continues.

## Relay

### Pipeline

For every datagram that decodes:

1. **Rate limit.** Each source address has a token bucket of `maxPacketsPerSecond` tokens. The
   bucket refills to full once a second has passed since its last refill, and each packet takes one
   token. A packet with no token left is dropped. A packet from a new source is also dropped when
   `maxRateLimiters` buckets already exist.
2. **Touch.** If the source is a session member, its last-seen time is updated.
3. **Hook.** The application's packet hook runs (`onPacket` / `on_packet` / `_on_packet` in
   subclasses, `SetPacketHandler` in Go). Returning true consumes the packet.
4. **Dispatch** by type, as below.

Headers below are written `(sequence, sender, destination)`. A relay's own denials are
`CONNECT_DENY` with header `(0, 0, 0)`.

### HOST_REGISTER

- A session ID of 0 or below is dropped.
- If the session exists with another host address, the relay denies with `"Session already exists"`.
- If the session exists with the same address, the relay acknowledges again.
- Otherwise, if the source is currently a client in another session, it is removed from that
  session first (see *Removal*). Then the session is created with this host.
- The acknowledgement is `CONNECT_ACCEPT(clientId 1, sessionId, token = hostToken)` with header `(0, 0, 1)`.

### CONNECT_REQUEST

Ignored if the source is a host. Otherwise the relay checks, in this order:

| Check | Deny reason |
| --- | --- |
| session does not exist | `Session not found` |
| source already has a pending connect | *(ignored)* |
| clients across all sessions ≥ `maxTotalConnections` | `Relay full` |
| clients in the session ≥ `maxClientsPerSession` | `Session full` |
| pending connects ≥ `maxPendingConnections` | `Relay busy` |

If every check passes, the source joins the session's FIFO of pending connects. The request is
forwarded unchanged to the host, with header `(original sequence, 0, 1)`.

### CONNECT_ACCEPT (from a host)

Accepted only from the host of `payload.sessionId`, and only for client IDs 2-254.

1. If a pending reconnect exists for `sessionId:clientId`, the ID is rebound to the reconnecting
   address and the accept is forwarded there.
2. Otherwise the oldest pending connect of the session is popped. The ID is bound to that address
   and the accept is forwarded there.

Binding a client ID to an address replaces any earlier binding of either. The forwarded header is
`(original sequence, 1, clientId)`.

### CONNECT_DENY (from a host)

Accepted only from a host address.

- If the destination is 2-254 and a pending reconnect exists for `session:destination`, the deny is
  forwarded to that reconnecting address with header `(sequence, 1, destination)`, and the
  pending entry is removed.
- Otherwise the oldest pending connect of the session is popped, and the deny is forwarded to it
  with header `(sequence, 1, 0)`.

### RECONNECT_REQUEST

Ignored if the source is a host. If the session does not exist, the relay denies with
`Session not found`. A new `sessionId:previousClientId` entry is refused with `Relay busy` when
`maxPendingConnections` reconnects are already pending. The entry stores the requesting address,
and the stored address is replaced if the client asks again. Only a new entry is forwarded to the
host, with header `(original sequence, previousClientId, 1)`. **The member's address does not
change until the host accepts.**

### DISCONNECT_NOTICE

If the source is a member, it is removed (see *Removal*), and the notice the others receive
carries the original sequence. Any pending connect or reconnect from the source is dropped, and
so are its rate limiter and DTLS session.

### Everything else (routing)

- The source must be a member, and the header's sender must equal its client ID. Anything else is
  dropped, so spoofed sender IDs never get through.
- `SESSION_CONFIG` and `PACKET_TYPE_REGISTRY` are routed only when sent by the host.
- A `PING` to destination 0 is a keepalive. The relay answers it itself with
  `PONG(timestamp)`, header `(0, 0, senderId)`.
- A packet to destination 0 goes to every other member of the session. A packet to a member's ID
  goes to that member. Any other destination is dropped. Packets are forwarded unchanged.

### Removal and eviction

Removing a member sends `DISCONNECT_NOTICE` with header `(sequence, memberId, 0)` to every other
member. Removing a host ends its session: every member and every pending connect and reconnect of
the session is dropped.

Every `relayCleanupIntervalMs`, the relay removes members silent for longer than
`relayClientTimeoutMs`, hosts before clients. It also drops pending connects, pending reconnects
and rate limiters older than the same timeout, and DTLS sessions (handshaking or established)
that have received nothing for that long.

## Host

### Start

`HOST_REGISTER(sessionId, random non-zero token)` with header `(seq, 1, 0)`. The host then waits up
to `clientConnectionTimeoutMs` in total for `CONNECT_ACCEPT(clientId 1, sessionId)`, which means
`RUNNING`. A `CONNECT_DENY` or the timeout means `FAILED`.

### Connect requests

Checked in this order; the deny header is `(seq, 1, 0)`:

| Check | Deny reason |
| --- | --- |
| name is not valid (1-64 UTF-8 bytes, no control characters, no leading or trailing space) | `Invalid name` |
| connected clients ≥ `maxClientsPerSession` | `Session full` |
| name is used by a connected or reserved client | `Name taken` |
| no free ID: the lowest ID 2-254 that is neither connected nor reserved | `Session full` |

A connect request that is accepted gets a fresh random non-zero token, then **admission**.

### Admission

The host sends, in this order:

1. `CONNECT_ACCEPT(id, sessionId, token)` with header `(seq, 1, 0)`
2. `SESSION_CONFIG(version 1, hostSessionTickRate, hostSessionMaxPacketSize)` with header
   `(seq, 1, id)`. This packet is tracked: it is resent every `hostAckTimeoutMs` until an `ACK`
   carries its sequence. After `hostMaxAckRetries` resends it is abandoned with a warning.
3. `PACKET_TYPE_REGISTRY` with the registered game packet types (always sent, possibly empty) and
   header `(seq, 1, id)`

Then the connect callback fires with `(id, name, sessionId)`.

### Reconnect requests

The deny header is `(seq, 1, previousClientId)`. A request is denied with `Reconnect denied` when
its session ID differs, its ID is neither connected nor reserved, or its token does not match.
A request for a reserved ID is denied with `Token expired` when the reservation is older than
`hostSessionTokenTimeoutMs`. Reservations are also purged on every loop iteration, after which the
same request gets `Reconnect denied`. A valid request, for a reserved ID or for a still-connected
one (an address change), gets a new token and admission. The deny callback fires with
`(name, reason)` whenever the requester's name is known.

### Other packets

| Packet | Behaviour |
| --- | --- |
| `PING` from a client | `PONG(timestamp)` with header `(seq, 1, sender)`; ping callback `(sender)` |
| `ACK` | each sequence acknowledges a tracked `SESSION_CONFIG` or reliable packet |
| `DISCONNECT_NOTICE` from a connected client | client becomes reserved (ID, name and token kept, timestamped); disconnect callback `(id)` |
| game packet (type ≥ `0x10`) | game packet callback `(type, sender, payload, sequence)` |
| anything else | ignored |

### Loop

On every iteration the host handles waiting packets, resends due `SESSION_CONFIG`s and reliable
packets (firing the delivery-failed callback for each reliable packet given up on), and purges
expired reservations. Every `hostPingIntervalMs` it sends a keepalive `PING` to the relay
(destination 0), so an idle host is never evicted.

### Stop

The host keeps handling packets for up to `hostGracefulShutdownTimeoutMs` while `SESSION_CONFIG`
ACKs are outstanding. It then sends `DISCONNECT_NOTICE` with header `(seq, 1, 0)` and closes its socket.

## Client

### Connect

The name is validated locally first, with the same rule the host applies. The client sends
`CONNECT_REQUEST(version 1, name, sessionId, gameId 0)` with header `(seq, 0, 1)`. It then waits
up to `clientConnectionTimeoutMs` in total. A `CONNECT_ACCEPT` whose session ID matches and whose
client ID is 2-254 means `RUNNING`. Any other accept is ignored. A `CONNECT_DENY` or the timeout
means `FAILED`, and `connect` returns false.

### Running

Packets addressed to neither 0 nor the client's own ID are dropped.

| Packet | Behaviour |
| --- | --- |
| `SESSION_CONFIG` from 1 | stored; `ACK([sequence])` with header `(seq, id, 1)`; config callback |
| `PACKET_TYPE_REGISTRY` from 1 | registry callback |
| `PING` from a peer | `PONG(timestamp)` with header `(seq, id, sender)` |
| `PONG` | pong callback |
| `ACK` | acknowledges tracked reliable packets |
| `DISCONNECT_NOTICE` | disconnect callback `(sender)`. Sender 1 means the session ended. The client's state does not change. |
| game packet | game packet callback `(type, sender, payload, sequence)` |
| anything else | ignored |

Every `clientPingIntervalMs` the client sends `PING(wall-clock ms)` with header `(seq, id, 1)`.

### Stop

The client sends `DISCONNECT_NOTICE` with header `(seq, id, 0)` and closes its socket.

### Reconnect

`reconnect(maxAttempts)` needs an earlier successful connect. An argument of 0 or below means
`clientMaxReconnectAttempts`. The client waits before every attempt except the first, starting at
`clientInitialReconnectDelayMs` and doubling up to `clientMaxReconnectDelayMs`. If the socket
was closed, a new one is opened. With DTLS configured, every attempt opens a new socket and
handshakes again, since the relay may have discarded the old session.

Each attempt sends `RECONNECT_REQUEST(token, sessionId, id)` with header `(seq, id, 1)` and waits
up to `clientConnectionTimeoutMs`. A `CONNECT_ACCEPT` for the same session and ID stores the new
token, restarts the ping timer and moves the client to `RUNNING`. A `CONNECT_DENY` ends all
attempts at once. While reconnecting, the processing loop does nothing.

## Sending game packets (hosts and clients)

| Operation | Rules |
| --- | --- |
| `sendPacket(payload, type, dest)` → sequence | type `0x10`-`0xFF`. Destination 0-254: hosts may not send to 1, and 255 is never allowed. The payload may be at most the session's max packet size (a host's own `hostSessionMaxPacketSize`; for a client, the value from `SESSION_CONFIG` once one has arrived). |
| `sendReliablePacket(payload, type, dest)` → sequence | the same rules, but the destination must be a single peer: 2-254 from a host, 1-254 from a client. The same bytes are resent every `reliablePacketTimeoutMs` until an `ACK` arrives. After `reliablePacketMaxRetries` resends, the next timeout fires the delivery-failed callback `(sequence)`. |
| `acknowledgePacket(sender, sequence)` → bool | sends `ACK([sequence])` to the sender and returns true the first time that `(sender, sequence)` is acknowledged. The last 1024 sequences of each sender are remembered. |

A receiver calls `acknowledgePacket` from its game packet callback, and applies the packet only
when it returns true, so duplicates are ignored.

## Game packet registry

`register(id, name, description)`: the ID must be `0x10`-`0xFF` and not already registered. The
name and description must be well-formed Unicode (checked first, as "name is not valid Unicode" or
"description is not valid Unicode"); the name may be up to 64 UTF-8 bytes and the description up
to 255. At most 100 types can be registered. Types are advertised in registration order.
