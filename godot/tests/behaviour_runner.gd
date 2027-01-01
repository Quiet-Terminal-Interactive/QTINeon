## Behaviour runner for the GDScript implementation; see conformance/runners/README.md.
##
## [code]godot --headless --path godot -s res://tests/behaviour_runner.gd -- <mode> <args...>[/code]
extends SceneTree

var _out_mutex := Mutex.new()
var _component: NeonLifecycle = null
var _threads: Array = []


func emit(line: String) -> void:
	_out_mutex.lock()
	print(line)
	_out_mutex.unlock()


static func hx(data: Variant) -> String:
	var bytes: PackedByteArray = data.to_utf8_buffer() if data is String else data
	return "-" if bytes.is_empty() else bytes.hex_encode()


static func unhex(s: String) -> PackedByteArray:
	return PackedByteArray() if s == "-" else s.hex_decode()


## server:<cert.pem>:<key.pem>, trust:<ca.pem> or insecure
static func dtls(spec: String) -> DtlsConfig:
	var p := spec.split(":")
	match p[0]:
		"server":
			return DtlsConfig.from_key_store(p[1], p[2])
		"trust":
			return DtlsConfig.with_trust_store(p[1])
		"insecure":
			return DtlsConfig.insecure_trust_all()
	return null


static func config(args: Array) -> NeonConfig:
	var overrides := {}
	for arg in args:
		var parts: PackedStringArray = (arg as String).split("=", true, 1)
		if parts[0] == "dtls":
			overrides["dtls_config"] = dtls(parts[1])
			continue
		var key := (parts[0] as String).to_snake_case()
		if parts[1] == "true" or parts[1] == "false":
			overrides[key] = parts[1] == "true"
		else:
			overrides[key] = parts[1].to_int()
	return NeonConfig.new(overrides)


static func sent(seq: int) -> String:
	return "ERROR" if seq < 0 else "SENT %d" % seq


func _initialize() -> void:
	var args := Array(OS.get_cmdline_user_args())
	var mode: String = args.pop_front()
	var handler: Callable
	match mode:
		"relay":
			handler = _relay(args)
		"host":
			handler = _host(args)
		"client":
			handler = _client(args)
	if not handler.is_valid():
		quit(0)
		return
	var stdin_thread := Thread.new()
	stdin_thread.start(_read_commands.bind(handler))
	_threads.append(stdin_thread)


## Reads a chunk of stdin ending in "\n", or "" at end of input; the caller reassembles lines.
## OS.read_string_from_stdin() differs by version, so it is called dynamically: 4.3 takes no
## argument and returns at most 1023 bytes with the line ending kept, while 4.4 and newer take a
## buffer size and return one whole line without its ending, which is put back here.
static func _read_chunk() -> String:
	if Engine.get_version_info()["hex"] >= 0x040400:
		var line: String = OS.call("read_string_from_stdin", 65536)
		return line + "\n" if not line.is_empty() else ""
	return OS.call("read_string_from_stdin")


func _read_commands(handler: Callable) -> void:
	var pending := ""
	while true:
		var chunk := _read_chunk()
		if chunk.is_empty():
			break
		pending += chunk
		var newline := pending.find("\n")
		var done := false
		while newline >= 0:
			var line := pending.left(newline).strip_edges()
			pending = pending.substr(newline + 1)
			newline = pending.find("\n")
			if line.is_empty():
				continue
			var parts := Array(line.split(" ", false))
			if parts[0] == "quit":
				done = true
				break
			var reply: Variant = handler.call(parts)
			emit(reply if reply is String else "ERROR")
		if done:
			break
	OS.kill(OS.get_process_id())


func _start_loop(work: Callable) -> void:
	var t := Thread.new()
	t.start(work)
	_threads.append(t)


func _relay(args: Array) -> Callable:
	var relay := NeonRelay.new("127.0.0.1", config(args))
	if not relay.start():
		emit("START_FAILED")
		return Callable()
	_component = relay
	_start_loop(func() -> void:
		while true:
			relay.process_packets()
			OS.delay_msec(1))
	emit("READY %d" % relay.local_port())
	return func(line: Array) -> String:
		match line[0]:
			"state":
				return "STATE " + NeonLifecycle.State.keys()[relay.get_state()]
			"stop":
				return "STOPPED" if relay.stop() else "ERROR"
		return "ERROR"


