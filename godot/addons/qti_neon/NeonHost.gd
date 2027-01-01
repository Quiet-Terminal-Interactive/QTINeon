## Session host: registers a session with a [NeonRelay] and admits clients.
##
## The host assigns client IDs and reconnect tokens, delivers [code]SESSION_CONFIG[/code]
## reliably, answers pings and hands game packets to the application. Its behaviour is the
## same in every QTI Neon implementation; see ARCHITECTURE.md.
## [codeblock]
## var host := NeonHost.new(42, "relay.example.com:7777")
## host.set_client_connect_callback(func(id: int, name: String, sid: int) -> void: print(name, " joined"))
## host.set_unhandled_packet_callback(func(type: int, from: int, payload: PackedByteArray, seq: int) -> void: pass)
## var thread := Thread.new()
## thread.start(host.start_and_run)
## [/codeblock]
## Instead of [method start_and_run] you can call [method start] and then
## [method process_packets] from your own loop. Callbacks run on the thread that processes packets.
class_name NeonHost
extends NeonLifecycle

const _Proto = preload("res://addons/qti_neon/_protocol.gd")
const _Socket = preload("res://addons/qti_neon/_socket.gd")
const _Ack = preload("res://addons/qti_neon/_ack.gd")

var _session_id: int
var _relay_address: String
var _relay: Dictionary = {}
var _config: NeonConfig
var _init_error: String = ""
var _socket: _Socket
var _config_acks: _Ack
var _reliable: _Ack
var _duplicates := _Ack.DuplicateFilter.new()
var _sequence: int = 0
var _seq_mutex := Mutex.new()
var _last_ping_ms: int = 0

var _clients_mutex := Mutex.new()
var _connected: Dictionary = {}
var _reserved: Dictionary = {}

var _client_connect_callback := Callable()
var _client_deny_callback := Callable()
var _client_disconnect_callback := Callable()
var _ping_received_callback := Callable()
var _unhandled_packet_callback := Callable()
var _delivery_failed_callback := Callable()
var _registry: GamePacketRegistry = null


## Creates a host for [param session_id] (which must be positive) that registers with
## [param relay_address] ([code]"host:port"[/code]). A [code]null[/code] config uses the
## defaults. An invalid argument or config makes [method start] fail.
func _init(session_id: int, relay_address: String, config: NeonConfig = null) -> void:
	_session_id = session_id
	_relay_address = relay_address
	_config = config if config != null else NeonConfig.new()
	if session_id <= 0 or session_id > 0x7FFFFFFF:
		_init_error = "session_id must be 1-2147483647, got %d" % session_id
	elif not _config.validate().is_empty():
		_init_error = "invalid config: " + _config.validate()
	elif _Socket.split_address(relay_address).is_empty():
		_init_error = "invalid relay address '%s'" % relay_address
	if not _init_error.is_empty():
		push_error("NeonHost: " + _init_error)
	_socket = _Socket.new(_config)
	_config_acks = _Ack.new(_config.host_ack_timeout_ms, _config.host_max_ack_retries)
	_reliable = _Ack.new(_config.reliable_packet_timeout_ms, _config.reliable_packet_max_retries)


func _component_name() -> String:
	return "NeonHost"


## Sets the callback fired with [code](client_id: int, name: String, session_id: int)[/code]
## when a client joins or rejoins.
func set_client_connect_callback(cb: Callable) -> void:
	_client_connect_callback = cb


## Sets the callback fired with [code](name: String, reason: String)[/code] when the host
## denies a connection or reconnection by a known name.
func set_client_deny_callback(cb: Callable) -> void:
	_client_deny_callback = cb


## Sets the callback fired with [code](client_id: int)[/code] when a client disconnects or the
## relay evicts it.
func set_client_disconnect_callback(cb: Callable) -> void:
	_client_disconnect_callback = cb


## Sets the callback fired with [code](client_id: int)[/code] for every PING from a client.
func set_ping_received_callback(cb: Callable) -> void:
	_ping_received_callback = cb


## Sets the callback fired with [code](type: int, sender: int, payload: PackedByteArray, sequence: int)[/code]
## for every game packet (type 0x10 and above). Pass [param sequence] to [method acknowledge_packet]
## when the sender used [code]send_reliable_packet[/code].
func set_unhandled_packet_callback(cb: Callable) -> void:
	_unhandled_packet_callback = cb


