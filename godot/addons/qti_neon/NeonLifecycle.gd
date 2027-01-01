## Lifecycle shared by [NeonRelay], [NeonHost] and [NeonClient].
##
## A component moves CREATED -> STARTING -> RUNNING (or FAILED), and RUNNING -> STOPPING ->
## STOPPED (or FAILED). [method start] works only from CREATED and [method stop] only from
## RUNNING; otherwise they report an error and return [code]false[/code].
class_name NeonLifecycle
extends RefCounted

## Version of this QTI Neon implementation, separate from the wire protocol version.
const LIBRARY_VERSION := "2.0.0"

## Lifecycle states.
enum State { CREATED, STARTING, RUNNING, STOPPING, STOPPED, FAILED }

var _state: State = State.CREATED
var _state_mutex := Mutex.new()


## Returns the current [enum State].
func get_state() -> State:
	_state_mutex.lock()
	var s := _state
	_state_mutex.unlock()
	return s


## Returns [code]true[/code] while the component is RUNNING.
func is_running() -> bool:
	return get_state() == State.RUNNING


## Starts the component. Returns [code]true[/code] on success.
func start() -> bool:
	_state_mutex.lock()
	if _state != State.CREATED:
		var s := _state
		_state_mutex.unlock()
		push_error("%s: cannot start from state %s" % [_component_name(), State.keys()[s]])
		return false
	_state = State.STARTING
	_state_mutex.unlock()
	var error := _do_start()
	if not error.is_empty():
		push_error("%s: start failed: %s" % [_component_name(), error])
		_set_state(State.FAILED)
		return false
	_set_state(State.RUNNING)
	return true


## Stops the component. Returns [code]true[/code] on success.
func stop() -> bool:
	_state_mutex.lock()
	if _state != State.RUNNING:
		var s := _state
		_state_mutex.unlock()
		push_error("%s: cannot stop from state %s" % [_component_name(), State.keys()[s]])
		return false
	_state = State.STOPPING
	_state_mutex.unlock()
	var error := _do_stop()
	if not error.is_empty():
		push_error("%s: stop failed: %s" % [_component_name(), error])
		_set_state(State.FAILED)
		return false
	_set_state(State.STOPPED)
	return true


func _set_state(s: State) -> void:
	_state_mutex.lock()
	_state = s
	_state_mutex.unlock()


## Starts the component; returns an empty string on success or an error message.
func _do_start() -> String:
	return ""


## Stops the component; returns an empty string on success or an error message.
func _do_stop() -> String:
	return ""


func _component_name() -> String:
	return "Neon"
