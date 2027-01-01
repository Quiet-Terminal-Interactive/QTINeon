## Per-source token bucket used by [NeonRelay].
##
## Holds [code]max_tokens[/code] tokens, refilled to full once a second has passed since the
## last refill; each accepted packet takes one token.

var _max_tokens: int
var _tokens: int
var _last_refill_ms: int
## Time of the last [method allow_packet] call (ms, [method Time.get_ticks_msec]).
var last_access_ms: int


func _init(max_tokens_per_second: int, now_ms: int) -> void:
	_max_tokens = max_tokens_per_second
	_tokens = max_tokens_per_second
	_last_refill_ms = now_ms
	last_access_ms = now_ms


## Takes a token if one is available.
func allow_packet(now_ms: int) -> bool:
	last_access_ms = now_ms
	if now_ms - _last_refill_ms >= 1000:
		_tokens = _max_tokens
		_last_refill_ms = now_ms
	if _tokens > 0:
		_tokens -= 1
		return true
	return false
