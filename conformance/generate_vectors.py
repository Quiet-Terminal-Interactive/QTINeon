#!/usr/bin/env python3
import json
import os
import struct

MAGIC = b"\x45\x4e"


def header(ptype: int, seq: int, sender: int, dest: int, version: int = 1) -> bytes:
    return MAGIC + struct.pack("<BBHBB", version, ptype, seq, sender, dest)


def utf8(s: str) -> bytes:
    return s.encode("utf-8")


def connect_request(version: int, name: bytes, sid: int, gid: int) -> bytes:
    return struct.pack("<BH", version, len(name)) + name + struct.pack("<ii", sid, gid)


def connect_deny(reason: bytes) -> bytes:
    return struct.pack("<H", len(reason)) + reason


def registry_entry(pid: int, name: bytes, desc: bytes) -> bytes:
    return bytes([pid, len(name)]) + name + bytes([len(desc)]) + desc


def registry(entries: list[bytes]) -> bytes:
    return struct.pack("<H", len(entries)) + b"".join(entries)


def ack(seqs: list[int]) -> bytes:
    return struct.pack(f"<H{len(seqs)}H", len(seqs), *seqs)


def hdr_fields(ptype: int, seq: int, sender: int, dest: int) -> dict:
    return {"packet_type": ptype, "sequence": seq, "client_id": sender, "destination_id": dest}


