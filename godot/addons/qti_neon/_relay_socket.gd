## Socket used by [NeonRelay]: one bound UDP port shared by every peer.
##
## Peers are identified by [code]"ip:port"[/code] strings. Datagrams shorter than a header or
## (with [member NeonConfig.enforce_buffer_size]) longer than [member NeonConfig.buffer_size]
## are discarded. With DTLS, every peer must complete a handshake; plaintext is discarded.

const _Proto = preload("res://addons/qti_neon/_protocol.gd")

## Kernel receive buffer requested for the socket (4 MiB).
const RECEIVE_BUFFER_BYTES := 4 * 1024 * 1024

var _config: NeonConfig
var _udp: PacketPeerUDP = null
var _server: UDPServer = null
var _dtls_server: DTLSServer = null
var _handshaking: Dictionary = {}
var _dtls_peers: Dictionary = {}
## Time.get_ticks_msec() of the last activity per DTLS address: the handshake start, then every
## packet received.
var _last_active: Dictionary = {}
var _inbound: Array = []


func _init(config: NeonConfig) -> void:
	_config = config


## Binds to [param bind_address] on [member NeonConfig.relay_port]. Returns an empty string on success.
func bind(bind_address: String) -> String:
	var ip := bind_address
	if not ip.is_valid_ip_address():
		ip = IP.resolve_hostname(bind_address, IP.TYPE_IPV4)
		if ip.is_empty():
			return "cannot resolve bind address '%s'" % bind_address
	if _config.dtls_config == null:
		_udp = PacketPeerUDP.new()
		var err := _udp.bind(_config.relay_port, ip, RECEIVE_BUFFER_BYTES)
		if err != OK:
			_udp = null
			return "bind failed on port %d: %s" % [_config.relay_port, error_string(err)]
		return ""
	_server = UDPServer.new()
	_server.max_pending_connections = maxi(16, _config.max_pending_connections)
	var err2 := _server.listen(_config.relay_port, ip)
	if err2 != OK:
		_server = null
		return "bind failed on port %d: %s" % [_config.relay_port, error_string(err2)]
	_dtls_server = DTLSServer.new()
	err2 = _dtls_server.setup(_config.dtls_config.build_tls_options())
	if err2 != OK:
		_server.stop()
		_server = null
		return "DTLS setup failed: %s" % error_string(err2)
	return ""


## Returns the bound local port.
func local_port() -> int:
	if _udp != null:
		return _udp.get_local_port()
	if _server != null:
		return _server.get_local_port()
	return 0


## Returns the next well-formed packet as [code]{"packet": Dictionary, "source": String}[/code],
## or an empty [Dictionary] if none is waiting.
func receive_packet() -> Dictionary:
	while true:
		var raw := _receive_raw()
		if raw.is_empty():
			return {}
		var data: PackedByteArray = raw["data"]
		if data.size() < _Proto.HEADER_SIZE:
			continue
		if _config.enforce_buffer_size and data.size() > _config.buffer_size:
			continue
		var packet := _Proto.decode_packet(data)
		if packet.is_empty():
			continue
		return {"packet": packet, "source": raw["source"]}
	return {}


func _receive_raw() -> Dictionary:
	if _udp != null:
		if _udp.get_available_packet_count() == 0:
			return {}
		var data := _udp.get_packet()
		return {"data": data, "source": "%s:%d" % [_udp.get_packet_ip(), _udp.get_packet_port()]}
	if _server == null:
		return {}
	if _inbound.is_empty():
		_poll_dtls()
	if _inbound.is_empty():
		return {}
	return _inbound.pop_front()


func _poll_dtls() -> void:
	_server.poll()
	while _server.is_connection_available():
		var udp_peer := _server.take_connection()
		var key := "%s:%d" % [udp_peer.get_packet_ip(), udp_peer.get_packet_port()]
		var dtls_peer := _dtls_server.take_connection(udp_peer)
		if dtls_peer.get_status() == PacketPeerDTLS.STATUS_HANDSHAKING:
			_handshaking[key] = dtls_peer
			_last_active[key] = Time.get_ticks_msec()
		else:
			udp_peer.close()
	for key in _handshaking.keys():
		var peer: PacketPeerDTLS = _handshaking[key]
		peer.poll()
		match peer.get_status():
			PacketPeerDTLS.STATUS_CONNECTED:
				_handshaking.erase(key)
				_dtls_peers[key] = peer
			PacketPeerDTLS.STATUS_HANDSHAKING:
				pass
			_:
				_handshaking.erase(key)
				_last_active.erase(key)
	for key in _dtls_peers.keys():
		var peer: PacketPeerDTLS = _dtls_peers[key]
		peer.poll()
		if peer.get_status() != PacketPeerDTLS.STATUS_CONNECTED:
			_dtls_peers.erase(key)
			_last_active.erase(key)
			continue
		while peer.get_available_packet_count() > 0:
			_last_active[key] = Time.get_ticks_msec()
			_inbound.append({"data": peer.get_packet(), "source": key})


## Sends [param data] to [param address] ([code]"ip:port"[/code]). Returns a Godot [Error] code.
func send(data: PackedByteArray, address: String) -> Error:
	if _udp != null:
		var colon := address.rfind(":")
		_udp.set_dest_address(address.left(colon), address.substr(colon + 1).to_int())
		return _udp.put_packet(data)
	if _dtls_peers.has(address):
		return (_dtls_peers[address] as PacketPeerDTLS).put_packet(data)
	return ERR_DOES_NOT_EXIST


## Encodes and sends a packet. Returns a Godot [Error] code.
func send_packet(type_byte: int, sequence: int, sender: int, dest: int, payload: Dictionary,
		address: String) -> Error:
	var data := _Proto.encode_packet(type_byte, sequence, sender, dest, payload)
	if data.is_empty():
		return ERR_INVALID_DATA
	return send(data, address)


## Forgets the DTLS session with [param address], so the peer must handshake again.
func remove_dtls_session(address: String) -> void:
	if _dtls_peers.has(address):
		(_dtls_peers[address] as PacketPeerDTLS).disconnect_from_peer()
		_dtls_peers.erase(address)
	if _handshaking.has(address):
		(_handshaking[address] as PacketPeerDTLS).disconnect_from_peer()
		_handshaking.erase(address)
	_last_active.erase(address)


## Discards DTLS sessions, handshaking or established, that have received nothing for
## [param idle_ms] milliseconds. The relay calls this on every cleanup pass. Returns how many
## were discarded.
func expire_dtls_sessions(idle_ms: int) -> int:
	var cutoff := Time.get_ticks_msec() - idle_ms
	var stale: Array = []
	for key in _last_active:
		if _last_active[key] < cutoff:
			stale.append(key)
	for key in stale:
		remove_dtls_session(key)
	return stale.size()


## Closes the socket.
func close() -> void:
	for peer in _dtls_peers.values():
		(peer as PacketPeerDTLS).disconnect_from_peer()
	_dtls_peers.clear()
	_handshaking.clear()
	_last_active.clear()
	_inbound.clear()
	_dtls_server = null
	if _server != null:
		_server.stop()
		_server = null
	if _udp != null:
		_udp.close()
		_udp = null


## Returns [code]true[/code] if the socket is closed.
func is_closed() -> bool:
	return _udp == null and _server == null
