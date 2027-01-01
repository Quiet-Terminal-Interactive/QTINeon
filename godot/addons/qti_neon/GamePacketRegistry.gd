## Application-defined game packet types, advertised to clients in a
## [code]PACKET_TYPE_REGISTRY[/code] packet.
##
## [codeblock]
## var registry := GamePacketRegistry.new()
## registry.register(0x10, "POSITION", "Player position update")
## host.set_game_packet_registry(registry)
## [/codeblock]
## Safe to use from several threads.
class_name GamePacketRegistry
extends RefCounted

const _Proto = preload("res://addons/qti_neon/_protocol.gd")

var _descriptors: Array = []
var _mutex := Mutex.new()


## Registers a game packet type. Returns an empty string on success, or the reason it was
## refused: [param packet_id] outside 0x10-0xFF or already registered, [param name] over 64
## UTF-8 bytes, [param description] over 255 UTF-8 bytes, or 100 types already registered.
func register(packet_id: int, name: String, description: String = "") -> String:
	var error := _check(packet_id, name, description)
	if not error.is_empty():
		push_error("GamePacketRegistry: " + error)
	return error


func _check(packet_id: int, name: String, description: String) -> String:
	if packet_id < 0x10 or packet_id > 0xFF:
		return "packet_id must be 0x10-0xFF, got 0x%02x" % packet_id
	if _Proto._has_surrogate(name):
		return "name is not valid Unicode"
	if _Proto._has_surrogate(description):
		return "description is not valid Unicode"
	if _Proto._encode_string(name, 0, _Proto.MAX_NAME_LENGTH) == null:
		return "name must be at most 64 UTF-8 bytes"
	if _Proto._encode_string(description, 0, _Proto.MAX_DESCRIPTION_LENGTH) == null:
		return "description must be at most 255 UTF-8 bytes"
	_mutex.lock()
	for d in _descriptors:
		if d["packet_id"] == packet_id:
			_mutex.unlock()
			return "packet_id 0x%02x is already registered" % packet_id
	if _descriptors.size() >= _Proto.MAX_ENTRY_COUNT:
		_mutex.unlock()
		return "at most 100 packet types can be registered"
	_descriptors.append({"packet_id": packet_id, "name": name, "description": description})
	_mutex.unlock()
	return ""


## Returns the registered types, in registration order, as [code]{packet_id, name, description}[/code] dictionaries.
func descriptors() -> Array:
	_mutex.lock()
	var out := _descriptors.duplicate(true)
	_mutex.unlock()
	return out


## Returns [code]true[/code] if no types are registered.
func is_empty() -> bool:
	_mutex.lock()
	var empty := _descriptors.is_empty()
	_mutex.unlock()
	return empty