VALID = [
    {
        "name": "connect_request",
        "header": hdr_fields(0x01, 0, 0, 1),
        "payload": {"type": "connect_request", "client_version": 1, "name": "player1",
                    "session_id": 42, "game_id": 0},
        "bytes": header(0x01, 0, 0, 1) + connect_request(1, utf8("player1"), 42, 0),
    },
    {
        "name": "connect_request_unicode_name_negative_ids",
        "header": hdr_fields(0x01, 65535, 0, 1),
        "payload": {"type": "connect_request", "client_version": 1, "name": "Zoë 🎮",
                    "session_id": -7, "game_id": -2147483648},
        "bytes": header(0x01, 65535, 0, 1) + connect_request(1, utf8("Zoë 🎮"), -7, -2147483648),
    },
    {
        "name": "connect_request_max_name",
        "header": hdr_fields(0x01, 3, 0, 1),
        "payload": {"type": "connect_request", "client_version": 1, "name": "n" * 64,
                    "session_id": 2147483647, "game_id": 9},
        "bytes": header(0x01, 3, 0, 1) + connect_request(1, b"n" * 64, 2147483647, 9),
    },
    {
        "name": "connect_accept",
        "header": hdr_fields(0x02, 7, 1, 2),
        "payload": {"type": "connect_accept", "client_id": 2, "session_id": 42,
                    "token": "18446744073709551615"},
        "bytes": header(0x02, 7, 1, 2) + struct.pack("<BiQ", 2, 42, 18446744073709551615),
    },
    {
        "name": "connect_accept_host_ack",
        "header": hdr_fields(0x02, 0, 0, 1),
        "payload": {"type": "connect_accept", "client_id": 1, "session_id": 1,
                    "token": "81985529216486895"},
        "bytes": header(0x02, 0, 0, 1) + struct.pack("<BiQ", 1, 1, 0x0123456789ABCDEF),
    },
    {
        "name": "connect_deny",
        "header": hdr_fields(0x03, 0, 0, 0),
        "payload": {"type": "connect_deny", "reason": "Session full"},
        "bytes": header(0x03, 0, 0, 0) + connect_deny(utf8("Session full")),
    },
    {
        "name": "connect_deny_max_reason",
        "header": hdr_fields(0x03, 9, 1, 0),
        "payload": {"type": "connect_deny", "reason": "r" * 256},
        "bytes": header(0x03, 9, 1, 0) + connect_deny(b"r" * 256),
    },
    {
        "name": "session_config",
        "header": hdr_fields(0x04, 1, 1, 2),
        "payload": {"type": "session_config", "version": 1, "tick_rate": 60, "max_packet_size": 1200},
        "bytes": header(0x04, 1, 1, 2) + struct.pack("<Bhh", 1, 60, 1200),
    },
    {
        "name": "packet_type_registry_empty",
        "header": hdr_fields(0x05, 2, 1, 2),
        "payload": {"type": "packet_type_registry", "entries": []},
        "bytes": header(0x05, 2, 1, 2) + registry([]),
    },
    {
        "name": "packet_type_registry",
        "header": hdr_fields(0x05, 2, 1, 3),
        "payload": {"type": "packet_type_registry", "entries": [
            {"packet_id": 16, "name": "POSITION", "description": "Player position update"},
            {"packet_id": 255, "name": "", "description": ""},
            {"packet_id": 17, "name": "p" * 64, "description": "d" * 255},
        ]},
        "bytes": header(0x05, 2, 1, 3) + registry([
            registry_entry(16, b"POSITION", b"Player position update"),
            registry_entry(255, b"", b""),
            registry_entry(17, b"p" * 64, b"d" * 255),
        ]),
    },
    {
        "name": "host_register",
        "header": hdr_fields(0x06, 0, 1, 0),
        "payload": {"type": "host_register", "session_id": 42, "host_token": "9223372036854775808"},
        "bytes": header(0x06, 0, 1, 0) + struct.pack("<iQ", 42, 9223372036854775808),
    },
    {
        "name": "ping",
        "header": hdr_fields(0x0B, 10, 2, 1),
        "payload": {"type": "ping", "timestamp": "1767225600000"},
        "bytes": header(0x0B, 10, 2, 1) + struct.pack("<Q", 1767225600000),
    },
    {
        "name": "pong",
        "header": hdr_fields(0x0C, 11, 1, 2),
        "payload": {"type": "pong", "original_timestamp": "1767225600000"},
        "bytes": header(0x0C, 11, 1, 2) + struct.pack("<Q", 1767225600000),
    },
    {
        "name": "disconnect_notice",
        "header": hdr_fields(0x0D, 12, 2, 0),
        "payload": {"type": "disconnect_notice"},
        "bytes": header(0x0D, 12, 2, 0),
    },
    {
        "name": "ack",
        "header": hdr_fields(0x0E, 13, 2, 1),
        "payload": {"type": "ack", "sequences": [0, 1, 32767, 32768, 65535]},
        "bytes": header(0x0E, 13, 2, 1) + ack([0, 1, 32767, 32768, 65535]),
    },
    {
        "name": "ack_empty",
        "header": hdr_fields(0x0E, 14, 2, 1),
        "payload": {"type": "ack", "sequences": []},
        "bytes": header(0x0E, 14, 2, 1) + ack([]),
    },
    {
        "name": "reconnect_request",
        "header": hdr_fields(0x0F, 15, 2, 1),
        "payload": {"type": "reconnect_request", "token": "1311768467294899695", "session_id": 42,
                    "previous_client_id": 2},
        "bytes": header(0x0F, 15, 2, 1) + struct.pack("<QiB", 0x1234567890ABCDEF, 42, 2),
    },
    {
        "name": "game_packet",
        "header": hdr_fields(0x10, 100, 2, 0),
        "payload": {"type": "game_packet", "payload": "01020304ff"},
        "bytes": header(0x10, 100, 2, 0) + bytes([1, 2, 3, 4, 255]),
    },
    {
        "name": "game_packet_empty_type_ff",
        "header": hdr_fields(0xFF, 101, 1, 3),
        "payload": {"type": "game_packet", "payload": ""},
        "bytes": header(0xFF, 101, 1, 3),
    },
]

_CR = connect_request(1, b"ok", 1, 0)

