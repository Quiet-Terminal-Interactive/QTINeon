# Neon Wire Protocol

Version 1 — all multi-byte fields are **little-endian**. QTI Neon 2.0.0 libraries still speak version 1, so they interoperate with 1.x peers. `conformance/vectors.json` holds byte-exact examples of valid and invalid packets that every implementation is tested against.

## Packet Structure

Every packet is a fixed 8-byte header followed by a variable-length payload.

```
Offset  Size  Field
──────────────────────────────────────────────
  0      2    Magic        (0x4E45; bytes 0x45 0x4E)
  2      1    Version      (currently 0x01)
  3      1    Packet Type  (see table below)
  4      2    Sequence     (uint16, wraps 65535→0)
  6      1    Client ID    (sender)
  7      1    Destination  (0=broadcast, 1=host, 2-254=client)
```

## Packet Types

| Byte    | Name                   | Sender       | Description                                     |
| ------- | ---------------------- | ------------ | ----------------------------------------------- |
| `0x01`  | `CONNECT_REQUEST`      | Client       | Join a session                                  |
| `0x02`  | `CONNECT_ACCEPT`       | Relay / Host | Connection approved                             |
| `0x03`  | `CONNECT_DENY`         | Relay / Host | Connection rejected                             |
| `0x04`  | `SESSION_CONFIG`       | Host         | Tick rate, max packet size (reliably delivered) |
| `0x05`  | `PACKET_TYPE_REGISTRY` | Host         | Advertise game packet type names                |
| `0x06`  | `HOST_REGISTER`        | Host         | Register a new session with the relay           |
| `0x0B`  | `PING`                 | Any          | Keepalive request                               |
| `0x0C`  | `PONG`                 | Any          | Keepalive response                              |
| `0x0D`  | `DISCONNECT_NOTICE`    | Any          | Clean disconnect notification                   |
| `0x0E`  | `ACK`                  | Any          | Acknowledge reliably-delivered packets          |
| `0x0F`  | `RECONNECT_REQUEST`    | Client       | Rejoin with session token                       |
| `0x10+` | `GAME_PACKET`          | Any          | Application-defined; type byte ≥ 0x10           |

## Payload Formats

All payloads follow the 8-byte header. All multi-byte fields are little-endian. Offsets are relative to the first payload byte (byte 8 of the full packet). `N`, `M`, `K` denote variable lengths determined by the preceding length field.

### CONNECT_REQUEST (0x01)

| Offset | Size | Field           | Type   | Notes       |
| ------ | ---- | --------------- | ------ | ----------- |
| 0      | 1    | `clientVersion` | uint8  |             |
| 1      | 2    | `nameLen`       | uint16 | 1–64        |
| 3      | N    | `name`          | UTF-8  | N = nameLen |
| 3+N    | 4    | `sessionId`     | int32  |             |
| 7+N    | 4    | `gameId`        | int32  |             |

### CONNECT_ACCEPT (0x02)

| Offset | Size | Field       | Type   | Notes                                    |
| ------ | ---- | ----------- | ------ | ---------------------------------------- |
| 0      | 1    | `clientId`  | uint8  | assigned by host/relay                   |
| 1      | 4    | `sessionId` | int32  |                                          |
| 5      | 8    | `token`     | uint64 | reconnect token (host: random, non-zero) |

### CONNECT_DENY (0x03)

| Offset | Size | Field       | Type   | Notes         |
| ------ | ---- | ----------- | ------ | ------------- |
| 0      | 2    | `reasonLen` | uint16 | 1–256         |
| 2      | N    | `reason`    | UTF-8  | N = reasonLen |

### SESSION_CONFIG (0x04)

Reliably delivered; clients ACK this packet.

| Offset | Size | Field           | Type  | Notes |
| ------ | ---- | --------------- | ----- | ----- |
| 0      | 1    | `version`       | uint8 |       |
| 1      | 2    | `tickRate`      | int16 |       |
| 3      | 2    | `maxPacketSize` | int16 |       |

### PACKET_TYPE_REGISTRY (0x05)

