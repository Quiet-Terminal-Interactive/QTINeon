## Relay server: routes packets between session hosts and clients.
##
## A relay manages session membership, enforces per-source rate limits, mediates the connect
## and reconnect handshakes and evicts silent peers. It never interprets game packets. Its
## behaviour is the same in every QTI Neon implementation; see ARCHITECTURE.md.
## [codeblock]
## var relay := NeonRelay.new("0.0.0.0", NeonConfig.new())
## var thread := Thread.new()
## thread.start(relay.start_and_run)
## # ... later ...
## relay.stop()
## thread.wait_to_finish()
## [/codeblock]
## Instead of [method start_and_run] you can call [method start] and then
## [method process_packets] from your own loop. Extend this class and override
## [method _on_packet] to intercept packets, replying with [method send].
class_name NeonRelay
extends NeonLifecycle

const _Proto = preload("res://addons/qti_neon/_protocol.gd")
const _RelaySocket = preload("res://addons/qti_neon/_relay_socket.gd")
const _Sessions = preload("res://addons/qti_neon/_session.gd")
const _RateLimiter = preload("res://addons/qti_neon/_rate_limiter.gd")

var _bind_address: String
var _config: NeonConfig
var _config_error: String
var _socket: _RelaySocket
var _sessions := _Sessions.new()
var _rate_limiters: Dictionary = {}
var _pending_connections: Dictionary = {}
var _pending_by_session: Dictionary = {}
var _pending_reconnects: Dictionary = {}
var _last_cleanup_ms: int = 0
var _loop_mutex := Mutex.new()


## Creates a relay that binds [param bind_address] on [member NeonConfig.relay_port].
## A [code]null[/code] config uses the defaults. An invalid config makes [method start] fail.
func _init(bind_address: String = "0.0.0.0", config: NeonConfig = null) -> void:
	_bind_address = bind_address
	_config = config if config != null else NeonConfig.new()
	_config_error = _config.validate()
	if not _config_error.is_empty():
		push_error("NeonRelay: invalid config: " + _config_error)
	_socket = _RelaySocket.new(_config)


func _component_name() -> String:
	return "NeonRelay"


func _do_start() -> String:
	if not _config_error.is_empty():
		return "invalid config: " + _config_error
	var error := _socket.bind(_bind_address)
	if not error.is_empty():
		return error
	_last_cleanup_ms = Time.get_ticks_msec()
	print_verbose("NeonRelay started on port %d" % _socket.local_port())
	return ""


func _do_stop() -> String:
	_loop_mutex.lock()
	_socket.close()
	_loop_mutex.unlock()
	return ""


## Starts the relay and runs its loop until [method stop] is called. Run it on a dedicated thread.
func start_and_run() -> void:
	if not start():
		return
	while is_running():
		process_packets()
		OS.delay_msec(_config.relay_main_loop_sleep_ms)


## Handles every waiting packet and runs the periodic cleanup. Called by [method start_and_run].
func process_packets() -> void:
	_loop_mutex.lock()
	if is_running():
		_process_locked()
	_loop_mutex.unlock()


func _process_locked() -> void:
	while true:
		var received := _socket.receive_packet()
		if received.is_empty():
			break
		var source: String = received["source"]
		var now := Time.get_ticks_msec()
		var limiter: Variant = _rate_limiters.get(source)
		if limiter == null:
			if _rate_limiters.size() >= _config.max_rate_limiters:
				continue
			limiter = _RateLimiter.new(_config.max_packets_per_second, now)
			_rate_limiters[source] = limiter
		if not limiter.allow_packet(now):
			continue
		_sessions.touch(source, now)
		_handle_packet(received["packet"], source, now)
	_perform_cleanup(Time.get_ticks_msec())


## Returns the local UDP port the relay is bound to.
func local_port() -> int:
	return _socket.local_port()


## Virtual. Called for every packet that passes rate limiting, before default handling.
## [param packet] is a decoded packet (see [code]_protocol.gd[/code]); [param source] is
## [code]"ip:port"[/code]. Return [code]true[/code] to consume it.
func _on_packet(_packet: Dictionary, _source: String) -> bool:
	return false


## Sends encoded packet bytes to [param address] ([code]"ip:port"[/code]). Returns a Godot [Error] code.
func send(data: PackedByteArray, address: String) -> Error:
	return _socket.send(data, address)


func _handle_packet(packet: Dictionary, source: String, now: int) -> void:
	if _on_packet(packet, source):
		return
	var p: Dictionary = packet["payload"]
	match int(packet["type"]):
		_Proto.PT_HOST_REGISTER:
			_handle_host_register(p, source, now)
		_Proto.PT_CONNECT_REQUEST:
			_handle_connect_request(p, packet, source, now)
		_Proto.PT_CONNECT_ACCEPT:
			_handle_connect_accept(p, packet, source, now)
		_Proto.PT_CONNECT_DENY:
			_handle_connect_deny(p, packet, source)
		_Proto.PT_RECONNECT_REQUEST:
			_handle_reconnect_request(p, packet, source, now)
		_Proto.PT_DISCONNECT_NOTICE:
			_handle_disconnect_notice(packet, source)
		_:
			_route_packet(packet, source)


