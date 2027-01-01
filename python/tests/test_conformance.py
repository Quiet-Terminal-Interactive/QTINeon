from __future__ import annotations

import json
from pathlib import Path

import pytest

from qti_neon import (
    Ack,
    ConnectAccept,
    ConnectDeny,
    ConnectRequest,
    DisconnectNotice,
    GamePacket,
    HostRegister,
    NeonPacket,
    PacketHeader,
    PacketTypeEntry,
    PacketTypeRegistry,
    Ping,
    Pong,
    ReconnectRequest,
    SessionConfig,
)

_VECTORS = json.loads(
    (Path(__file__).resolve().parents[2] / "conformance" / "vectors.json").read_text(encoding="utf-8")
)


def _payload(p: dict):
    t = p["type"]
    if t == "connect_request":
        return ConnectRequest(p["client_version"], p["name"], p["session_id"], p["game_id"])
    if t == "connect_accept":
        return ConnectAccept(p["client_id"], p["session_id"], int(p["token"]))
    if t == "connect_deny":
        return ConnectDeny(p["reason"])
    if t == "session_config":
        return SessionConfig(p["version"], p["tick_rate"], p["max_packet_size"])
    if t == "packet_type_registry":
        return PacketTypeRegistry(
            tuple(PacketTypeEntry(e["packet_id"], e["name"], e["description"]) for e in p["entries"])
        )
    if t == "host_register":
        return HostRegister(p["session_id"], int(p["host_token"]))
    if t == "ping":
        return Ping(int(p["timestamp"]))
    if t == "pong":
        return Pong(int(p["original_timestamp"]))
    if t == "disconnect_notice":
        return DisconnectNotice()
    if t == "ack":
        return Ack(tuple(p["sequences"]))
    if t == "reconnect_request":
        return ReconnectRequest(int(p["token"]), p["session_id"], p["previous_client_id"])
    if t == "game_packet":
        return GamePacket(bytes.fromhex(p["payload"]))
    raise AssertionError(f"unknown payload type {t}")


@pytest.mark.parametrize("vector", _VECTORS["valid"], ids=lambda v: v["name"])
def test_valid_vector(vector):
    data = bytes.fromhex(vector["bytes"])
    h = vector["header"]
    expected = _payload(vector["payload"])

    packet = NeonPacket.from_bytes(data)
    assert packet.header.packet_type == h["packet_type"]
    assert packet.header.sequence == h["sequence"]
    assert packet.header.client_id == h["client_id"]
    assert packet.header.destination_id == h["destination_id"]
    assert packet.payload == expected

    built = NeonPacket(
        PacketHeader.create(h["packet_type"], h["sequence"], h["client_id"], h["destination_id"]), expected
    )
    assert built.to_bytes() == data


@pytest.mark.parametrize("vector", _VECTORS["invalid"], ids=lambda v: v["name"])
def test_invalid_vector(vector):
    with pytest.raises(ValueError):
        NeonPacket.from_bytes(bytes.fromhex(vector["bytes"]))
