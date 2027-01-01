"""Immutable configuration shared by every Neon component."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .dtls import DtlsConfig


@dataclass(frozen=True, kw_only=True)
class NeonConfig:
    """Immutable configuration shared by `NeonRelay`, `NeonHost` and `NeonClient`.

    Use ``NeonConfig()`` for the defaults, or pass keyword arguments:

    ```python
    cfg = NeonConfig(relay_port=9001, host_session_tick_rate=30)
    ```

    Every option, its default and its valid range are the same in every QTI
    Neon implementation (see CONFIGURATION.md). An out-of-range value raises
    `ValueError`; an unknown option or a value of the wrong type raises
    `TypeError`.

    One instance can be shared by components in the same process, except when
    DTLS is enabled: the relay needs a server `DtlsConfig` and hosts and
    clients need a client one.
    """

    # --- Socket ---

    buffer_size: int = 65_535
    """Maximum UDP datagram size in bytes that is accepted when ``enforce_buffer_size`` is true."""
    enforce_buffer_size: bool = True
    """If true, received datagrams longer than ``buffer_size`` are discarded. If false, datagrams of any size up to 65535 bytes are accepted."""

    # --- Relay ---

    relay_port: int = 7777
    """UDP port the relay binds to. 0 picks an ephemeral port."""
    relay_cleanup_interval_ms: int = 5000
    """How often the relay evicts stale peers, pending requests and rate limiters (ms)."""
    relay_client_timeout_ms: int = 15_000
    """How long a peer, pending connection or rate limiter may be silent before the relay evicts it (ms)."""
    relay_main_loop_sleep_ms: int = 1
    """Sleep between relay loop iterations (ms)."""
    max_pending_connections: int = 64
    """Maximum connection requests, and separately reconnect requests, the relay holds while waiting for hosts."""
    max_rate_limiters: int = 1024
    """Maximum number of source addresses the relay tracks for rate limiting. Packets from new sources are dropped when full."""
    max_packets_per_second: int = 100
    """Maximum packets per second the relay accepts from one source address."""
    max_clients_per_session: int = 32
    """Maximum connected clients in one session, enforced by both the relay and the host."""
    max_total_connections: int = 1024
    """Maximum connected clients across all sessions on one relay."""

    # --- Host ---

    host_ack_timeout_ms: int = 2000
    """How long the host waits for a SESSION_CONFIG acknowledgement before resending it (ms)."""
    host_max_ack_retries: int = 5
    """How many times the host resends an unacknowledged SESSION_CONFIG."""
    host_session_token_timeout_ms: int = 300_000
    """How long a disconnected client's reconnect token stays valid (ms)."""
    host_graceful_shutdown_timeout_ms: int = 3000
    """How long ``NeonHost.stop()`` waits for outstanding acknowledgements (ms)."""
    host_processing_loop_sleep_ms: int = 10
    """Sleep between host loop iterations (ms)."""
    host_ping_interval_ms: int = 5000
    """How often the host pings the relay to keep its session registered (ms)."""
    host_session_tick_rate: int = 60
    """Tick rate advertised to clients in SESSION_CONFIG."""
    host_session_max_packet_size: int = 1200
    """Maximum game packet payload size in bytes, advertised to clients and enforced on send."""

    # --- Client ---

    client_connection_timeout_ms: int = 5000
    """Timeout for the DTLS handshake, relay registration, connect and each reconnect attempt (ms)."""
    client_ping_interval_ms: int = 5000
    """How often a client pings the host (ms)."""
    client_initial_reconnect_delay_ms: int = 1000
    """Delay before the second reconnect attempt; doubles after each failed attempt (ms)."""
    client_max_reconnect_delay_ms: int = 30_000
    """Upper bound for the reconnect delay (ms)."""
    client_max_reconnect_attempts: int = 6
    """Default number of reconnect attempts."""
    client_processing_loop_sleep_ms: int = 10
    """Sleep between client loop iterations (ms)."""

    # --- Reliable delivery ---

    reliable_packet_timeout_ms: int = 2000
    """How long to wait for an ACK before resending a reliable packet (ms)."""
    reliable_packet_max_retries: int = 5
    """How many times a reliable packet is resent before delivery is reported as failed."""

    # --- DTLS ---

    dtls_config: "DtlsConfig | None" = field(default=None, compare=False)
    """DTLS configuration, or ``None`` to disable encryption.

    The relay needs a server-side `DtlsConfig` (certificate and key); hosts
    and clients need a client-side one (trust store).
    """

    @property
    def is_dtls_enabled(self) -> bool:
        """``True`` if a `DtlsConfig` has been set."""
        return self.dtls_config is not None

    def __post_init__(self) -> None:
        for name, minimum, maximum in _RANGES:
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f"{name} must be an integer, got {value!r}")
            if not minimum <= value <= maximum:
                raise ValueError(f"{name} must be {minimum}-{maximum}, got {value}")
        if not isinstance(self.enforce_buffer_size, bool):
            raise TypeError("enforce_buffer_size must be a bool")


_INT_MAX = 2_147_483_647
"""Upper bound of every integer option without a smaller one (a signed 32-bit int)."""

_RANGES: tuple[tuple[str, int, int], ...] = (
    ("buffer_size", 8, 65535),
    ("relay_port", 0, 65535),
    ("relay_cleanup_interval_ms", 0, _INT_MAX),
    ("relay_client_timeout_ms", 0, _INT_MAX),
    ("relay_main_loop_sleep_ms", 0, _INT_MAX),
    ("max_pending_connections", 1, _INT_MAX),
    ("max_rate_limiters", 1, _INT_MAX),
    ("max_packets_per_second", 1, _INT_MAX),
    ("max_clients_per_session", 1, 253),
    ("max_total_connections", 1, _INT_MAX),
    ("host_ack_timeout_ms", 0, _INT_MAX),
    ("host_max_ack_retries", 0, _INT_MAX),
    ("host_session_token_timeout_ms", 0, _INT_MAX),
    ("host_graceful_shutdown_timeout_ms", 0, _INT_MAX),
    ("host_processing_loop_sleep_ms", 0, _INT_MAX),
    ("host_ping_interval_ms", 0, _INT_MAX),
    ("host_session_tick_rate", 1, 32767),
    ("host_session_max_packet_size", 1, 32767),
    ("client_connection_timeout_ms", 0, _INT_MAX),
    ("client_ping_interval_ms", 0, _INT_MAX),
    ("client_initial_reconnect_delay_ms", 0, _INT_MAX),
    ("client_max_reconnect_delay_ms", 0, _INT_MAX),
    ("client_max_reconnect_attempts", 0, _INT_MAX),
    ("client_processing_loop_sleep_ms", 0, _INT_MAX),
    ("reliable_packet_timeout_ms", 0, _INT_MAX),
    ("reliable_packet_max_retries", 0, _INT_MAX),
)
