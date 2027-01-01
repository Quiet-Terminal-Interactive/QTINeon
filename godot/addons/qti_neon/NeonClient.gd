## Client: joins a session through a [NeonRelay].
##
## Call [method join] to join a session, then drive the client with [method run] on a
## dedicated thread, or call [method process_packets] from your own loop. The client pings the
## host periodically, acknowledges [code]SESSION_CONFIG[/code], and can rejoin with
## [method reconnect] using the token it was issued. Its behaviour is the same in every QTI
## Neon implementation; see ARCHITECTURE.md.
## [codeblock]
## var client := NeonClient.new("player1")
## client.set_unhandled_packet_callback(func(type: int, from: int, payload: PackedByteArray, seq: int) -> void: pass)
## if client.join(42, "relay.example.com:7777"):
##     var thread := Thread.new()
##     thread.start(client.run)
## [/codeblock]
## [method join] is this implementation's name for [code]connect[/code], which [Object] already uses.
## Callbacks run on the thread that processes packets.
class_name NeonClient
extends NeonLifecycle

const _Proto = preload("res://addons/qti_neon/_protocol.gd")
const _Socket = preload("res://addons/qti_neon/_socket.gd")
const _Ack = preload("res://addons/qti_neon/_ack.gd")

var _name: String
var _config: NeonConfig
var _config_error: String
var _socket: _Socket
var _relay: Dictionary = {}
var _session_id: int = 0
var _client_id: int = -1
var _token: int = 0
var _session_config: Dictionary = {}
var _sequence: int = 0
var _seq_mutex := Mutex.new()
var _last_ping_ms: int = 0
var _reconnecting: bool = false
var _reliable: _Ack
var _duplicates := _Ack.DuplicateFilter.new()

var _pong_callback := Callable()
var _session_config_callback := Callable()
var _packet_type_registry_callback := Callable()
var _unhandled_packet_callback := Callable()
var _disconnect_callback := Callable()
var _delivery_failed_callback := Callable()


## Creates a client. [param player_name] must be 1-64 UTF-8 bytes with no control characters
## and no leading or trailing space. A [code]null[/code] config uses the defaults. An invalid
## config makes [method join] fail.
func _init(player_name: String, config: NeonConfig = null) -> void:
	_name = player_name
	_config = config if config != null else NeonConfig.new()
	_config_error = _config.validate()
	if not _config_error.is_empty():
		push_error("NeonClient: invalid config: " + _config_error)
	_socket = _Socket.new(_config)
	_reliable = _Ack.new(_config.reliable_packet_timeout_ms, _config.reliable_packet_max_retries)


func _component_name() -> String:
	return "NeonClient"


## Sets the callback fired with each PONG payload ([code]{"original_timestamp": int}[/code]).
func set_pong_callback(cb: Callable) -> void:
	_pong_callback = cb


## Sets the callback fired with the session parameters ([code]{"version", "tick_rate", "max_packet_size"}[/code])
## when the host sends [code]SESSION_CONFIG[/code], after it is acknowledged.
func set_session_config_callback(cb: Callable) -> void:
	_session_config_callback = cb


## Sets the callback fired with the host's registry ([code]{"entries": Array}[/code], each entry
## [code]{packet_id, name, description}[/code]).
func set_packet_type_registry_callback(cb: Callable) -> void:
	_packet_type_registry_callback = cb


## Sets the callback fired with [code](type: int, sender: int, payload: PackedByteArray, sequence: int)[/code]
## for every game packet addressed to this client.
func set_unhandled_packet_callback(cb: Callable) -> void:
	_unhandled_packet_callback = cb


## Sets the callback fired with [code](client_id: int)[/code] of a peer that disconnected;
## 1 means the host left and the session ended.
func set_disconnect_callback(cb: Callable) -> void:
	_disconnect_callback = cb


## Sets the callback fired with [code](sequence: int)[/code] when a reliable packet is never acknowledged.
func set_delivery_failed_callback(cb: Callable) -> void:
	_delivery_failed_callback = cb


## Joins [param session_id] through [param relay_address] ([code]"host:port"[/code]). Blocks
## until the host accepts or denies the request, or [member NeonConfig.client_connection_timeout_ms]
## passes. Returns [code]true[/code] if the client joined.
func join(session_id: int, relay_address: String) -> bool:
	if session_id < -0x80000000 or session_id > 0x7FFFFFFF:
		push_error("NeonClient: session_id must be a 32-bit integer")
		return false
	_relay = _Socket.parse_address(relay_address)
	if _relay.is_empty():
		push_error("NeonClient: invalid or unresolvable relay address '%s'" % relay_address)
		return false
	_session_id = session_id
	return start()


