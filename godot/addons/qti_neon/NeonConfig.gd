## Configuration shared by [NeonRelay], [NeonHost] and [NeonClient].
##
## Every option has the same name (in snake_case), default and valid range in every QTI Neon
## implementation. Times are in milliseconds. Options a component does not use are ignored.
## [codeblock]
## var config := NeonConfig.new({"relay_port": 9000, "max_clients_per_session": 8})
## [/codeblock]
## Passing an unknown key, or a value of the wrong type, to [method _init] makes
## [method validate] report it. [NeonRelay], [NeonHost] and [NeonClient] validate their
## config and refuse to start with an invalid one.
class_name NeonConfig
extends RefCounted

## Largest value of any integer option (2147483647).
const INT_MAX := 2147483647

## Maximum UDP datagram size in bytes that is accepted when [member enforce_buffer_size] is true.
## Valid range: [8, 65535].
var buffer_size: int = 65535

## If true, received datagrams longer than [member buffer_size] are discarded. If false, datagrams of any size up to 65535 bytes are accepted.
var enforce_buffer_size: bool = true

## UDP port the relay binds to. 0 picks an ephemeral port.
## Valid range: [0, 65535].
var relay_port: int = 7777

## How often the relay evicts stale peers, pending requests and rate limiters (ms).
## Valid range: [0, 2147483647].
var relay_cleanup_interval_ms: int = 5000

## How long a peer, pending connection or rate limiter may be silent before the relay evicts it (ms).
## Valid range: [0, 2147483647].
var relay_client_timeout_ms: int = 15000

## Sleep between relay loop iterations (ms).
## Valid range: [0, 2147483647].
var relay_main_loop_sleep_ms: int = 1

## Maximum connection requests, and separately reconnect requests, the relay holds while waiting for hosts.
## Valid range: [1, 2147483647].
var max_pending_connections: int = 64

## Maximum number of source addresses the relay tracks for rate limiting. Packets from new sources are dropped when full.
## Valid range: [1, 2147483647].
var max_rate_limiters: int = 1024

## Maximum packets per second the relay accepts from one source address.
## Valid range: [1, 2147483647].
var max_packets_per_second: int = 100

## Maximum connected clients in one session, enforced by both the relay and the host.
## Valid range: [1, 253].
var max_clients_per_session: int = 32

## Maximum connected clients across all sessions on one relay.
## Valid range: [1, 2147483647].
var max_total_connections: int = 1024

## How long the host waits for a SESSION_CONFIG acknowledgement before resending it (ms).
## Valid range: [0, 2147483647].
var host_ack_timeout_ms: int = 2000

## How many times the host resends an unacknowledged SESSION_CONFIG.
## Valid range: [0, 2147483647].
var host_max_ack_retries: int = 5

## How long a disconnected client's reconnect token stays valid (ms).
## Valid range: [0, 2147483647].
var host_session_token_timeout_ms: int = 300000

## How long [code]NeonHost.stop()[/code] waits for outstanding acknowledgements (ms).
## Valid range: [0, 2147483647].
var host_graceful_shutdown_timeout_ms: int = 3000

## Sleep between host loop iterations (ms).
## Valid range: [0, 2147483647].
var host_processing_loop_sleep_ms: int = 10

## How often the host pings the relay to keep its session registered (ms).
## Valid range: [0, 2147483647].
var host_ping_interval_ms: int = 5000

## Tick rate advertised to clients in SESSION_CONFIG.
## Valid range: [1, 32767].
var host_session_tick_rate: int = 60

## Maximum game packet payload size in bytes, advertised to clients and enforced on send.
## Valid range: [1, 32767].
var host_session_max_packet_size: int = 1200

## Timeout for the DTLS handshake, relay registration, connect and each reconnect attempt (ms).
## Valid range: [0, 2147483647].
var client_connection_timeout_ms: int = 5000

## How often a client pings the host (ms).
## Valid range: [0, 2147483647].
var client_ping_interval_ms: int = 5000