func _handle_host_register(req: Dictionary, source: String, now: int) -> void:
	var sid: int = req["session_id"]
	if sid <= 0:
		push_warning("NeonRelay: rejected HOST_REGISTER with invalid session_id %d" % sid)
		return
	var existing: Variant = _sessions.host(sid)
	if existing != null and existing["address"] != source:
		_send_deny(source, "Session already exists")
		return
	if existing == null:
		var other: Variant = _sessions.peer_at(source)
		if other != null:
			_remove_member(other, 0)
		_sessions.register_host(sid, source, now)
		print_verbose("NeonRelay: host registered for session %d from %s" % [sid, source])
	_socket.send_packet(_Proto.PT_CONNECT_ACCEPT, 0, 0, 1,
		{"client_id": 1, "session_id": sid, "token": req["host_token"]}, source)


func _handle_connect_request(req: Dictionary, packet: Dictionary, source: String, now: int) -> void:
	if _is_host_address(source):
		return
	var sid: int = req["session_id"]
	var host: Variant = _sessions.host(sid)
	if host == null:
		_send_deny(source, "Session not found")
		return
	if _pending_connections.has(source):
		return
	if _sessions.total_clients() >= _config.max_total_connections:
		_send_deny(source, "Relay full")
		return
	if _sessions.client_count(sid) >= _config.max_clients_per_session:
		_send_deny(source, "Session full")
		return
	if _pending_connections.size() >= _config.max_pending_connections:
		_send_deny(source, "Relay busy")
		return
	_pending_connections[source] = {"session_id": sid, "requested_at": now}
	if not _pending_by_session.has(sid):
		_pending_by_session[sid] = []
	_pending_by_session[sid].append(source)
	_socket.send_packet(_Proto.PT_CONNECT_REQUEST, packet["sequence"], 0, 1, req, host["address"])


func _handle_connect_accept(accept: Dictionary, packet: Dictionary, source: String, now: int) -> void:
	var sid: int = accept["session_id"]
	var cid: int = accept["client_id"]
	var host: Variant = _sessions.host(sid)
	if host == null or host["address"] != source:
		return
	if cid < 2 or cid > 254:
		return
	var key := _reconnect_key(sid, cid)
	if _pending_reconnects.has(key):
		var reconnect: Dictionary = _pending_reconnects[key]
		_pending_reconnects.erase(key)
		_sessions.bind(sid, cid, reconnect["address"], now)
		_socket.send_packet(_Proto.PT_CONNECT_ACCEPT, packet["sequence"], 1, cid, accept, reconnect["address"])
		print_verbose("NeonRelay: reconnect confirmed for client %d in session %d" % [cid, sid])
		return
	var client_addr := _pop_pending(sid)
	if client_addr.is_empty():
		push_warning("NeonRelay: CONNECT_ACCEPT for session %d but no pending clients" % sid)
		return
	_sessions.bind(sid, cid, client_addr, now)
	_socket.send_packet(_Proto.PT_CONNECT_ACCEPT, packet["sequence"], 1, cid, accept, client_addr)
	print_verbose("NeonRelay: client %d joined session %d" % [cid, sid])


func _handle_connect_deny(deny: Dictionary, packet: Dictionary, source: String) -> void:
	var sender: Variant = _sessions.peer_at(source)
	if sender == null or sender["client_id"] != 1:
		return
	var sid: int = sender["session_id"]
	var dest: int = packet["destination"]
	if dest >= 2 and dest <= 254:
		var key := _reconnect_key(sid, dest)
		if _pending_reconnects.has(key):
			var reconnect: Dictionary = _pending_reconnects[key]
			_pending_reconnects.erase(key)
			_socket.send_packet(_Proto.PT_CONNECT_DENY, packet["sequence"], 1, dest, deny, reconnect["address"])
			return
	var client_addr := _pop_pending(sid)
	if not client_addr.is_empty():
		_socket.send_packet(_Proto.PT_CONNECT_DENY, packet["sequence"], 1, 0, deny, client_addr)


func _handle_reconnect_request(req: Dictionary, packet: Dictionary, source: String, now: int) -> void:
	if _is_host_address(source):
		return
	var sid: int = req["session_id"]
	var host: Variant = _sessions.host(sid)
	if host == null:
		_send_deny(source, "Session not found")
		return
	var prev_id: int = req["previous_client_id"]
	var key := _reconnect_key(sid, prev_id)
	var is_new := not _pending_reconnects.has(key)
	if is_new and _pending_reconnects.size() >= _config.max_pending_connections:
		_send_deny(source, "Relay busy")
		return
	_pending_reconnects[key] = {"session_id": sid, "client_id": prev_id, "address": source, "requested_at": now}
	if is_new:
		_socket.send_packet(_Proto.PT_RECONNECT_REQUEST, packet["sequence"], prev_id, 1, req, host["address"])


