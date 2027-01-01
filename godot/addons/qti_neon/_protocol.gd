## Wire format: packet constants, encoding and decoding.
##
## Every packet is an 8-byte header followed by a payload:
## [codeblock]
## [0-1]  Magic 0x4E45, little-endian (bytes 0x45 0x4E)
## [2]    Protocol version (0x01)
## [3]    Packet type
## [4-5]  Sequence number (uint16, little-endian)
## [6]    Sender client ID
## [7]    Destination client ID (0 = broadcast, 1 = host)
## [/codeblock]
##
## [method decode_packet] returns a packet as a [Dictionary] with [code]type[/code],
## [code]sequence[/code], [code]client_id[/code], [code]destination[/code] and
## [code]payload[/code] keys, or an empty [Dictionary] if the datagram is malformed.
## The payload is a [Dictionary] whose keys match [code]conformance/vectors.json[/code];
## game packets (type 0x10 and above) carry their bytes under [code]payload[/code].
## 64-bit values (tokens, timestamps) are held in an [int] with the same bit pattern.
##
## [method encode_packet] returns the packet bytes, or an empty [PackedByteArray] if the
## payload breaks a rule that [method decode_packet] enforces.

## First magic byte.
const MAGIC_0 := 0x45
## Second magic byte.
const MAGIC_1 := 0x4E
## Wire protocol version.
const PROTO_VERSION := 0x01
## Size of the packet header in bytes.
const HEADER_SIZE := 8

## Largest UTF-8 byte length of a player name or packet type name.
const MAX_NAME_LENGTH := 64
## Largest UTF-8 byte length of a [code]CONNECT_DENY[/code] reason.
const MAX_REASON_LENGTH := 256
## Largest UTF-8 byte length of a packet type description.
const MAX_DESCRIPTION_LENGTH := 255
## Largest number of entries in a registry or sequences in an ACK.
const MAX_ENTRY_COUNT := 100

## A client asks to join a session.
const PT_CONNECT_REQUEST := 0x01
## A connection or host registration is accepted.
const PT_CONNECT_ACCEPT := 0x02
## A connection is refused.
const PT_CONNECT_DENY := 0x03
## The host sends session parameters to a client.
const PT_SESSION_CONFIG := 0x04
## The host advertises its game packet types.
const PT_PACKET_TYPE_REGISTRY := 0x05
## A host registers its session with the relay.
const PT_HOST_REGISTER := 0x06
## Keepalive carrying a timestamp.
const PT_PING := 0x0B
## Reply to a ping, echoing its timestamp.
const PT_PONG := 0x0C
## A peer is leaving.
const PT_DISCONNECT_NOTICE := 0x0D
## Acknowledges sequence numbers.
const PT_ACK := 0x0E
## A client asks to resume its place in a session.
const PT_RECONNECT_REQUEST := 0x0F
## Lowest packet type available to games.
const PT_GAME_MIN := 0x10

const _PAYLOAD_NAMES := {
	PT_CONNECT_REQUEST: "connect_request",
	PT_CONNECT_ACCEPT: "connect_accept",
	PT_CONNECT_DENY: "connect_deny",
	PT_SESSION_CONFIG: "session_config",
	PT_PACKET_TYPE_REGISTRY: "packet_type_registry",
	PT_HOST_REGISTER: "host_register",
	PT_PING: "ping",
	PT_PONG: "pong",
	PT_DISCONNECT_NOTICE: "disconnect_notice",
	PT_ACK: "ack",
	PT_RECONNECT_REQUEST: "reconnect_request",
}


## Returns [code]true[/code] if [param type_byte] is a game packet type (0x10-0xFF).
static func is_game_packet(type_byte: int) -> bool:
	return type_byte >= PT_GAME_MIN and type_byte <= 0xFF


## Returns [code]true[/code] if [param type_byte] is a known packet type.
static func is_known_type(type_byte: int) -> bool:
	return is_game_packet(type_byte) or _PAYLOAD_NAMES.has(type_byte)