| Offset | Size | Field        | Type   | Notes                        |
| ------ | ---- | ------------ | ------ | ---------------------------- |
| 0      | 2    | `entryCount` | uint16 | 0–100                        |
| 2      | …    | entries      | —      | entryCount × PacketTypeEntry |

Each **PacketTypeEntry**:

| Offset | Size | Field         | Type  | Notes       |
| ------ | ---- | ------------- | ----- | ----------- |
| 0      | 1    | `packetId`    | uint8 |             |
| 1      | 1    | `nameLen`     | uint8 | 0–64        |
| 2      | M    | `name`        | UTF-8 | M = nameLen |
| 2+M    | 1    | `descLen`     | uint8 | 0–255       |
| 3+M    | K    | `description` | UTF-8 | K = descLen |

### HOST_REGISTER (0x06)

| Offset | Size | Field       | Type   | Notes            |
| ------ | ---- | ----------- | ------ | ---------------- |
| 0      | 4    | `sessionId` | int32  |                  |
| 4      | 8    | `hostToken` | uint64 | random, non-zero |

### PING (0x0B)

| Offset | Size | Field       | Type   | Notes                                     |
| ------ | ---- | ----------- | ------ | ----------------------------------------- |
| 0      | 8    | `timestamp` | uint64 | sender wall-clock ms since the Unix epoch |

### PONG (0x0C)

| Offset | Size | Field               | Type   | Notes            |
| ------ | ---- | ------------------- | ------ | ---------------- |
| 0      | 8    | `originalTimestamp` | uint64 | echoed from PING |

### DISCONNECT_NOTICE (0x0D)

Empty payload (0 bytes).

### ACK (0x0E)

| Offset | Size | Field       | Type     | Notes     |
| ------ | ---- | ----------- | -------- | --------- |
| 0      | 2    | `count`     | uint16   | 0–100     |
| 2      | 2×K  | `sequences` | uint16[] | K = count |

### RECONNECT_REQUEST (0x0F)

| Offset | Size | Field              | Type   | Notes                          |
| ------ | ---- | ------------------ | ------ | ------------------------------ |
| 0      | 8    | `token`            | uint64 | from the latest CONNECT_ACCEPT |
| 8      | 4    | `sessionId`        | int32  |                                |
| 12     | 1    | `previousClientId` | uint8  |                                |

### GAME_PACKET (0x10–0xFF)

| Offset | Size | Field     | Type      | Notes               |
| ------ | ---- | --------- | --------- | ------------------- |
| 0      | N    | `payload` | raw bytes | application-defined |

Any packet type byte ≥ `0x10` is a game packet. The payload is opaque to the relay; its structure is defined by the application and advertised via `PACKET_TYPE_REGISTRY`.

## Connection Flow

```
Client                Relay                 Host
  │                     │                     │
  │──CONNECT_REQUEST────►│                     │
  │                     │──CONNECT_REQUEST────►│
  │                     │◄─CONNECT_ACCEPT──────│  (assigns clientId, token)
  │◄────CONNECT_ACCEPT──│                     │
  │                     │◄─SESSION_CONFIG──────│  (reliably, dest=clientId)
  │                     │◄─PACKET_TYPE_REGISTRY│  (sent right after SESSION_CONFIG)
  │◄────SESSION_CONFIG──│                     │
  │◄─PACKET_TYPE_REG────│                     │
  │──ACK────────────────►│                     │
  │                     │──ACK────────────────►│
  │                     │                     │
  │          [session active]                 │
```

## Host Registration Flow

```
Host                  Relay
  │                     │
  │──HOST_REGISTER──────►│  (sessionId, hostToken)
  │◄────CONNECT_ACCEPT───│  (clientId=1 signals relay acceptance)
  │                     │
  │    [ready to accept clients]
```

## Reconnect Flow

The relay buffers the new address without updating session state until the host validates the token.

```
Client (new addr)     Relay                 Host
  │                     │                     │
  │──RECONNECT_REQUEST──►│                     │
  │                     │──RECONNECT_REQUEST──►│  (forwarded to host)
  │                     │◄─CONNECT_ACCEPT──────│  (host validates token)
  │                     │  (relay updates peer address)
  │◄────CONNECT_ACCEPT──│                     │
  │                     │                     │
  │         [session resumed]                 │
```