func _do_start() -> String:
	if not _config_error.is_empty():
		return "invalid config: " + _config_error
	if not _Proto.is_valid_name(_name):
		return "invalid player name"
	var error := _socket.open(_relay, _config.client_connection_timeout_ms)
	if not error.is_empty():
		return error
	_send(_Proto.PT_CONNECT_REQUEST, 1, {
		"client_version": _Proto.PROTO_VERSION, "name": _name, "session_id": _session_id, "game_id": 0,
	}, 0)
	var accept := _await_accept(0)
	if accept.has("error"):
		_socket.close()
		return accept["error"]
	_client_id = accept["client_id"]
	_token = accept["token"]
	_last_ping_ms = Time.get_ticks_msec()
	print_verbose("NeonClient: joined session %d as client %d" % [_session_id, _client_id])
	return ""


## Waits for the CONNECT_ACCEPT (or CONNECT_DENY) answering a connect or reconnect request.
## Returns the accept payload, or [code]{"error": String, "denied": bool}[/code].
func _await_accept(expected_id: int) -> Dictionary:
	var deadline := Time.get_ticks_msec() + _config.client_connection_timeout_ms
	while true:
		var remaining := deadline - Time.get_ticks_msec()
		if remaining <= 0:
			return {"error": "connection timed out", "denied": false}
		var packet := _socket.receive_packet_timeout(remaining)
		if packet.is_empty():
			continue
		var p: Dictionary = packet["payload"]
		if packet["type"] == _Proto.PT_CONNECT_ACCEPT:
			var cid: int = p["client_id"]
			var id_ok := (cid >= 2 and cid <= 254) if expected_id == 0 else cid == expected_id
			if p["session_id"] == _session_id and id_ok:
				return p
		elif packet["type"] == _Proto.PT_CONNECT_DENY:
			return {"error": "connection denied: " + str(p["reason"]), "denied": true}
	return {}


func _do_stop() -> String:
	_send(_Proto.PT_DISCONNECT_NOTICE, 0, {}, _my_id())
	_socket.close()
	return ""


## Stops the client if it is running, otherwise just closes its socket.
func close() -> void:
	if is_running():
		stop()
	else:
		_socket.close()


## Runs the client loop until the client stops. Run it on a dedicated thread.
func run() -> void:
	while is_running():
		process_packets()
		OS.delay_msec(_config.client_processing_loop_sleep_ms)


## Handles every waiting packet, then sends the periodic ping and any due reliable resends.
## Called by [method run]; call it from your own loop instead if you prefer.
func process_packets() -> void:
	if _reconnecting:
		return
	while is_running():
		var packet := _socket.receive_packet()
		if packet.is_empty():
			break
		_handle_packet(packet)
	if not is_running():
		return
	var now := Time.get_ticks_msec()
	if now - _last_ping_ms >= _config.client_ping_interval_ms:
		_last_ping_ms = now
		_send(_Proto.PT_PING, 1, {"timestamp": _Proto.now_unix_ms()}, _my_id())
	var result := _reliable.process(now)
	for data in result["resend"]:
		_socket.send(data)
	for seq in result["failed"]:
		if _delivery_failed_callback.is_valid():
			_delivery_failed_callback.call(seq)


func _handle_packet(packet: Dictionary) -> void:
	var dest: int = packet["destination"]
	if dest != 0 and dest != _my_id():
		return
	var sender: int = packet["client_id"]
	var p: Dictionary = packet["payload"]
	match int(packet["type"]):
		_Proto.PT_PONG:
			if _pong_callback.is_valid():
				_pong_callback.call(p)
		_Proto.PT_SESSION_CONFIG:
			if sender != 1:
				return
			_session_config = p
			_send(_Proto.PT_ACK, 1, {"sequences": [packet["sequence"]]}, _my_id())
			if _session_config_callback.is_valid():
				_session_config_callback.call(p)
		_Proto.PT_PACKET_TYPE_REGISTRY:
			if sender == 1 and _packet_type_registry_callback.is_valid():
				_packet_type_registry_callback.call(p)
		_Proto.PT_PING:
			if sender != 0:
				_send(_Proto.PT_PONG, sender, {"original_timestamp": p["timestamp"]}, _my_id())
		_Proto.PT_ACK:
			for seq in p["sequences"]:
				_reliable.acknowledge(seq)
		_Proto.PT_DISCONNECT_NOTICE:
			if _disconnect_callback.is_valid():
				_disconnect_callback.call(sender)
		var t when _Proto.is_game_packet(t):
			if _unhandled_packet_callback.is_valid():
				_unhandled_packet_callback.call(t, sender, p["payload"], packet["sequence"])