func _handle_disconnect_notice(packet: Dictionary, source: String) -> void:
	var peer: Variant = _sessions.peer_at(source)
	if peer != null:
		_remove_member(peer, packet["sequence"])
	if _pending_connections.has(source):
		var pending: Dictionary = _pending_connections[source]
		_pending_connections.erase(source)
		_discard_pending(pending["session_id"], source)
	for key in _pending_reconnects.keys():
		if _pending_reconnects[key]["address"] == source:
			_pending_reconnects.erase(key)
	_rate_limiters.erase(source)
	_socket.remove_dtls_session(source)


func _route_packet(packet: Dictionary, source: String) -> void:
	var sender: Variant = _sessions.peer_at(source)
	if sender == null:
		return
	if packet["client_id"] != sender["client_id"]:
		return
	var type_byte: int = packet["type"]
	if (type_byte == _Proto.PT_SESSION_CONFIG or type_byte == _Proto.PT_PACKET_TYPE_REGISTRY) \
			and sender["client_id"] != 1:
		return
	var dest_id: int = packet["destination"]
	if type_byte == _Proto.PT_PING and dest_id == 0:
		_socket.send_packet(_Proto.PT_PONG, 0, 0, sender["client_id"],
			{"original_timestamp": packet["payload"]["timestamp"]}, source)
		return
	var data := _Proto.encode_packet(type_byte, packet["sequence"], packet["client_id"], dest_id, packet["payload"])
	if dest_id == 0:
		for m in _sessions.members(sender["session_id"]):
			if not is_same(m, sender):
				_socket.send(data, m["address"])
		return
	var dest: Variant = _sessions.member(sender["session_id"], dest_id)
	if dest == null or is_same(dest, sender):
		return
	_socket.send(data, dest["address"])


func _remove_member(peer: Dictionary, sequence: int) -> void:
	var notice := _Proto.encode_packet(_Proto.PT_DISCONNECT_NOTICE, sequence, peer["client_id"], 0, {})
	var sid: int = peer["session_id"]
	var former := _sessions.members(sid)
	if peer["client_id"] == 1:
		_sessions.remove_session(sid)
		_pending_by_session.erase(sid)
		for addr in _pending_connections.keys():
			if _pending_connections[addr]["session_id"] == sid:
				_pending_connections.erase(addr)
		for key in _pending_reconnects.keys():
			if _pending_reconnects[key]["session_id"] == sid:
				_pending_reconnects.erase(key)
		print_verbose("NeonRelay: session %d closed" % sid)
	else:
		_sessions.remove(peer)
		print_verbose("NeonRelay: client %d left session %d" % [peer["client_id"], sid])
	for m in former:
		if not is_same(m, peer):
			_socket.send(notice, m["address"])


func _is_host_address(address: String) -> bool:
	var peer: Variant = _sessions.peer_at(address)
	return peer != null and peer["client_id"] == 1


func _pop_pending(session_id: int) -> String:
	var queue: Array = _pending_by_session.get(session_id, [])
	if queue.is_empty():
		return ""
	var addr: String = queue.pop_front()
	if queue.is_empty():
		_pending_by_session.erase(session_id)
	_pending_connections.erase(addr)
	return addr


func _discard_pending(session_id: int, address: String) -> void:
	if not _pending_by_session.has(session_id):
		return
	var queue: Array = _pending_by_session[session_id]
	queue.erase(address)
	if queue.is_empty():
		_pending_by_session.erase(session_id)


func _send_deny(address: String, reason: String) -> void:
	_socket.send_packet(_Proto.PT_CONNECT_DENY, 0, 0, 0, {"reason": reason}, address)


func _perform_cleanup(now: int) -> void:
	if now - _last_cleanup_ms < _config.relay_cleanup_interval_ms:
		return
	_last_cleanup_ms = now
	var timeout := _config.relay_client_timeout_ms
	_socket.expire_dtls_sessions(timeout)
	for peer in _sessions.stale_peers(now, timeout):
		var current: Variant = _sessions.peer_at(peer["address"])
		if current != null and is_same(current, peer):
			print_verbose("NeonRelay: evicting silent peer %d of session %d" % [peer["client_id"], peer["session_id"]])
			_remove_member(peer, 0)
	for addr in _pending_connections.keys():
		var pending: Dictionary = _pending_connections[addr]
		if now - int(pending["requested_at"]) > timeout:
			_pending_connections.erase(addr)
			_discard_pending(pending["session_id"], addr)
	for key in _pending_reconnects.keys():
		if now - int(_pending_reconnects[key]["requested_at"]) > timeout:
			_pending_reconnects.erase(key)
	for addr in _rate_limiters.keys():
		if now - int(_rate_limiters[addr].last_access_ms) > timeout:
			_rate_limiters.erase(addr)


static func _reconnect_key(session_id: int, client_id: int) -> String:
	return "%d:%d" % [session_id, client_id]
