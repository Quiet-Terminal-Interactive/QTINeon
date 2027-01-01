## Socket used by [NeonHost] and [NeonClient]: one UDP (optionally DTLS) connection to the relay.
##
## Datagrams from any address other than the relay are discarded, as are datagrams shorter
## than a header or (with [member NeonConfig.enforce_buffer_size]) longer than
## [member NeonConfig.buffer_size]. With DTLS, only decrypted records are delivered.
## Safe to use from several threads.

const _Proto = preload("res://addons/qti_neon/_protocol.gd")

## Kernel receive buffer requested for the socket (4 MiB).
const RECEIVE_BUFFER_BYTES := 4 * 1024 * 1024

var _udp: PacketPeerUDP = null
var _dtls: PacketPeerDTLS = null
var _config: NeonConfig
var _mutex := Mutex.new()


func _init(config: NeonConfig) -> void:
	_config = config


## Splits [code]"host:port"[/code]. Returns [code]{"host": String, "port": int}[/code], or an
## empty [Dictionary] if the format or port (1-65535) is invalid.
static func split_address(address: String) -> Dictionary:
	var colon := address.rfind(":")
	if colon <= 0 or colon == address.length() - 1:
		return {}
	var port_text := address.substr(colon + 1)
	if not port_text.is_valid_int() or port_text.begins_with("+") or port_text.begins_with("-"):
		return {}
	var port := port_text.to_int()
	if port < 1 or port > 65535:
		return {}
	return {"host": address.left(colon), "port": port}


## Parses [code]"host:port"[/code] and resolves the host to an IPv4 address.
## Returns [code]{"host", "ip", "port"}[/code], or an empty [Dictionary] on failure.
static func parse_address(address: String) -> Dictionary:
	var parts := split_address(address)
	if parts.is_empty():
		return {}
	var ip := IP.resolve_hostname(parts["host"], IP.TYPE_IPV4)
	if ip.is_empty():
		return {}
	parts["ip"] = ip
	return parts


## Opens the socket towards [param relay] (a [method parse_address] result) and, with DTLS,
## completes the handshake within [param timeout_ms]. Returns an empty string on success.
func open(relay: Dictionary, timeout_ms: int) -> String:
	close()
	var udp := PacketPeerUDP.new()
	var err := udp.bind(0, "0.0.0.0", RECEIVE_BUFFER_BYTES)
	if err != OK:
		return "bind failed: %s" % error_string(err)
	err = udp.connect_to_host(relay["ip"], relay["port"])
	if err != OK:
		udp.close()
		return "connect failed: %s" % error_string(err)
	if _config.dtls_config == null:
		_mutex.lock()
		_udp = udp
		_mutex.unlock()
		return ""
	var dtls := PacketPeerDTLS.new()
	err = dtls.connect_to_peer(udp, relay["host"], _config.dtls_config.build_tls_options(relay["host"]))
	if err != OK:
		udp.close()
		return "DTLS setup failed: %s" % error_string(err)
	var deadline := Time.get_ticks_msec() + timeout_ms
	while true:
		dtls.poll()
		var status := dtls.get_status()
		if status == PacketPeerDTLS.STATUS_CONNECTED:
			break
		if status != PacketPeerDTLS.STATUS_HANDSHAKING or Time.get_ticks_msec() >= deadline:
			dtls.disconnect_from_peer()
			udp.close()
			return "DTLS handshake failed"
		OS.delay_msec(5)
	_mutex.lock()
	_udp = udp
	_dtls = dtls
	_mutex.unlock()
	return ""


## Sends [param data] to the relay. Returns a Godot [Error] code.
func send(data: PackedByteArray) -> Error:
	_mutex.lock()
	var err: Error = ERR_UNCONFIGURED
	if _dtls != null:
		err = _dtls.put_packet(data)
	elif _udp != null:
		err = _udp.put_packet(data)
	_mutex.unlock()
	return err


## Returns the next acceptable datagram, or an empty [PackedByteArray] if none is waiting.
func receive() -> PackedByteArray:
	_mutex.lock()
	var out := PackedByteArray()
	while true:
		var data := _next_datagram()
		if data == null:
			break
		var bytes: PackedByteArray = data
		if bytes.size() < _Proto.HEADER_SIZE:
			continue
		if _config.enforce_buffer_size and bytes.size() > _config.buffer_size:
			continue
		out = bytes
		break
	_mutex.unlock()
	return out


## Returns the next well-formed packet (see [method _Proto.decode_packet]), or an empty
## [Dictionary] if none is waiting. Malformed packets are discarded.
func receive_packet() -> Dictionary:
	while true:
		var data := receive()
		if data.is_empty():
			return {}
		var packet := _Proto.decode_packet(data)
		if not packet.is_empty():
			return packet
	return {}


## Waits up to [param timeout_ms] for the next well-formed packet. Returns an empty
## [Dictionary] on timeout.
func receive_packet_timeout(timeout_ms: int) -> Dictionary:
	var deadline := Time.get_ticks_msec() + timeout_ms
	while true:
		var packet := receive_packet()
		if not packet.is_empty():
			return packet
		if Time.get_ticks_msec() >= deadline or is_closed():
			return {}
		OS.delay_msec(1)
	return {}


func _next_datagram() -> Variant:
	if _dtls != null:
		_dtls.poll()
		if _dtls.get_status() != PacketPeerDTLS.STATUS_CONNECTED or _dtls.get_available_packet_count() == 0:
			return null
		return _dtls.get_packet()
	if _udp == null or _udp.get_available_packet_count() == 0:
		return null
	return _udp.get_packet()


## Returns the local UDP port, or 0 if closed.
func local_port() -> int:
	_mutex.lock()
	var port := _udp.get_local_port() if _udp != null else 0
	_mutex.unlock()
	return port


## Returns [code]true[/code] if the socket is closed.
func is_closed() -> bool:
	_mutex.lock()
	var closed := _udp == null
	_mutex.unlock()
	return closed


## Closes the socket.
func close() -> void:
	_mutex.lock()
	if _dtls != null:
		_dtls.disconnect_from_peer()
		_dtls = null
	if _udp != null:
		_udp.close()
		_udp = null
	_mutex.unlock()