## Rejoins the session using the stored token, for example after a network change or after
## [method stop]. Attempts are spaced by an exponential backoff starting at
## [member NeonConfig.client_initial_reconnect_delay_ms]; [param max_attempts] of 0 or less uses
## [member NeonConfig.client_max_reconnect_attempts]. A denial ends the attempts immediately.
## On success the client is running again; call [method run] again if its loop had exited.
## Returns [code]true[/code] if the client rejoined.
func reconnect(max_attempts: int = 0) -> bool:
	if _client_id < 0 or _relay.is_empty():
		push_warning("NeonClient: cannot reconnect: never connected")
		return false
	var state := get_state()
	if state == State.STARTING or state == State.STOPPING:
		return false
	var attempts := max_attempts if max_attempts > 0 else _config.client_max_reconnect_attempts
	_reconnecting = true
	var delay := _config.client_initial_reconnect_delay_ms
	var ok := false
	for attempt in attempts:
		if attempt > 0:
			OS.delay_msec(delay)
			delay = mini(delay * 2, _config.client_max_reconnect_delay_ms)
		var result := _attempt_reconnect()
		if result.is_empty():
			ok = true
			break
		if result["denied"]:
			push_warning("NeonClient: reconnect failed: " + result["error"])
			break
	_reconnecting = false
	return ok


func _attempt_reconnect() -> Dictionary:
	if _config.is_dtls_enabled() and not _socket.is_closed():
		_socket.close()
	if _socket.is_closed():
		var error := _socket.open(_relay, _config.client_connection_timeout_ms)
		if not error.is_empty():
			return {"error": error, "denied": false}
	_send(_Proto.PT_RECONNECT_REQUEST, 1, {
		"token": _token, "session_id": _session_id, "previous_client_id": _client_id,
	}, _client_id)
	var accept := _await_accept(_client_id)
	if accept.has("error"):
		return accept
	_token = accept["token"]
	_last_ping_ms = Time.get_ticks_msec()
	_set_state(State.RUNNING)
	print_verbose("NeonClient: reconnected as client %d" % _client_id)
	return {}


## Sends a game packet of [param type_byte] (0x10-0xFF) to [param dest]: 0 broadcasts to the
## whole session, 1 is the host, 2-254 a client. Once [code]SESSION_CONFIG[/code] has arrived,
## [param data] must be at most its [code]max_packet_size[/code]. Returns the packet's sequence
## number, or -1 if it was refused.
func send_packet(data: PackedByteArray, type_byte: int, dest: int) -> int:
	var built := _build_game_packet(data, type_byte, dest)
	if built.is_empty():
		return -1
	_socket.send(built["bytes"])
	return built["sequence"]


## Sends a game packet to one peer (1 is the host, 2-254 a client) and resends it until that
## peer acknowledges it with [code]acknowledge_packet[/code]. If it is never acknowledged, the
## delivery failed callback fires. Returns the packet's sequence number, or -1 if it was refused.
func send_reliable_packet(data: PackedByteArray, type_byte: int, dest: int) -> int:
	if dest == 0:
		push_error("NeonClient: reliable packets need a single destination (1-254)")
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
	if _client_id < 0:
		push_error("NeonClient: not connected")
		return false
	_send(_Proto.PT_ACK, sender, {"sequences": [sequence & 0xFFFF]}, _my_id())
	return _duplicates.first_time(sender, sequence & 0xFFFF)


func _build_game_packet(data: PackedByteArray, type_byte: int, dest: int) -> Dictionary:
	if _client_id < 0:
		push_error("NeonClient: not connected")
		return {}
	if not _Proto.is_game_packet(type_byte):
		push_error("NeonClient: game packet types must be 0x10-0xFF, got 0x%02x" % type_byte)
		return {}
	if dest < 0 or dest > 254:
		push_error("NeonClient: invalid destination %d" % dest)
		return {}
	if not _session_config.is_empty() and data.size() > int(_session_config["max_packet_size"]):
		push_error("NeonClient: payload of %d bytes exceeds max_packet_size %d" % [data.size(), _session_config["max_packet_size"]])
		return {}
	var seq := _next_seq()
	return {"sequence": seq, "bytes": _Proto.encode_packet(type_byte, seq, _my_id(), dest, {"payload": data})}


## Returns the client ID assigned by the host, or -1 before the first successful join.
func get_client_id() -> int:
	return _client_id


## Returns the session ID passed to [method join].
func get_session_id() -> int:
	return _session_id


## Returns the last [code]SESSION_CONFIG[/code] received, or an empty [Dictionary] if none has arrived.
func get_session_config() -> Dictionary:
	return _session_config


## Returns the local UDP port of the client's socket, or 0 if it is closed.
func get_local_port() -> int:
	return _socket.local_port()


func _send(type_byte: int, dest: int, payload: Dictionary, sender: int) -> void:
	var data := _Proto.encode_packet(type_byte, _next_seq(), sender, dest, payload)
	if data.is_empty():
		push_error("NeonClient: could not encode packet type 0x%02x" % type_byte)
		return
	_socket.send(data)


func _my_id() -> int:
	return maxi(_client_id, 0)


func _next_seq() -> int:
	_seq_mutex.lock()
	var s := _sequence
	_sequence = (_sequence + 1) & 0xFFFF
	_seq_mutex.unlock()
	return s