## Returns [code]true[/code] if [param name] is acceptable as a player name: 1-64 UTF-8 bytes,
## no control characters (below U+0020, or U+007F) and no leading or trailing space.
static func is_valid_name(name: String) -> bool:
	if name.is_empty() or _has_surrogate(name):
		return false
	if name.to_utf8_buffer().size() > MAX_NAME_LENGTH:
		return false
	for i in name.length():
		var c := name.unicode_at(i)
		if c < 0x20 or c == 0x7F:
			return false
	return name[0] != " " and name[name.length() - 1] != " "


## Returns [code]true[/code] if [param bytes] is well-formed UTF-8 (no overlong forms,
## surrogates or code points above U+10FFFF).
static func is_valid_utf8(bytes: PackedByteArray) -> bool:
	var i := 0
	var n := bytes.size()
	while i < n:
		var b := bytes[i]
		if b < 0x80:
			i += 1
			continue
		var count := 0
		var cp := 0
		var minimum := 0
		if b >= 0xC2 and b <= 0xDF:
			count = 1
			cp = b & 0x1F
			minimum = 0x80
		elif b >= 0xE0 and b <= 0xEF:
			count = 2
			cp = b & 0x0F
			minimum = 0x800
		elif b >= 0xF0 and b <= 0xF4:
			count = 3
			cp = b & 0x07
			minimum = 0x10000
		else:
			return false
		if i + count >= n:
			return false
		for k in range(1, count + 1):
			var c := bytes[i + k]
			if (c & 0xC0) != 0x80:
				return false
			cp = (cp << 6) | (c & 0x3F)
		if cp < minimum or cp > 0x10FFFF or (cp >= 0xD800 and cp <= 0xDFFF):
			return false
		i += count + 1
	return true


## Formats an unsigned 64-bit value held in [param value] as a decimal string.
static func u64_to_string(value: int) -> String:
	if value >= 0:
		return str(value)
	var half := (value >> 1) & 0x7FFFFFFFFFFFFFFF
	return str(half / 5) + str((half % 5) * 2 + (value & 1))


## Returns the current wall-clock time in milliseconds since the Unix epoch.
static func now_unix_ms() -> int:
	return int(Time.get_unix_time_from_system() * 1000.0)


## Decodes a datagram. Returns an empty [Dictionary] if it is malformed.
static func decode_packet(data: PackedByteArray) -> Dictionary:
	if data.size() < HEADER_SIZE:
		return {}
	if data[0] != MAGIC_0 or data[1] != MAGIC_1 or data[2] != PROTO_VERSION:
		return {}
	var type_byte: int = data[3]
	if not is_known_type(type_byte):
		return {}
	var payload := decode_payload(type_byte, data.slice(HEADER_SIZE))
	if payload.is_empty():
		return {}
	return {
		"type": type_byte,
		"sequence": data.decode_u16(4),
		"client_id": data[6],
		"destination": data[7],
		"payload": payload,
	}


## Encodes a packet. Returns an empty [PackedByteArray] if the payload is invalid.
static func encode_packet(type_byte: int, sequence: int, client_id: int, destination: int,
		payload: Dictionary) -> PackedByteArray:
	if not is_known_type(type_byte):
		return PackedByteArray()
	var body: Variant = encode_payload(type_byte, payload)
	if body == null:
		return PackedByteArray()
	var out := PackedByteArray()
	out.resize(HEADER_SIZE)
	out[0] = MAGIC_0
	out[1] = MAGIC_1
	out[2] = PROTO_VERSION
	out[3] = type_byte
	out.encode_u16(4, sequence & 0xFFFF)
	out[6] = client_id & 0xFF
	out[7] = destination & 0xFF
	out.append_array(body as PackedByteArray)
	return out