## Delay before the second reconnect attempt; doubles after each failed attempt (ms).
## Valid range: [0, 2147483647].
var client_initial_reconnect_delay_ms: int = 1000

## Upper bound for the reconnect delay (ms).
## Valid range: [0, 2147483647].
var client_max_reconnect_delay_ms: int = 30000

## Default number of reconnect attempts.
## Valid range: [0, 2147483647].
var client_max_reconnect_attempts: int = 6

## Sleep between client loop iterations (ms).
## Valid range: [0, 2147483647].
var client_processing_loop_sleep_ms: int = 10

## How long to wait for an ACK before resending a reliable packet (ms).
## Valid range: [0, 2147483647].
var reliable_packet_timeout_ms: int = 2000

## How many times a reliable packet is resent before delivery is reported as failed.
## Valid range: [0, 2147483647].
var reliable_packet_max_retries: int = 5

## DTLS settings. [code]null[/code] (the default) means plain UDP.
var dtls_config: DtlsConfig = null

const _RANGES := {
	"buffer_size": [8, 65535],
	"relay_port": [0, 65535],
	"relay_cleanup_interval_ms": [0, INT_MAX],
	"relay_client_timeout_ms": [0, INT_MAX],
	"relay_main_loop_sleep_ms": [0, INT_MAX],
	"max_pending_connections": [1, INT_MAX],
	"max_rate_limiters": [1, INT_MAX],
	"max_packets_per_second": [1, INT_MAX],
	"max_clients_per_session": [1, 253],
	"max_total_connections": [1, INT_MAX],
	"host_ack_timeout_ms": [0, INT_MAX],
	"host_max_ack_retries": [0, INT_MAX],
	"host_session_token_timeout_ms": [0, INT_MAX],
	"host_graceful_shutdown_timeout_ms": [0, INT_MAX],
	"host_processing_loop_sleep_ms": [0, INT_MAX],
	"host_ping_interval_ms": [0, INT_MAX],
	"host_session_tick_rate": [1, 32767],
	"host_session_max_packet_size": [1, 32767],
	"client_connection_timeout_ms": [0, INT_MAX],
	"client_ping_interval_ms": [0, INT_MAX],
	"client_initial_reconnect_delay_ms": [0, INT_MAX],
	"client_max_reconnect_delay_ms": [0, INT_MAX],
	"client_max_reconnect_attempts": [0, INT_MAX],
	"client_processing_loop_sleep_ms": [0, INT_MAX],
	"reliable_packet_timeout_ms": [0, INT_MAX],
	"reliable_packet_max_retries": [0, INT_MAX],
}

const _BOOLS := [
	"enforce_buffer_size",
]

var _errors: PackedStringArray = PackedStringArray()


## Creates a config with defaults, then applies [param overrides] (option name to value).
func _init(overrides: Dictionary = {}) -> void:
	for key in overrides:
		var value: Variant = overrides[key]
		if not key is String and not key is StringName:
			_errors.append("Unknown config key: %s" % str(key))
		elif _RANGES.has(key):
			if typeof(value) != TYPE_INT:
				_errors.append("%s must be an integer" % key)
			else:
				set(key, value)
		elif key in _BOOLS:
			if typeof(value) != TYPE_BOOL:
				_errors.append("%s must be a bool" % key)
			else:
				set(key, value)
		elif key == "dtls_config":
			if value != null and not value is DtlsConfig:
				_errors.append("dtls_config must be a DtlsConfig or null")
			else:
				dtls_config = value
		else:
			_errors.append("Unknown config key: %s" % str(key))


## Returns an empty string if every option is valid, otherwise a description of the first problem.
func validate() -> String:
	if not _errors.is_empty():
		return _errors[0]
	for key in _RANGES:
		var bounds: Array = _RANGES[key]
		var value: int = get(key)
		if value < bounds[0] or value > bounds[1]:
			return "%s must be in [%d, %d], got %d" % [key, bounds[0], bounds[1], value]
	return ""


## Returns [code]true[/code] if [member dtls_config] is set.
func is_dtls_enabled() -> bool:
	return dtls_config != null
