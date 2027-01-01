## Headless test runner for the QTI Neon GDScript implementation.
##
## [code]godot --headless --path godot -s res://tests/run_tests.gd[/code]
## Exits with status 0 if every test passes.
extends SceneTree

const _Proto = preload("res://addons/qti_neon/_protocol.gd")
const _Ack = preload("res://addons/qti_neon/_ack.gd")
const _Cases = preload("res://tests/config_cases.gd")

var _failures: Array = []
var _passed := 0
var _current := ""


func _initialize() -> void:
	var tests := [
		"test_conformance_valid", "test_conformance_invalid", "test_is_valid_name",
		"test_encoders_reject_what_decoders_reject", "test_config_defaults", "test_config_bounds",
		"test_config_rejects_unknown_and_wrong_types", "test_registry_rules", "test_ack_tracker",
		"test_duplicate_filter", "test_lifecycle_rules", "test_integration",
	]
	for t in tests:
		_current = t
		var before := _failures.size()
		call(t)
		if _failures.size() == before:
			_passed += 1
			print("PASS ", t)
		else:
			print("FAIL ", t)
	for f in _failures:
		printerr(f)
	print("%d passed, %d failed" % [_passed, tests.size() - _passed])
	quit(0 if _passed == tests.size() else 1)


func check(cond: bool, what: String) -> void:
	if not cond:
		_failures.append("%s: %s" % [_current, what])


func _vectors() -> Dictionary:
	var path := ProjectSettings.globalize_path("res://").path_join("../conformance/vectors.json")
	return JSON.parse_string(FileAccess.get_file_as_string(path))


static func _u64(text: String) -> int:
	var limbs := [0, 0, 0, 0]
	for ch in text:
		var carry := ch.to_int()
		for i in 4:
			var v: int = limbs[i] * 10 + carry
			limbs[i] = v & 0xFFFF
			carry = v >> 16
	var b := PackedByteArray()
	b.resize(8)
	for i in 4:
		b.encode_u16(i * 2, limbs[i])
	return b.decode_u64(0)


func _to_payload(v: Dictionary) -> Dictionary:
	var out := {}
	for k in v:
		var value: Variant = v[k]
		if k == "type":
			continue
		if k in ["token", "host_token", "timestamp", "original_timestamp"]:
			out[k] = _u64(value)
		elif k == "payload":
			out[k] = (value as String).hex_decode()
		elif k == "entries":
			var entries: Array = []
			for e in value:
				entries.append({"packet_id": int(e["packet_id"]), "name": e["name"], "description": e["description"]})
			out[k] = entries
		elif k == "sequences":
			var seqs: Array = []
			for s in value:
				seqs.append(int(s))
			out[k] = seqs
		elif value is float:
			out[k] = int(value)
		else:
			out[k] = value
	return out


func test_conformance_valid() -> void:
	for v in _vectors()["valid"]:
		var data: PackedByteArray = (v["bytes"] as String).hex_decode()
		var packet := _Proto.decode_packet(data)
		check(not packet.is_empty(), "%s did not decode" % v["name"])
		if packet.is_empty():
			continue
		var h: Dictionary = v["header"]
		check(packet["type"] == int(h["packet_type"]) and packet["sequence"] == int(h["sequence"])
			and packet["client_id"] == int(h["client_id"]) and packet["destination"] == int(h["destination_id"]),
			"%s header mismatch" % v["name"])
		var want := _to_payload(v["payload"])
		var got: Dictionary = packet["payload"].duplicate()
		check(got["type"] == v["payload"]["type"], "%s payload type %s" % [v["name"], got["type"]])
		got.erase("type")
		check(str(got) == str(want), "%s payload %s != %s" % [v["name"], got, want])
		var encoded := _Proto.encode_packet(int(h["packet_type"]), int(h["sequence"]), int(h["client_id"]),
			int(h["destination_id"]), want)
		check(encoded == data, "%s encoded %s" % [v["name"], encoded.hex_encode()])
	check(_Proto.u64_to_string(_u64("18446744073709551615")) == "18446744073709551615", "u64 round trip")


