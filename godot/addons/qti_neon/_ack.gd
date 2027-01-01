## Tracks packets waiting for an ACK and decides when to resend them.
##
## A tracked packet is resent each time [code]timeout_ms[/code] passes without an ACK; after
## [code]max_retries[/code] resends, the next timeout reports it as failed. Safe to use from
## several threads.

var _timeout_ms: int
var _max_retries: int
var _pending: Dictionary = {}
var _mutex := Mutex.new()


func _init(timeout_ms: int, max_retries: int) -> void:
	_timeout_ms = timeout_ms
	_max_retries = max_retries


## Starts tracking [param data], the encoded packet with [param sequence] sent to [param destination].
func track(sequence: int, destination: int, data: PackedByteArray, now_ms: int) -> void:
	_mutex.lock()
	_pending.erase(sequence)
	_pending[sequence] = {"data": data, "destination": destination, "sent_at": now_ms, "retries": 0}
	_mutex.unlock()


## Stops tracking [param sequence]. Returns [code]true[/code] if it was tracked.
func acknowledge(sequence: int) -> bool:
	_mutex.lock()
	var had := _pending.erase(sequence)
	_mutex.unlock()
	return had


## Stops tracking every packet sent to [param destination].
func forget_destination(destination: int) -> void:
	_mutex.lock()
	for seq in _pending.keys():
		if _pending[seq]["destination"] == destination:
			_pending.erase(seq)
	_mutex.unlock()


## Returns [code]{"resend": Array[PackedByteArray], "failed": Array[int]}[/code] in tracking order.
func process(now_ms: int) -> Dictionary:
	var resend: Array = []
	var failed: Array = []
	_mutex.lock()
	for seq in _pending.keys():
		var e: Dictionary = _pending[seq]
		if now_ms - int(e["sent_at"]) < _timeout_ms:
			continue
		if int(e["retries"]) >= _max_retries:
			failed.append(seq)
			_pending.erase(seq)
		else:
			e["retries"] = int(e["retries"]) + 1
			e["sent_at"] = now_ms
			resend.append(e["data"])
	_mutex.unlock()
	return {"resend": resend, "failed": failed}


## Returns [code]true[/code] if any packet is waiting for an ACK.
func has_pending() -> bool:
	_mutex.lock()
	var any := not _pending.is_empty()
	_mutex.unlock()
	return any


## Remembers the last [constant WINDOW] acknowledged sequences of each sender.
class DuplicateFilter:
	## How many sequence numbers are remembered per sender.
	const WINDOW := 1024

	var _windows: Dictionary = {}
	var _mutex := Mutex.new()

	## Records ([param sender], [param sequence]); returns [code]true[/code] the first time it is seen.
	func first_time(sender: int, sequence: int) -> bool:
		_mutex.lock()
		if not _windows.has(sender):
			_windows[sender] = {"seen": {}, "order": []}
		var w: Dictionary = _windows[sender]
		var seen: Dictionary = w["seen"]
		if seen.has(sequence):
			_mutex.unlock()
			return false
		seen[sequence] = true
		var order: Array = w["order"]
		order.append(sequence)
		if order.size() > WINDOW:
			seen.erase(order.pop_front())
		_mutex.unlock()
		return true

	## Forgets everything recorded for [param sender].
	func forget(sender: int) -> void:
		_mutex.lock()
		_windows.erase(sender)
		_mutex.unlock()