INVALID = [
    {"name": "empty", "bytes": b""},
    {"name": "short_header", "bytes": header(0x10, 0, 0, 0)[:7]},
    {"name": "bad_magic", "bytes": b"\x4e\x45" + header(0x10, 0, 0, 0)[2:]},
    {"name": "bad_version", "bytes": header(0x10, 0, 0, 0, version=2)},
    {"name": "version_zero", "bytes": header(0x0B, 0, 0, 1, version=0) + struct.pack("<Q", 1)},
    {"name": "type_zero", "bytes": header(0x00, 0, 0, 0)},
    {"name": "type_reserved_07", "bytes": header(0x07, 0, 0, 0)},
    {"name": "type_reserved_0a", "bytes": header(0x0A, 0, 0, 0)},
    {"name": "connect_request_empty_name", "bytes": header(0x01, 0, 0, 1) + connect_request(1, b"", 1, 0)},
    {"name": "connect_request_name_too_long",
     "bytes": header(0x01, 0, 0, 1) + connect_request(1, b"n" * 65, 1, 0)},
    {"name": "connect_request_truncated", "bytes": header(0x01, 0, 0, 1) + _CR[:-1]},
    {"name": "connect_request_invalid_utf8",
     "bytes": header(0x01, 0, 0, 1) + connect_request(1, b"\xff\xfe", 1, 0)},
    {"name": "connect_accept_truncated", "bytes": header(0x02, 0, 1, 2) + struct.pack("<BiQ", 2, 1, 1)[:12]},
    {"name": "connect_deny_empty_reason", "bytes": header(0x03, 0, 0, 0) + connect_deny(b"")},
    {"name": "connect_deny_reason_too_long", "bytes": header(0x03, 0, 0, 0) + connect_deny(b"r" * 257)},
    {"name": "connect_deny_truncated", "bytes": header(0x03, 0, 0, 0) + connect_deny(b"abc")[:-1]},
    {"name": "connect_deny_invalid_utf8", "bytes": header(0x03, 0, 0, 0) + connect_deny(b"\xc3")},
    {"name": "session_config_truncated", "bytes": header(0x04, 0, 1, 2) + struct.pack("<Bhh", 1, 60, 1200)[:4]},
    {"name": "registry_truncated_count", "bytes": header(0x05, 0, 1, 2) + b"\x01"},
    {"name": "registry_too_many_entries",
     "bytes": header(0x05, 0, 1, 2) + registry([registry_entry(16, b"a", b"")] * 101)},
    {"name": "registry_entry_name_too_long",
     "bytes": header(0x05, 0, 1, 2) + registry([registry_entry(16, b"n" * 65, b"")])},
    {"name": "registry_entry_truncated",
     "bytes": header(0x05, 0, 1, 2) + registry([registry_entry(16, b"abc", b"de")])[:-1]},
    {"name": "registry_missing_entry",
     "bytes": header(0x05, 0, 1, 2) + struct.pack("<H", 2) + registry_entry(16, b"a", b"")},
    {"name": "registry_invalid_utf8",
     "bytes": header(0x05, 0, 1, 2) + registry([registry_entry(16, b"\x80", b"")])},
    {"name": "host_register_truncated", "bytes": header(0x06, 0, 1, 0) + struct.pack("<iQ", 1, 1)[:11]},
    {"name": "ping_truncated", "bytes": header(0x0B, 0, 2, 1) + b"\x00" * 7},
    {"name": "pong_truncated", "bytes": header(0x0C, 0, 1, 2) + b"\x00" * 7},
    {"name": "ack_truncated_count", "bytes": header(0x0E, 0, 2, 1) + b"\x01"},
    {"name": "ack_too_many", "bytes": header(0x0E, 0, 2, 1) + ack([1] * 101)},
    {"name": "ack_truncated", "bytes": header(0x0E, 0, 2, 1) + ack([1, 2])[:-1]},
    {"name": "reconnect_request_truncated",
     "bytes": header(0x0F, 0, 2, 1) + struct.pack("<QiB", 1, 1, 2)[:12]},
]


def main() -> None:
    out = {
        "description": "QTI Neon wire-format conformance vectors. Generated by generate_vectors.py; do not edit.",
        "protocol_version": 1,
        "valid": [dict(v, bytes=v["bytes"].hex()) for v in VALID],
        "invalid": [dict(v, bytes=v["bytes"].hex()) for v in INVALID],
    }
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vectors.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
        f.write("\n")
    print(f"wrote {len(VALID)} valid and {len(INVALID)} invalid vectors to {path}")


if __name__ == "__main__":
    main()