func test_conformance_invalid() -> void:
	for v in _vectors()["invalid"]:
		var packet := _Proto.decode_packet((v["bytes"] as String).hex_decode())
		check(packet.is_empty(), "%s decoded" % v["name"])


func test_is_valid_name() -> void:
	check(_Proto.is_valid_name("player1"), "plain name")
	check(_Proto.is_valid_name("日本語"), "non-ASCII name")
	check(_Proto.is_valid_name("a".repeat(64)), "64 bytes")
	check(not _Proto.is_valid_name("a".repeat(65)), "65 bytes")
	check(not _Proto.is_valid_name(""), "empty")
	check(not _Proto.is_valid_name(" a"), "leading space")
	check(not _Proto.is_valid_name("a "), "trailing space")
	check(not _Proto.is_valid_name("a\tb"), "tab")
	check(not _Proto.is_valid_name("a" + char(0x7F)), "DEL")


func test_encoders_reject_what_decoders_reject() -> void:
	check(_Proto.encode_packet(_Proto.PT_CONNECT_REQUEST, 0, 0, 1, {"name": "", "session_id": 1}).is_empty(), "empty name")
	check(_Proto.encode_packet(_Proto.PT_CONNECT_REQUEST, 0, 0, 1, {"name": "a".repeat(65), "session_id": 1}).is_empty(), "long name")
	check(_Proto.encode_packet(_Proto.PT_CONNECT_DENY, 0, 0, 0, {"reason": ""}).is_empty(), "empty reason")
	check(_Proto.encode_packet(_Proto.PT_CONNECT_DENY, 0, 0, 0, {"reason": "r".repeat(257)}).is_empty(), "long reason")
	check(not _Proto.encode_packet(_Proto.PT_CONNECT_DENY, 0, 0, 0, {"reason": "r".repeat(256)}).is_empty(), "256-byte reason")
	var many: Array = []
	for i in 101:
		many.append(i)
	check(_Proto.encode_packet(_Proto.PT_ACK, 0, 0, 0, {"sequences": many}).is_empty(), "101 sequences")
	var entries: Array = []
	for i in 101:
		entries.append({"packet_id": 0x10, "name": "n", "description": ""})
	check(_Proto.encode_packet(_Proto.PT_PACKET_TYPE_REGISTRY, 0, 0, 0, {"entries": entries}).is_empty(), "101 entries")
	check(_Proto.encode_packet(_Proto.PT_PACKET_TYPE_REGISTRY, 0, 0, 0,
		{"entries": [ {"packet_id": 0x10, "name": "n".repeat(65), "description": ""}]}).is_empty(), "long entry name")
	check(_Proto.encode_packet(_Proto.PT_PACKET_TYPE_REGISTRY, 0, 0, 0,
		{"entries": [ {"packet_id": 0x10, "name": "n", "description": "d".repeat(256)}]}).is_empty(), "long description")
	check(_Proto.encode_packet(0x07, 0, 0, 0, {}).is_empty(), "reserved type")


func test_config_defaults() -> void:
	var cfg := NeonConfig.new()
	for key in _Cases.DEFAULTS:
		check(cfg.get(key) == _Cases.DEFAULTS[key], "%s = %s" % [key, cfg.get(key)])
	check(cfg.dtls_config == null and not cfg.is_dtls_enabled(), "dtls off by default")
	check(cfg.validate() == "", "defaults valid: " + cfg.validate())


func test_config_bounds() -> void:
	for key in _Cases.RANGES:
		var bounds: Array = _Cases.RANGES[key]
		check(NeonConfig.new({key: bounds[0]}).validate() == "", "%s min accepted" % key)
		check(NeonConfig.new({key: bounds[1]}).validate() == "", "%s max accepted" % key)
		check(NeonConfig.new({key: bounds[0] - 1}).validate() != "", "%s below min rejected" % key)
		check(NeonConfig.new({key: bounds[1] + 1}).validate() != "", "%s above max rejected" % key)