## Sets the callback fired with [code](sequence: int)[/code] when a reliable packet is never acknowledged.
func set_delivery_failed_callback(cb: Callable) -> void:
	_delivery_failed_callback = cb


## Sets the game packet types advertised to clients. Without one, an empty registry is sent.
func set_game_packet_registry(registry: GamePacketRegistry) -> void:
	_registry = registry


func _do_start() -> String:
	if not _init_error.is_empty():
		return _init_error
	_relay = _Socket.parse_address(_relay_address)
	if _relay.is_empty():
		return "cannot resolve relay address '%s'" % _relay_address
	var error := _socket.open(_relay, _config.client_connection_timeout_ms)
	if not error.is_empty():
		return error
	_send(_Proto.PT_HOST_REGISTER, _next_seq(), 0,
		{"session_id": _session_id, "host_token": _random_token()})
	var deadline := Time.get_ticks_msec() + _config.client_connection_timeout_ms
	while true:
		var remaining := deadline - Time.get_ticks_msec()
		if remaining <= 0:
			_socket.close()
			return "relay registration timed out"
		var packet := _socket.receive_packet_timeout(remaining)
		if packet.is_empty():
			continue
		var p: Dictionary = packet["payload"]
		if packet["type"] == _Proto.PT_CONNECT_ACCEPT and p["client_id"] == 1 and p["session_id"] == _session_id:
			_last_ping_ms = Time.get_ticks_msec()
			print_verbose("NeonHost: registered session %d" % _session_id)
			return ""
		if packet["type"] == _Proto.PT_CONNECT_DENY:
			_socket.close()
			return "registration denied: " + str(p["reason"])
	return ""


func _do_stop() -> String:
	var deadline := Time.get_ticks_msec() + _config.host_graceful_shutdown_timeout_ms
	while _config_acks.has_pending() and Time.get_ticks_msec() < deadline:
		_process_incoming()
		_retransmit(Time.get_ticks_msec())
		OS.delay_msec(10)
	_send(_Proto.PT_DISCONNECT_NOTICE, _next_seq(), 0, {})
	_socket.close()
	return ""


## Stops the host if it is running, otherwise just closes its socket.
func close() -> void:
	if is_running():
		stop()
	else:
		_socket.close()


## Registers with the relay and runs the host loop until [method stop] is called.
## Run it on a dedicated thread.
func start_and_run() -> void:
	if not start():
		return
	while is_running():
		process_packets()
		OS.delay_msec(_config.host_processing_loop_sleep_ms)


## Handles every waiting packet, then resends unacknowledged packets, expires reconnect
## reservations and sends the relay keepalive. Called by [method start_and_run].
func process_packets() -> void:
	if not is_running():
		return
	_process_incoming()
	var now := Time.get_ticks_msec()
	_retransmit(now)
	_expire_reservations(now)
	if now - _last_ping_ms >= _config.host_ping_interval_ms:
		_last_ping_ms = now
		_send(_Proto.PT_PING, _next_seq(), 0, {"timestamp": _Proto.now_unix_ms()})


## Returns the session this host serves.
func get_session_id() -> int:
	return _session_id


## Returns the local UDP port of the host's socket.
func get_local_port() -> int:
	return _socket.local_port()


## Returns the connected clients as an ordered [Dictionary] of client ID to name.
func connected_clients() -> Dictionary:
	_clients_mutex.lock()
	var ids := _connected.keys()
	ids.sort()
	var out := {}
	for id in ids:
		out[id] = _connected[id]["name"]
	_clients_mutex.unlock()
	return out


func _process_incoming() -> void:
	while true:
		var packet := _socket.receive_packet()
		if packet.is_empty():
			return
		_handle_packet(packet)