func _host(args: Array) -> Callable:
	var host := NeonHost.new(int(args[0]), args[1], config(args.slice(2)))
	var registry := GamePacketRegistry.new()
	registry.register(0x10, "POSITION", "Player position")
	host.set_game_packet_registry(registry)
	host.set_client_connect_callback(func(id: int, name: String, sid: int) -> void: emit("CONNECT %d %d %s" % [id, sid, hx(name)]))
	host.set_client_deny_callback(func(name: String, reason: String) -> void: emit("DENY %s %s" % [hx(name), hx(reason)]))
	host.set_client_disconnect_callback(func(id: int) -> void: emit("DISCONNECT %d" % id))
	host.set_ping_received_callback(func(id: int) -> void: emit("PING %d" % id))
	host.set_unhandled_packet_callback(func(t: int, s: int, p: PackedByteArray, seq: int) -> void:
		emit("PACKET %d %d %d %s" % [t, s, seq, hx(p)]))
	host.set_delivery_failed_callback(func(seq: int) -> void: emit("FAILED %d" % seq))
	if not host.start():
		emit("START_FAILED")
		return Callable()
	_component = host
	_start_loop(func() -> void:
		while true:
			host.process_packets()
			OS.delay_msec(5))
	emit("READY %d" % host.get_local_port())
	return func(line: Array) -> String:
		match line[0]:
			"send":
				return sent(host.send_packet(unhex(line[3]), int(line[1]), int(line[2])))
			"reliable":
				return sent(host.send_reliable_packet(unhex(line[3]), int(line[1]), int(line[2])))
			"ack":
				return "ACKED %d" % int(host.acknowledge_packet(int(line[1]), int(line[2])))
			"clients":
				var items: PackedStringArray = []
				var clients := host.connected_clients()
				for id in clients:
					items.append("%d:%s" % [id, hx(clients[id])])
				return "CLIENTS " + ("-" if items.is_empty() else ",".join(items))
			"state":
				return "STATE " + NeonLifecycle.State.keys()[host.get_state()]
			"stop":
				return "STOPPED" if host.stop() else "ERROR"
		return "ERROR"


func _client(args: Array) -> Callable:
	var client := NeonClient.new(unhex(args[0]).get_string_from_utf8(), config(args.slice(3)))
	client.set_pong_callback(func(p: Dictionary) -> void: emit("PONG " + preload("res://addons/qti_neon/_protocol.gd").u64_to_string(p["original_timestamp"])))
	client.set_session_config_callback(func(c: Dictionary) -> void:
		emit("CONFIG %d %d %d" % [c["version"], c["tick_rate"], c["max_packet_size"]]))
	client.set_packet_type_registry_callback(func(r: Dictionary) -> void:
		var items: PackedStringArray = []
		for e in r["entries"]:
			items.append("%d:%s:%s" % [e["packet_id"], hx(e["name"]), hx(e["description"])])
		emit("REGISTRY " + ("-" if items.is_empty() else ",".join(items))))
	client.set_unhandled_packet_callback(func(t: int, s: int, p: PackedByteArray, seq: int) -> void:
		emit("PACKET %d %d %d %s" % [t, s, seq, hx(p)]))
	client.set_disconnect_callback(func(id: int) -> void: emit("DISCONNECT %d" % id))
	client.set_delivery_failed_callback(func(seq: int) -> void: emit("FAILED %d" % seq))
	if not client.join(int(args[1]), args[2]):
		emit("START_FAILED")
		return Callable()
	_component = client
	_start_loop(func() -> void:
		while true:
			if client.is_running():
				client.process_packets()
			OS.delay_msec(5))
	emit("READY %d" % client.get_client_id())
	return func(line: Array) -> String:
		match line[0]:
			"send":
				return sent(client.send_packet(unhex(line[3]), int(line[1]), int(line[2])))
			"reliable":
				return sent(client.send_reliable_packet(unhex(line[3]), int(line[1]), int(line[2])))
			"ack":
				if client.get_client_id() < 0:
					return "ERROR"
				return "ACKED %d" % int(client.acknowledge_packet(int(line[1]), int(line[2])))
			"reconnect":
				if client.reconnect(int(line[1])):
					return "RECONNECTED %d" % client.get_client_id()
				return "RECONNECT_FAILED"
			"state":
				return "STATE " + NeonLifecycle.State.keys()[client.get_state()]
			"stop":
				return "STOPPED" if client.stop() else "ERROR"
		return "ERROR"