func test_config_rejects_unknown_and_wrong_types() -> void:
	check(NeonConfig.new({"buffer_pool_init_size": 16}).validate() != "", "removed option rejected")
	check(NeonConfig.new({"no_such_option": 1}).validate() != "", "unknown option rejected")
	check(NeonConfig.new({"relay_port": "7777"}).validate() != "", "string for int rejected")
	check(NeonConfig.new({"relay_port": 7777.0}).validate() != "", "float for int rejected")
	check(NeonConfig.new({"relay_port": true}).validate() != "", "bool for int rejected")
	check(NeonConfig.new({"enforce_buffer_size": 1}).validate() != "", "int for bool rejected")
	check(NeonConfig.new({"enforce_buffer_size": false}).validate() == "", "bool accepted")


func test_registry_rules() -> void:
	var r := GamePacketRegistry.new()
	check(r.is_empty(), "starts empty")
	check(r._check(0x10, "POSITION", "Player position") == "", "valid entry")
	check(r._check(0x10, "AGAIN", "") != "", "duplicate id")
	check(r._check(0x0F, "LOW", "") != "", "core id")
	check(r._check(0x100, "HIGH", "") != "", "id above 0xFF")
	check(r._check(0x11, "n".repeat(65), "") != "", "long name")
	check(r._check(0x11, "", "") == "", "empty name allowed")
	check(r._check(0x12, "D", "d".repeat(256)) != "", "long description")
	for id in range(0x13, 0x13 + 98):
		r._check(id, "T", "")
	check(r.descriptors().size() == 100, "100 entries")
	check(r._check(0xF0, "MORE", "") != "", "101st entry")
	check(r.descriptors()[0]["name"] == "POSITION", "registration order")


func test_ack_tracker() -> void:
	var t := _Ack.new(100, 2)
	t.track(5, 2, PackedByteArray([1]), 0)
	check(t.process(50)["resend"].is_empty(), "nothing before timeout")
	check(t.process(100)["resend"].size() == 1, "first resend")
	check(t.process(200)["resend"].size() == 1, "second resend")
	var r := t.process(300)
	check(r["resend"].is_empty() and r["failed"] == [5], "fails after max retries")
	t.track(6, 3, PackedByteArray([2]), 0)
	check(t.acknowledge(6) and not t.acknowledge(6), "acknowledge once")
	t.track(7, 3, PackedByteArray([3]), 0)
	t.forget_destination(3)
	check(not t.has_pending(), "forget destination")


func test_duplicate_filter() -> void:
	var f := _Ack.DuplicateFilter.new()
	check(f.first_time(2, 10) and not f.first_time(2, 10), "duplicate detected")
	check(f.first_time(3, 10), "per sender")
	for s in range(11, 11 + 1024):
		f.first_time(2, s)
	check(f.first_time(2, 10), "window of 1024")


func test_lifecycle_rules() -> void:
	var host := NeonHost.new(0, "127.0.0.1:1")
	check(not host.start(), "session_id 0 refused")
	check(host.get_state() == NeonLifecycle.State.FAILED, "FAILED after refused start")
	var relay := NeonRelay.new("127.0.0.1", NeonConfig.new({"buffer_size": 7}))
	check(not relay.start(), "invalid config refused")
	var client := NeonClient.new("bad name ")
	check(not client.stop(), "stop from CREATED refused")


func _wait(cond: Callable, timeout_ms: int = 3000) -> bool:
	var deadline := Time.get_ticks_msec() + timeout_ms
	while Time.get_ticks_msec() < deadline:
		if cond.call():
			return true
		OS.delay_msec(10)
	return cond.call()


