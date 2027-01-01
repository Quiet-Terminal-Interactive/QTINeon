"""NeonConfig defaults and validation; the same table is checked in every implementation."""

import dataclasses

import pytest

from qti_neon import NeonConfig

INT_MAX = 2_147_483_647

DEFAULTS = {
    "buffer_size": 65535,
    "enforce_buffer_size": True,
    "relay_port": 7777,
    "relay_cleanup_interval_ms": 5000,
    "relay_client_timeout_ms": 15000,
    "relay_main_loop_sleep_ms": 1,
    "max_pending_connections": 64,
    "max_rate_limiters": 1024,
    "max_packets_per_second": 100,
    "max_clients_per_session": 32,
    "max_total_connections": 1024,
    "host_ack_timeout_ms": 2000,
    "host_max_ack_retries": 5,
    "host_session_token_timeout_ms": 300000,
    "host_graceful_shutdown_timeout_ms": 3000,
    "host_processing_loop_sleep_ms": 10,
    "host_ping_interval_ms": 5000,
    "host_session_tick_rate": 60,
    "host_session_max_packet_size": 1200,
    "client_connection_timeout_ms": 5000,
    "client_ping_interval_ms": 5000,
    "client_initial_reconnect_delay_ms": 1000,
    "client_max_reconnect_delay_ms": 30000,
    "client_max_reconnect_attempts": 6,
    "client_processing_loop_sleep_ms": 10,
    "reliable_packet_timeout_ms": 2000,
    "reliable_packet_max_retries": 5,
}

RANGES = [
    ("buffer_size", 8, 65535),
    ("relay_port", 0, 65535),
    ("relay_cleanup_interval_ms", 0, INT_MAX),
    ("relay_client_timeout_ms", 0, INT_MAX),
    ("relay_main_loop_sleep_ms", 0, INT_MAX),
    ("max_pending_connections", 1, INT_MAX),
    ("max_rate_limiters", 1, INT_MAX),
    ("max_packets_per_second", 1, INT_MAX),
    ("max_clients_per_session", 1, 253),
    ("max_total_connections", 1, INT_MAX),
    ("host_ack_timeout_ms", 0, INT_MAX),
    ("host_max_ack_retries", 0, INT_MAX),
    ("host_session_token_timeout_ms", 0, INT_MAX),
    ("host_graceful_shutdown_timeout_ms", 0, INT_MAX),
    ("host_processing_loop_sleep_ms", 0, INT_MAX),
    ("host_ping_interval_ms", 0, INT_MAX),
    ("host_session_tick_rate", 1, 32767),
    ("host_session_max_packet_size", 1, 32767),
    ("client_connection_timeout_ms", 0, INT_MAX),
    ("client_ping_interval_ms", 0, INT_MAX),
    ("client_initial_reconnect_delay_ms", 0, INT_MAX),
    ("client_max_reconnect_delay_ms", 0, INT_MAX),
    ("client_max_reconnect_attempts", 0, INT_MAX),
    ("client_processing_loop_sleep_ms", 0, INT_MAX),
    ("reliable_packet_timeout_ms", 0, INT_MAX),
    ("reliable_packet_max_retries", 0, INT_MAX),
]


def test_defaults():
    cfg = NeonConfig()
    for name, value in DEFAULTS.items():
        assert getattr(cfg, name) == value, name
    assert cfg.dtls_config is None
    assert not cfg.is_dtls_enabled


def test_exactly_the_documented_options():
    names = {f.name for f in dataclasses.fields(NeonConfig)} - {"dtls_config"}
    assert names == set(DEFAULTS)


def test_frozen():
    cfg = NeonConfig()
    with pytest.raises(dataclasses.FrozenInstanceError):
        cfg.relay_port = 1234  # type: ignore[misc]


def test_unknown_option_rejected():
    with pytest.raises(TypeError):
        NeonConfig(buffer_pool_init_size=16)  # type: ignore[call-arg]


@pytest.mark.parametrize("name,minimum,maximum", RANGES)
def test_bounds(name, minimum, maximum):
    assert getattr(NeonConfig(**{name: minimum}), name) == minimum
    assert getattr(NeonConfig(**{name: maximum}), name) == maximum
    with pytest.raises(ValueError):
        NeonConfig(**{name: minimum - 1})
    with pytest.raises(ValueError):
        NeonConfig(**{name: maximum + 1})


@pytest.mark.parametrize("name", [r[0] for r in RANGES])
def test_rejects_non_integers(name):
    with pytest.raises(TypeError):
        NeonConfig(**{name: 1.5})
    with pytest.raises(TypeError):
        NeonConfig(**{name: True})


def test_enforce_buffer_size_must_be_bool():
    with pytest.raises(TypeError):
        NeonConfig(enforce_buffer_size=1)  # type: ignore[arg-type]