func _handle_packet(packet: Dictionary) -> void:
	var p: Dictionary = packet["payload"]
	var sender: int = packet["client_id"]
	match int(packet["type"]):
		_Proto.PT_CONNECT_REQUEST:
			_handle_connect_request(p)
		_Proto.PT_RECONNECT_REQUEST:
			_handle_reconnect_request(p)
		_Proto.PT_PING:
			if sender != 0:
				_send(_Proto.PT_PONG, _next_seq(), sender, {"original_timestamp": p["timestamp"]})
				if _ping_received_callback.is_valid():
					_ping_received_callback.call(sender)
		_Proto.PT_ACK:
			for seq in p["sequences"]:
				_config_acks.acknowledge(seq)
				_reliable.acknowledge(seq)
		_Proto.PT_DISCONNECT_NOTICE:
			_handle_disconnect(sender)
		var t when _Proto.is_game_packet(t):
			if _unhandled_packet_callback.is_valid():
				_unhandled_packet_callback.call(t, sender, p["payload"], packet["sequence"])


func _handle_connect_request(req: Dictionary) -> void:
	var name: String = req["name"]
	var reason := ""
	var id := 0
	_clients_mutex.lock()
	if not _Proto.is_valid_name(name):
		reason = "Invalid name"
	elif _connected.size() >= _config.max_clients_per_session:
		reason = "Session full"
	elif _name_in_use(name):
		reason = "Name taken"
	else:
		id = _lowest_free_id()
		if id == 0:
			reason = "Session full"
	if not reason.is_empty():
		_clients_mutex.unlock()
		_deny(name, reason, 0)
		return
	var token := _random_token()
	_connected[id] = {"name": name, "token": token}
	_clients_mutex.unlock()
	_duplicates.forget(id)
	_admit(id, name, token)
	print_verbose("NeonHost: client %d (%s) connected" % [id, name])


func _handle_reconnect_request(req: Dictionary) -> void:
	var id: int = req["previous_client_id"]
	_clients_mutex.lock()
	var known: Variant = _connected.get(id, _reserved.get(id))
	var known_name: String = known["name"] if known != null else ""
	if req["session_id"] != _session_id or known == null or known["token"] != req["token"]:
		_clients_mutex.unlock()
		_deny(known_name, "Reconnect denied", id)
		return
	if not _connected.has(id) and \
			Time.get_ticks_msec() - int(known["disconnected_at"]) > _config.host_session_token_timeout_ms:
		_reserved.erase(id)
		_clients_mutex.unlock()
		_deny(known_name, "Token expired", id)
		return
	var token := _random_token()
	_reserved.erase(id)
	_connected[id] = {"name": known_name, "token": token}
	_clients_mutex.unlock()
	_config_acks.forget_destination(id)
	_admit(id, known_name, token)
	print_verbose("NeonHost: client %d (%s) reconnected" % [id, known_name])


func _admit(id: int, name: String, token: int) -> void:
	_send(_Proto.PT_CONNECT_ACCEPT, _next_seq(), 0, {"client_id": id, "session_id": _session_id, "token": token})
	var seq := _next_seq()
	var config_packet := _Proto.encode_packet(_Proto.PT_SESSION_CONFIG, seq, 1, id, {
		"version": _Proto.PROTO_VERSION,
		"tick_rate": _config.host_session_tick_rate,
		"max_packet_size": _config.host_session_max_packet_size,
	})
	_socket.send(config_packet)
	_config_acks.track(seq, id, config_packet, Time.get_ticks_msec())
	var entries: Array = _registry.descriptors() if _registry != null else []
	_send(_Proto.PT_PACKET_TYPE_REGISTRY, _next_seq(), id, {"entries": entries})
	if _client_connect_callback.is_valid():
		_client_connect_callback.call(id, name, _session_id)


func _handle_disconnect(id: int) -> void:
	_clients_mutex.lock()
	if not _connected.has(id):
		_clients_mutex.unlock()
		return
	var client: Dictionary = _connected[id]
	_connected.erase(id)
	_reserved[id] = {"name": client["name"], "token": client["token"], "disconnected_at": Time.get_ticks_msec()}
	_clients_mutex.unlock()
	_config_acks.forget_destination(id)
	_reliable.forget_destination(id)
	if _client_disconnect_callback.is_valid():
		_client_disconnect_callback.call(id)
	print_verbose("NeonHost: client %d disconnected" % id)


func _retransmit(now: int) -> void:
	var result := _config_acks.process(now)
	for data in result["resend"]:
		_socket.send(data)
	for seq in result["failed"]:
		push_warning("NeonHost: SESSION_CONFIG %d was never acknowledged" % seq)
	result = _reliable.process(now)
	for data in result["resend"]:
		_socket.send(data)
	for seq in result["failed"]:
		if _delivery_failed_callback.is_valid():
			_delivery_failed_callback.call(seq)