func test_integration() -> void:
	var cfg := NeonConfig.new({
		"relay_port": 0, "client_initial_reconnect_delay_ms": 50, "reliable_packet_timeout_ms": 100,
		"host_processing_loop_sleep_ms": 2, "client_processing_loop_sleep_ms": 2,
	})
	var relay := NeonRelay.new("127.0.0.1", cfg)
	check(relay.start(), "relay starts")
	var relay_thread := Thread.new()
	relay_thread.start(func() -> void:
		while relay.is_running():
			relay.process_packets()
			OS.delay_msec(1))
	var address := "127.0.0.1:%d" % relay.local_port()

	var events := {"connected": [], "host_packets": [], "client_packets": [], "configs": [], "registries": [],
		"host_disconnects": [], "client_disconnects": []}
	var registry := GamePacketRegistry.new()
	registry.register(0x10, "POSITION", "Player position")
	var host := NeonHost.new(42, address, cfg)
	host.set_game_packet_registry(registry)
	host.set_client_connect_callback(func(id: int, name: String, sid: int) -> void: events["connected"].append([id, name, sid]))
	host.set_client_disconnect_callback(func(id: int) -> void: events["host_disconnects"].append(id))
	host.set_unhandled_packet_callback(func(t: int, from: int, payload: PackedByteArray, seq: int) -> void:
		events["host_packets"].append([t, from, payload, seq])
		if t == 0x11:
			host.acknowledge_packet(from, seq))
	check(host.start(), "host starts")
	var host_thread := Thread.new()
	host_thread.start(func() -> void:
		while host.is_running():
			host.process_packets()
			OS.delay_msec(2))

	var client := NeonClient.new("player1", cfg)
	client.set_session_config_callback(func(c: Dictionary) -> void: events["configs"].append(c))
	client.set_packet_type_registry_callback(func(r: Dictionary) -> void: events["registries"].append(r))
	client.set_unhandled_packet_callback(func(t: int, from: int, payload: PackedByteArray, seq: int) -> void:
		events["client_packets"].append([t, from, payload, seq]))
	client.set_disconnect_callback(func(id: int) -> void: events["client_disconnects"].append(id))
	check(client.join(42, address), "client joins")
	check(client.get_client_id() == 2, "client id 2")
	var client_thread := Thread.new()
	client_thread.start(client.run)

	check(_wait(func() -> bool: return events["configs"].size() == 1), "session config received")
	check(_wait(func() -> bool: return events["registries"].size() == 1), "registry received")
	if events["registries"].size() == 1:
		check(events["registries"][0]["entries"][0]["name"] == "POSITION", "registry contents")
	check(events["connected"] == [[2, "player1", 42]], "connect callback %s" % [events["connected"]])
	check(host.connected_clients() == {2: "player1"}, "connected clients")

	check(client.send_packet(PackedByteArray([1, 2, 3]), 0x10, 1) >= 0, "client send")
	check(_wait(func() -> bool: return events["host_packets"].size() == 1), "host got packet")
	check(host.send_packet(PackedByteArray([9]), 0x10, 0) >= 0, "host broadcast")
	check(_wait(func() -> bool: return events["client_packets"].size() == 1), "client got packet")

	var failed: Array = []
	client.set_delivery_failed_callback(func(seq: int) -> void: failed.append(seq))
	client.send_reliable_packet(PackedByteArray([7]), 0x11, 1)
	check(_wait(func() -> bool: return not client._reliable.has_pending()), "reliable packet acknowledged")
	check(failed.is_empty(), "no delivery failure")
	check(client.send_packet(PackedByteArray(), 0x05, 1) == -1, "core type refused")
	var too_big := PackedByteArray()
	too_big.resize(1201)
	check(client.send_packet(too_big, 0x10, 1) == -1, "oversized payload refused")

	check(client.stop(), "client stops")
	client_thread.wait_to_finish()
	check(_wait(func() -> bool: return events["host_disconnects"] == [2]), "host saw disconnect")
	check(client.reconnect(3), "client reconnects")
	check(client.get_client_id() == 2 and client.is_running(), "same id after reconnect")
	check(_wait(func() -> bool: return events["connected"].size() == 2), "reconnect callback")

	host.stop()
	host_thread.wait_to_finish()
	client.process_packets()
	check(_wait(func() -> bool:
		client.process_packets()
		return events["client_disconnects"].has(1)), "client saw host leave")
	client.close()
	relay.stop()
	relay_thread.wait_to_finish()