## Decodes the payload of a packet of [param type_byte]. Returns an empty [Dictionary] if malformed.
static func decode_payload(type_byte: int, p: PackedByteArray) -> Dictionary:
	if is_game_packet(type_byte):
		return {"type": "game_packet", "payload": p}
	var out := {}
	match type_byte:
		PT_CONNECT_REQUEST:
			if p.size() < 3:
				return {}
			var name_len: int = p.decode_u16(1)
			if name_len < 1 or name_len > MAX_NAME_LENGTH or p.size() < 3 + name_len + 8:
				return {}
			var player: Variant = _decode_string(p.slice(3, 3 + name_len))
			if player == null:
				return {}
			out = {
				"client_version": p[0],
				"name": player,
				"session_id": p.decode_s32(3 + name_len),
				"game_id": p.decode_s32(7 + name_len),
			}
		PT_CONNECT_ACCEPT:
			if p.size() < 13:
				return {}
			out = {"client_id": p[0], "session_id": p.decode_s32(1), "token": p.decode_u64(5)}
		PT_CONNECT_DENY:
			if p.size() < 2:
				return {}
			var reason_len: int = p.decode_u16(0)
			if reason_len < 1 or reason_len > MAX_REASON_LENGTH or p.size() < 2 + reason_len:
				return {}
			var reason: Variant = _decode_string(p.slice(2, 2 + reason_len))
			if reason == null:
				return {}
			out = {"reason": reason}
		PT_SESSION_CONFIG:
			if p.size() < 5:
				return {}
			out = {"version": p[0], "tick_rate": p.decode_s16(1), "max_packet_size": p.decode_s16(3)}
		PT_PACKET_TYPE_REGISTRY:
			if p.size() < 2:
				return {}
			var count: int = p.decode_u16(0)
			if count > MAX_ENTRY_COUNT:
				return {}
			var offset := 2
			var entries: Array = []
			for _i in count:
				if p.size() - offset < 3:
					return {}
				var packet_id: int = p[offset]
				var entry_name_len: int = p[offset + 1]
				if entry_name_len > MAX_NAME_LENGTH:
					return {}
				offset += 2
				if p.size() - offset < entry_name_len:
					return {}
				var entry_name: Variant = _decode_string(p.slice(offset, offset + entry_name_len))
				if entry_name == null:
					return {}
				offset += entry_name_len
				if p.size() - offset < 1:
					return {}
				var desc_len: int = p[offset]
				offset += 1
				if p.size() - offset < desc_len:
					return {}
				var desc: Variant = _decode_string(p.slice(offset, offset + desc_len))
				if desc == null:
					return {}
				offset += desc_len
				entries.append({"packet_id": packet_id, "name": entry_name, "description": desc})
			out = {"entries": entries}
		PT_HOST_REGISTER:
			if p.size() < 12:
				return {}
			out = {"session_id": p.decode_s32(0), "host_token": p.decode_u64(4)}
		PT_PING:
			if p.size() < 8:
				return {}
			out = {"timestamp": p.decode_u64(0)}
		PT_PONG:
			if p.size() < 8:
				return {}
			out = {"original_timestamp": p.decode_u64(0)}
		PT_DISCONNECT_NOTICE:
			out = {}
		PT_ACK:
			if p.size() < 2:
				return {}
			var seq_count: int = p.decode_u16(0)
			if seq_count > MAX_ENTRY_COUNT or p.size() < 2 + seq_count * 2:
				return {}
			var seqs: Array = []
			for i in seq_count:
				seqs.append(p.decode_u16(2 + i * 2))
			out = {"sequences": seqs}
		PT_RECONNECT_REQUEST:
			if p.size() < 13:
				return {}
			out = {"token": p.decode_u64(0), "session_id": p.decode_s32(8), "previous_client_id": p[12]}
		_:
			return {}
	out["type"] = _PAYLOAD_NAMES[type_byte]
	return out