If the host sends `CONNECT_DENY` instead (destination = the client's previous ID), the relay forwards the denial to the reconnecting address and drops the buffered attempt. The member's address is not changed.

## Disconnect Flow

```
Client                Relay                 Host / Peers
  │                     │                     │
  │──DISCONNECT_NOTICE──►│                     │
  │                     │──DISCONNECT_NOTICE──►│  (broadcast to all session peers)
  │                     │                     │
  │      [relay slot freed; host retains token for reconnect window]
```

## Routing Rules (Relay)

| Destination ID | Action                                                       |
| -------------- | ------------------------------------------------------------ |
| `0`            | Broadcast to all other members of the sender's session       |
| `1`-`254`      | Unicast to that member of the sender's session, if it exists |
| other          | Discarded                                                    |

The sender must be a session member whose header client ID matches the ID it was assigned. `SESSION_CONFIG` and `PACKET_TYPE_REGISTRY` are routed only from the host, and a `PING` to destination 0 is answered by the relay itself. The full rules, including the handshake packets, are in [ARCHITECTURE.md](ARCHITECTURE.md).

## DTLS

All Neon traffic can be optionally encrypted with DTLS 1.2. DTLS is relay-terminated: each peer performs a separate handshake with the relay, and verifies the relay certificate as described in [ARCHITECTURE.md](ARCHITECTURE.md). The Neon packet exchange is identical whether DTLS is enabled or not — encryption is transparent to the protocol.

When DTLS is active, the connection flow gains a handshake step before `CONNECT_REQUEST` /
`HOST_REGISTER`:

```
Host / Client         Relay
      │                  │
      │──ClientHello────►│
      │◄─HelloVerifyReq──│
      │──ClientHello────►│  (with cookie)
      │◄─ServerHello─────│
      │◄─Certificate─────│
      │◄─ServerHelloDone─│
      │──ClientKeyExch──►│
      │──ChangeCipher───►│
      │──Finished───────►│
      │◄─ChangeCipher────│
      │◄─Finished────────│
      │                  │
      │  [all subsequent Neon packets encrypted as DTLS application_data]
```

DTLS records are distinguished from Neon packets by their first byte: `0x14–0x17` (DTLS 1.2 content types) or `0x20–0x3F` (the DTLS 1.3 unified header, reserved so that a later version can use DTLS 1.3). The first byte of a Neon packet, `0x45`, falls outside both ranges, so there is no ambiguity.

## Decoding Rules

A receiver discards the whole packet if any of these holds:

- it is shorter than the 8-byte header, or the magic is not `0x4E45`, or the version is not `1`;
- the type is `0x00` or `0x07`-`0x0A` (reserved);
- the payload is shorter than its fixed fields, or a length field points past the end;
- a name is empty or over 64 bytes, a deny reason is empty or over 256 bytes, a registry entry name is over 64 bytes, or a registry or ACK has more than 100 entries;
- a string is not well-formed UTF-8.

Bytes after a complete payload are ignored. Senders never produce a packet that a receiver would discard: encoders refuse such values.

## Sequence Numbers

Each sender numbers its packets with an unsigned 16-bit counter that wraps `65535 → 0`. A reliable packet keeps the sequence it was first sent with when it is resent. A receiver detects duplicates by remembering the last 1024 sequences it acknowledged for each sender.

## Rate Limiting

The relay gives each source address a token bucket of `maxPacketsPerSecond` tokens (default 100). The bucket refills to full once a second has passed since its last refill. Each packet takes a token, and packets that arrive with none left are dropped.

## Reliable Delivery

`SESSION_CONFIG` is always delivered reliably. The host resends it until the client ACKs its sequence, and clients ACK every `SESSION_CONFIG` from the host automatically. Game packets are reliable when sent with `sendReliablePacket`:

- the sender resends the same bytes every `reliablePacketTimeoutMs` until an `ACK` carrying its sequence arrives from the destination;
- after `reliablePacketMaxRetries` resends, the next timeout reports the packet to the delivery-failed callback;
- the receiver calls `acknowledgePacket(sender, sequence)`, which sends the `ACK` and returns `false` for a duplicate.
