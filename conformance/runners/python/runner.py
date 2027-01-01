from __future__ import annotations

import re
import sys
import threading
import time

from qti_neon import DtlsConfig, GamePacketRegistry, NeonClient, NeonConfig, NeonHost, NeonRelay, State

_lock = threading.Lock()


def emit(line: str) -> None:
    with _lock:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()


def hx(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return data.hex() if data else "-"


def unhex(s: str) -> bytes:
    return b"" if s == "-" else bytes.fromhex(s)


def dtls(spec: str) -> DtlsConfig:
    p = spec.split(":")
    if p[0] == "server":
        return DtlsConfig.from_key_store(p[1], p[2])
    if p[0] == "trust":
        return DtlsConfig.with_trust_store(p[1])
    if p[0] == "insecure":
        return DtlsConfig.insecure_trust_all()
    raise ValueError(spec)


def config(args: list[str]) -> NeonConfig:
    kwargs: dict[str, object] = {}
    for arg in args:
        key, value = arg.split("=", 1)
        if key == "dtls":
            kwargs["dtls_config"] = dtls(value)
            continue
        snake = re.sub(r"([A-Z])", lambda m: "_" + m.group(1).lower(), key)
        kwargs[snake] = value == "true" if value in ("true", "false") else int(value)
    return NeonConfig(**kwargs)


def commands(handler) -> None:
    for raw in sys.stdin:
        line = raw.split()
        if not line:
            continue
        if line[0] == "quit":
            break
        try:
            reply = handler(line)
        except Exception:
            reply = "ERROR"
        emit(reply)


def background(target) -> threading.Thread:
    t = threading.Thread(target=target, daemon=True)
    t.start()
    return t


def relay(args: list[str]) -> None:
    r = NeonRelay("127.0.0.1", config(args))
    background(r.start_and_run)
    while r.state in (State.CREATED, State.STARTING):
        time.sleep(0.005)
    if not r.is_running:
        emit("START_FAILED")
        return
    emit(f"READY {r.local_address()[1]}")

    def handle(line: list[str]) -> str:
        if line[0] == "state":
            return f"STATE {r.state.name}"
        if line[0] == "stop":
            r.stop()
            return "STOPPED"
        return "ERROR"

    commands(handle)


def host(args: list[str]) -> None:
    try:
        h = NeonHost(int(args[0]), args[1], config(args[2:]))
    except Exception:
        emit("START_FAILED")
        return
    registry = GamePacketRegistry()
    registry.register(0x10, "POSITION", "Player position")
    h.set_game_packet_registry(registry)
    h.set_client_connect_callback(lambda cid, name, sid: emit(f"CONNECT {cid} {sid} {hx(name)}"))
    h.set_client_deny_callback(lambda name, reason: emit(f"DENY {hx(name)} {hx(reason)}"))
    h.set_client_disconnect_callback(lambda cid: emit(f"DISCONNECT {cid}"))
    h.set_ping_received_callback(lambda cid: emit(f"PING {cid}"))
    h.set_unhandled_packet_callback(lambda t, s, p, seq: emit(f"PACKET {t} {s} {seq} {hx(p)}"))
    h.set_delivery_failed_callback(lambda seq: emit(f"FAILED {seq}"))
    background(h.start_and_run)
    while h.state in (State.CREATED, State.STARTING):
        time.sleep(0.005)
    if not h.is_running:
        emit("START_FAILED")
        return
    emit(f"READY {h.local_address()[1]}")

    def handle(line: list[str]) -> str:
        cmd = line[0]
        if cmd == "send":
            return f"SENT {h.send_packet(unhex(line[3]), int(line[1]), int(line[2]))}"
        if cmd == "reliable":
            return f"SENT {h.send_reliable_packet(unhex(line[3]), int(line[1]), int(line[2]))}"
        if cmd == "ack":
            return f"ACKED {int(h.acknowledge_packet(int(line[1]), int(line[2])))}"
        if cmd == "clients":
            items = [f"{cid}:{hx(name)}" for cid, name in h.connected_clients().items()]
            return "CLIENTS " + (",".join(items) or "-")
        if cmd == "state":
            return f"STATE {h.state.name}"
        if cmd == "stop":
            h.stop()
            return "STOPPED"
        return "ERROR"

    commands(handle)


def client(args: list[str]) -> None:
    try:
        c = NeonClient(unhex(args[0]).decode("utf-8"), config(args[3:]))
    except Exception:
        emit("START_FAILED")
        return
    c.set_pong_callback(lambda p: emit(f"PONG {p.original_timestamp}"))
    c.set_session_config_callback(lambda sc: emit(f"CONFIG {sc.version} {sc.tick_rate} {sc.max_packet_size}"))
    c.set_packet_type_registry_callback(
        lambda r: emit(
            "REGISTRY " + (",".join(f"{e.packet_id}:{hx(e.name)}:{hx(e.description)}" for e in r.entries) or "-")
        )
    )
    c.set_unhandled_packet_callback(lambda t, s, p, seq: emit(f"PACKET {t} {s} {seq} {hx(p)}"))
    c.set_disconnect_callback(lambda cid: emit(f"DISCONNECT {cid}"))
    c.set_delivery_failed_callback(lambda seq: emit(f"FAILED {seq}"))
    if not c.connect(int(args[1]), args[2]):
        emit("START_FAILED")
        return
    def drive() -> None:
        while True:
            if c.is_running:
                try:
                    c.process_packets()
                except Exception:
                    pass
            time.sleep(0.005)

    background(drive)
    emit(f"READY {c.client_id}")

    def handle(line: list[str]) -> str:
        cmd = line[0]
        if cmd == "send":
            return f"SENT {c.send_packet(unhex(line[3]), int(line[1]), int(line[2]))}"
        if cmd == "reliable":
            return f"SENT {c.send_reliable_packet(unhex(line[3]), int(line[1]), int(line[2]))}"
        if cmd == "ack":
            return f"ACKED {int(c.acknowledge_packet(int(line[1]), int(line[2])))}"
        if cmd == "reconnect":
            if c.reconnect(int(line[1])):
                return f"RECONNECTED {c.client_id}"
            return "RECONNECT_FAILED"
        if cmd == "state":
            return f"STATE {c.state.name}"
        if cmd == "stop":
            c.stop()
            return "STOPPED"
        return "ERROR"

    commands(handle)


if __name__ == "__main__":
    mode, rest = sys.argv[1], sys.argv[2:]
    {"relay": relay, "host": host, "client": client}[mode](rest)