func _expire_reservations(now: int) -> void:
	_clients_mutex.lock()
	for id in _reserved.keys():
		if now - int(_reserved[id]["disconnected_at"]) > _config.host_session_token_timeout_ms:
			_reserved.erase(id)
	_clients_mutex.unlock()


func _name_in_use(name: String) -> bool:
	for c in _connected.values():
		if c["name"] == name:
			return true
	for r in _reserved.values():
		if r["name"] == name:
			return true
	return false


func _lowest_free_id() -> int:
	for id in range(2, 255):
		if not _connected.has(id) and not _reserved.has(id):
			return id
	return 0


func _deny(name: String, reason: String, dest: int) -> void:
	_send(_Proto.PT_CONNECT_DENY, _next_seq(), dest, {"reason": reason})
	if not name.is_empty() and _client_deny_callback.is_valid():
		_client_deny_callback.call(name, reason)


## Sends a game packet of [param type_byte] (0x10-0xFF) to [param dest] (a client ID, or 0 to
## broadcast to every client). [param data] must be at most
## [member NeonConfig.host_session_max_packet_size] bytes. Returns the packet's sequence
## number, or -1 if it was refused.
func send_packet(data: PackedByteArray, type_byte: int, dest: int) -> int:
	var built := _build_game_packet(data, type_byte, dest)
	if built.is_empty():
		return -1
	_socket.send(built["bytes"])
	return built["sequence"]


## Sends a game packet to one client (2-254) and resends it until that client acknowledges it
## with [code]acknowledge_packet[/code]. If it is never acknowledged, the delivery failed
## callback fires. Returns the packet's sequence number, or -1 if it was refused.
func send_reliable_packet(data: PackedByteArray, type_byte: int, dest: int) -> int:
	if dest < 2 or dest > 254:
		push_error("NeonHost: reliable packets need a single client destination (2-254), got %d" % dest)
		return -1
	var built := _build_game_packet(data, type_byte, dest)
	if built.is_empty():
		return -1
	_socket.send(built["bytes"])
	_reliable.track(built["sequence"], dest, built["bytes"], Time.get_ticks_msec())
	return built["sequence"]


## Acknowledges a packet received from [param sender], so a sender using
## [code]send_reliable_packet[/code] stops resending it. Returns [code]true[/code] the first
## time this packet is acknowledged and [code]false[/code] for a duplicate.
func acknowledge_packet(sender: int, sequence: int) -> bool:
	_send(_Proto.PT_ACK, _next_seq(), sender, {"sequences": [sequence & 0xFFFF]})
	return _duplicates.first_time(sender, sequence & 0xFFFF)


func _build_game_packet(data: PackedByteArray, type_byte: int, dest: int) -> Dictionary:
	if not _Proto.is_game_packet(type_byte):
		push_error("NeonHost: game packet types must be 0x10-0xFF, got 0x%02x" % type_byte)
		return {}
	if dest < 0 or dest == 1 or dest > 254:
		push_error("NeonHost: invalid destination %d" % dest)
		return {}
	if data.size() > _config.host_session_max_packet_size:
		push_error("NeonHost: payload of %d bytes exceeds max_packet_size %d" % [data.size(), _config.host_session_max_packet_size])
		return {}
	var seq := _next_seq()
	return {"sequence": seq, "bytes": _Proto.encode_packet(type_byte, seq, 1, dest, {"payload": data})}


func _send(type_byte: int, seq: int, dest: int, payload: Dictionary) -> void:
	var data := _Proto.encode_packet(type_byte, seq, 1, dest, payload)
	if data.is_empty():
		push_error("NeonHost: could not encode packet type 0x%02x" % type_byte)
		return
	_socket.send(data)


func _next_seq() -> int:
	_seq_mutex.lock()
	var s := _sequence
	_sequence = (_sequence + 1) & 0xFFFF
	_seq_mutex.unlock()
	return s


static func _random_token() -> int:
	var crypto := Crypto.new()
	while true:
		var token := crypto.generate_random_bytes(8).decode_u64(0)
		if token != 0:
			return token
	return 0