## Encodes the payload of a packet of [param type_byte]. Returns [code]null[/code] if it is invalid.
static func encode_payload(type_byte: int, d: Dictionary) -> Variant:
	if is_game_packet(type_byte):
		var raw: Variant = d.get("payload")
		return raw if raw is PackedByteArray else null
	var p := PackedByteArray()
	match type_byte:
		PT_CONNECT_REQUEST:
			var nb: Variant = _encode_string(d.get("name"), 1, MAX_NAME_LENGTH)
			if nb == null:
				return null
			var name_bytes: PackedByteArray = nb
			p.resize(3)
			p[0] = int(d.get("client_version", PROTO_VERSION)) & 0xFF
			p.encode_u16(1, name_bytes.size())
			p.append_array(name_bytes)
			var tail := PackedByteArray()
			tail.resize(8)
			tail.encode_s32(0, int(d.get("session_id", 0)))
			tail.encode_s32(4, int(d.get("game_id", 0)))
			p.append_array(tail)
		PT_CONNECT_ACCEPT:
			p.resize(13)
			p[0] = int(d.get("client_id", 0)) & 0xFF
			p.encode_s32(1, int(d.get("session_id", 0)))
			p.encode_u64(5, int(d.get("token", 0)))
		PT_CONNECT_DENY:
			var rb: Variant = _encode_string(d.get("reason"), 1, MAX_REASON_LENGTH)
			if rb == null:
				return null
			p.resize(2)
			p.encode_u16(0, (rb as PackedByteArray).size())
			p.append_array(rb)
		PT_SESSION_CONFIG:
			p.resize(5)
			p[0] = int(d.get("version", PROTO_VERSION)) & 0xFF
			p.encode_s16(1, int(d.get("tick_rate", 0)))
			p.encode_s16(3, int(d.get("max_packet_size", 0)))
		PT_PACKET_TYPE_REGISTRY:
			var entries: Array = d.get("entries", [])
			if entries.size() > MAX_ENTRY_COUNT:
				return null
			p.resize(2)
			p.encode_u16(0, entries.size())
			for e in entries:
				var en: Variant = _encode_string(e.get("name"), 0, MAX_NAME_LENGTH)
				var ed: Variant = _encode_string(e.get("description", ""), 0, MAX_DESCRIPTION_LENGTH)
				if en == null or ed == null:
					return null
				p.append(int(e.get("packet_id", 0)) & 0xFF)
				p.append((en as PackedByteArray).size())
				p.append_array(en)
				p.append((ed as PackedByteArray).size())
				p.append_array(ed)
		PT_HOST_REGISTER:
			p.resize(12)
			p.encode_s32(0, int(d.get("session_id", 0)))
			p.encode_u64(4, int(d.get("host_token", 0)))
		PT_PING:
			p.resize(8)
			p.encode_u64(0, int(d.get("timestamp", 0)))
		PT_PONG:
			p.resize(8)
			p.encode_u64(0, int(d.get("original_timestamp", 0)))
		PT_DISCONNECT_NOTICE:
			pass
		PT_ACK:
			var seqs: Array = d.get("sequences", [])
			if seqs.size() > MAX_ENTRY_COUNT:
				return null
			p.resize(2 + seqs.size() * 2)
			p.encode_u16(0, seqs.size())
			for i in seqs.size():
				p.encode_u16(2 + i * 2, int(seqs[i]) & 0xFFFF)
		PT_RECONNECT_REQUEST:
			p.resize(13)
			p.encode_u64(0, int(d.get("token", 0)))
			p.encode_s32(8, int(d.get("session_id", 0)))
			p[12] = int(d.get("previous_client_id", 0)) & 0xFF
		_:
			return null
	return p


static func _has_surrogate(s: String) -> bool:
	for i in s.length():
		var c := s.unicode_at(i)
		if c >= 0xD800 and c <= 0xDFFF:
			return true
	return false


static func _decode_string(bytes: PackedByteArray) -> Variant:
	if not is_valid_utf8(bytes):
		return null
	return bytes.get_string_from_utf8()


static func _encode_string(value: Variant, minimum: int, maximum: int) -> Variant:
	if not value is String or _has_surrogate(value):
		return null
	var bytes: PackedByteArray = (value as String).to_utf8_buffer()
	if bytes.size() < minimum or bytes.size() > maximum:
		return null
	return bytes
