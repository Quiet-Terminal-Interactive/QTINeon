#!/usr/bin/env python3
"""Drive every Neon implementation through the same relay, host and client scenarios over raw UDP, then run every relay against every host with a client from each implementation."""

from __future__ import annotations

import argparse
import os
import queue
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNNERS = ROOT / "conformance" / "runners"
LANGS = ["java", "python", "ts", "go", "godot"]

CONNECT_REQUEST, CONNECT_ACCEPT, CONNECT_DENY, SESSION_CONFIG = 0x01, 0x02, 0x03, 0x04
PACKET_TYPE_REGISTRY, HOST_REGISTER = 0x05, 0x06
PING, PONG, DISCONNECT_NOTICE, ACK, RECONNECT_REQUEST = 0x0B, 0x0C, 0x0D, 0x0E, 0x0F


@dataclass
class Packet:
    type: int
    seq: int
    sender: int
    dest: int
    payload: dict = field(default_factory=dict)
    raw: bytes = b""


def _s(b: bytes) -> bytes:
    return struct.pack("<H", len(b)) + b


def encode(ptype: int, seq: int, sender: int, dest: int, **p) -> bytes:
    h = struct.pack("<HBBHBB", 0x4E45, 1, ptype, seq & 0xFFFF, sender, dest)
    if ptype == CONNECT_REQUEST:
        body = struct.pack("<B", p.get("version", 1)) + _s(p["name"].encode()) + struct.pack(
            "<ii", p["session_id"], p.get("game_id", 0))
    elif ptype == CONNECT_ACCEPT:
        body = struct.pack("<BiQ", p["client_id"], p["session_id"], p["token"])
    elif ptype == CONNECT_DENY:
        body = _s(p["reason"].encode())
    elif ptype == SESSION_CONFIG:
        body = struct.pack("<Bhh", p.get("version", 1), p["tick_rate"], p["max_packet_size"])
    elif ptype == PACKET_TYPE_REGISTRY:
        body = struct.pack("<H", len(p["entries"]))
        for pid, name, desc in p["entries"]:
            body += bytes([pid, len(name.encode())]) + name.encode() + bytes([len(desc.encode())]) + desc.encode()
    elif ptype == HOST_REGISTER:
        body = struct.pack("<iQ", p["session_id"], p["token"])
    elif ptype in (PING, PONG):
        body = struct.pack("<Q", p["timestamp"])
    elif ptype == DISCONNECT_NOTICE:
        body = b""
    elif ptype == ACK:
        body = struct.pack("<H", len(p["sequences"])) + b"".join(struct.pack("<H", s) for s in p["sequences"])
    elif ptype == RECONNECT_REQUEST:
        body = struct.pack("<QiB", p["token"], p["session_id"], p["client_id"])
    else:
        body = p.get("data", b"")
    return h + body


def decode(data: bytes) -> Packet | None:
    if len(data) < 8:
        return None
    magic, ver, ptype, seq, sender, dest = struct.unpack_from("<HBBHBB", data)
    if magic != 0x4E45 or ver != 1:
        return None
    b = data[8:]
    p: dict = {}
    try:
        if ptype == CONNECT_REQUEST:
            n = struct.unpack_from("<H", b, 1)[0]
            p = {"version": b[0], "name": b[3:3 + n].decode(), "session_id": struct.unpack_from("<i", b, 3 + n)[0],
                 "game_id": struct.unpack_from("<i", b, 7 + n)[0]}
        elif ptype == CONNECT_ACCEPT:
            cid, sid, tok = struct.unpack_from("<BiQ", b)
            p = {"client_id": cid, "session_id": sid, "token": tok}
        elif ptype == CONNECT_DENY:
            n = struct.unpack_from("<H", b)[0]
            p = {"reason": b[2:2 + n].decode()}
        elif ptype == SESSION_CONFIG:
            v, t, m = struct.unpack_from("<Bhh", b)
            p = {"version": v, "tick_rate": t, "max_packet_size": m}
        elif ptype == PACKET_TYPE_REGISTRY:
            count, off, entries = struct.unpack_from("<H", b)[0], 2, []
            for _ in range(count):
                pid, nl = b[off], b[off + 1]
                name = b[off + 2:off + 2 + nl].decode()
                off += 2 + nl
                dl = b[off]
                entries.append((pid, name, b[off + 1:off + 1 + dl].decode()))
                off += 1 + dl
            p = {"entries": entries}
        elif ptype == HOST_REGISTER:
            sid, tok = struct.unpack_from("<iQ", b)
            p = {"session_id": sid, "token": tok}
        elif ptype in (PING, PONG):
            p = {"timestamp": struct.unpack_from("<Q", b)[0]}
        elif ptype == ACK:
            n = struct.unpack_from("<H", b)[0]
            p = {"sequences": list(struct.unpack_from(f"<{n}H", b, 2))}
        elif ptype == RECONNECT_REQUEST:
            tok, sid, cid = struct.unpack_from("<QiB", b)
            p = {"token": tok, "session_id": sid, "client_id": cid}
        elif ptype >= 0x10:
            p = {"data": bytes(b)}
    except (struct.error, IndexError, UnicodeDecodeError):
        return None
    return Packet(ptype, seq, sender, dest, p, bytes(data))


class Peer:
    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.addr = self.sock.getsockname()
        self.last_from: tuple[str, int] | None = None

    def send(self, to, data: bytes) -> None:
        self.sock.sendto(data, to)

    def recv(self, timeout: float = 2.0, want=None) -> Packet | None:
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            self.sock.settimeout(remaining)
            try:
                data, src = self.sock.recvfrom(70000)
            except (socket.timeout, BlockingIOError):
                return None
            pkt = decode(data)
            if pkt is None:
                continue
            self.last_from = src
            if want is None or want(pkt):
                return pkt

    def drain(self, duration: float = 0.2) -> list[Packet]:
        out = []
        deadline = time.monotonic() + duration
        while (remaining := deadline - time.monotonic()) > 0:
            p = self.recv(remaining)
            if p is None:
                break
            out.append(p)
        return out

    def close(self) -> None:
        self.sock.close()


def of_type(*types):
    return lambda p: p.type in types


class Runner:
    def __init__(self, argv: list[str], env: dict | None = None, cwd: Path = ROOT) -> None:
        self.proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     text=True, bufsize=1, env=env, cwd=cwd)
        self.lines: queue.Queue[str] = queue.Queue()
        self.events: list[str] = []
        threading.Thread(target=self._pump, daemon=True).start()

    def _pump(self) -> None:
        for line in self.proc.stdout:  # type: ignore[union-attr]
            self.lines.put(line.strip())
        self.lines.put("<EOF>")

    def next(self, timeout: float = 5.0) -> str | None:
        try:
            line = self.lines.get(timeout=timeout)
        except queue.Empty:
            return None
        if line != "<EOF>":
            self.events.append(line)
        return line

    def expect(self, prefix: str, timeout: float = 5.0) -> str | None:
        deadline = time.monotonic() + timeout
        for e in self.events:
            if e.startswith(prefix) and e not in self._taken:
                self._taken.append(e)
                return e
        while (remaining := deadline - time.monotonic()) > 0:
            line = self.next(remaining)
            if line is None or line == "<EOF>":
                return None
            if line.startswith(prefix):
                self._taken.append(line)
                return line
        return None

    @property
    def _taken(self) -> list[str]:
        if not hasattr(self, "_taken_list"):
            self._taken_list: list[str] = []
        return self._taken_list

    def has(self, prefix: str, timeout: float = 0.5) -> bool:
        return self.expect(prefix, timeout) is not None

    def cmd(self, text: str, timeout: float = 15.0) -> str | None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(text + "\n")
        self.proc.stdin.flush()
        replies = ("SENT", "ERROR", "ACKED", "CLIENTS", "STATE", "STOPPED", "RECONNECTED", "RECONNECT_FAILED")
        deadline = time.monotonic() + timeout
        while (remaining := deadline - time.monotonic()) > 0:
            line = self.next(remaining)
            if line is None or line == "<EOF>":
                return None
            if line.split(" ")[0] in replies:
                self._taken.append(line)
                return line
        return None

    def close(self) -> None:
        try:
            if self.proc.poll() is None and self.proc.stdin:
                self.proc.stdin.write("quit\n")
                self.proc.stdin.flush()
                self.proc.wait(3)
        except Exception:
            pass
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait()
        try:
            if self.proc.stdin:
                self.proc.stdin.close()
        except OSError:
            pass


class Launcher:
    def __init__(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="neon-behaviour-"))
        self.godot = os.environ.get("GODOT", "godot")
        self.built: set[str] = set()

    def build(self, lang: str) -> None:
        if lang in self.built:
            return
        if lang == "java":
            classes = ROOT / "java" / "target" / "classes"
            if not classes.is_dir():
                raise SystemExit("java/target/classes missing: run mvn -q -f java/pom.xml compile")
            subprocess.run(["javac", "-cp", str(classes), "-d", str(self.tmp / "java"),
                            str(RUNNERS / "java" / "Runner.java")], check=True)
        elif lang == "go":
            env = dict(os.environ, GOFLAGS="-mod=mod")
            subprocess.run(["go", "build", "-o", str(self.tmp / "go-runner"), "."], check=True,
                           cwd=RUNNERS / "go", env=env)
        elif lang == "ts":
            if not (ROOT / "js-ts" / "dist" / "index.js").is_file():
                raise SystemExit("js-ts/dist missing: run npm --prefix js-ts run build")
        elif lang == "godot":
            if shutil.which(self.godot) is None and not Path(self.godot).is_file():
                raise SystemExit(f"Godot not found ({self.godot}); set GODOT")
        self.built.add(lang)

    def argv(self, lang: str, args: list[str]) -> list[str]:
        self.build(lang)
        if lang == "java":
            cp = os.pathsep.join([str(self.tmp / "java"), str(ROOT / "java" / "target" / "classes")])
            return ["java", "-cp", cp, "Runner", *args]
        if lang == "python":
            python = os.environ.get("NEON_PYTHON", sys.executable)
            return [python, str(RUNNERS / "python" / "runner.py"), *args]
        if lang == "ts":
            return ["node", str(RUNNERS / "ts" / "runner.js"), *args]
        if lang == "go":
            return [str(self.tmp / "go-runner"), *args]
        return [self.godot, "--headless", "--path", str(ROOT / "godot"), "-s", "res://tests/behaviour_runner.gd",
                "--", *args]

    def start(self, lang: str, args: list[str]) -> Runner:
        env = dict(os.environ, PYTHONPATH=str(ROOT / "python" / "src"))
        return Runner(self.argv(lang, args), env=env)

    def relay(self, lang: str, **cfg) -> tuple[Runner, tuple[str, int]]:
        r = self.start(lang, ["relay", *_cfg({"relayPort": 0, **cfg})])
        ready = r.expect("READY", 30)
        if ready is None:
            r.close()
            raise Failure(f"{lang} relay did not start")
        return r, ("127.0.0.1", int(ready.split()[1]))

    def host(self, lang: str, sid: int, relay: tuple[str, int], **cfg) -> Runner:
        return self.start(lang, ["host", str(sid), f"{relay[0]}:{relay[1]}", *_cfg(cfg)])

    def client(self, lang: str, name: str, sid: int, relay: tuple[str, int], **cfg) -> Runner:
        return self.start(lang, ["client", hx(name), str(sid), f"{relay[0]}:{relay[1]}", *_cfg(cfg)])


def _cfg(cfg: dict) -> list[str]:
    return [f"{k}={str(v).lower() if isinstance(v, bool) else v}" for k, v in cfg.items()]


def hx(s: str | bytes) -> str:
    b = s.encode() if isinstance(s, str) else s
    return b.hex() if b else "-"


class Failure(Exception):
    pass


class Check:
    def __init__(self) -> None:
        self.failures: list[str] = []

    def __call__(self, cond: bool, what: str) -> bool:
        if not cond:
            self.failures.append(what)
        return cond

    def eq(self, got, want, what: str) -> bool:
        return self(got == want, f"{what}: got {got!r}, want {want!r}")

    def header(self, p: Packet | None, ptype: int, sender: int, dest: int, what: str, seq: int | None = None) -> bool:
        if not self(p is not None, f"{what}: no packet"):
            return False
        assert p is not None
        want = (ptype, sender, dest) if seq is None else (ptype, seq, sender, dest)
        got = (p.type, p.sender, p.dest) if seq is None else (p.type, p.seq, p.sender, p.dest)
        return self.eq(got, want, f"{what} header (type, {'seq, ' if seq is not None else ''}sender, dest)")

FAST_RELAY = {"relayCleanupIntervalMs": 50}


def _register(c: Check, host: Peer, relay, sid: int, token: int = 0x1122334455667788) -> None:
    host.send(relay, encode(HOST_REGISTER, 3, 1, 0, session_id=sid, token=token))
    p = host.recv(2, of_type(CONNECT_ACCEPT))
    if c.header(p, CONNECT_ACCEPT, 0, 1, "register accept", seq=0):
        c.eq(p.payload, {"client_id": 1, "session_id": sid, "token": token}, "register accept payload")


def _join(c: Check, host: Peer, client: Peer, relay, sid: int, cid: int, name: str = "p") -> None:
    client.send(relay, encode(CONNECT_REQUEST, 11, 0, 1, name=name, session_id=sid))
    req = host.recv(2, of_type(CONNECT_REQUEST))
    c.header(req, CONNECT_REQUEST, 0, 1, f"forwarded connect of {name}", seq=11)
    host.send(relay, encode(CONNECT_ACCEPT, 21, 1, 0, client_id=cid, session_id=sid, token=cid * 1000))
    acc = client.recv(2, of_type(CONNECT_ACCEPT))
    if c.header(acc, CONNECT_ACCEPT, 1, cid, f"forwarded accept of {name}", seq=21):
        c.eq(acc.payload["client_id"], cid, "accept client id")


def relay_routing(L: Launcher, lang: str, c: Check) -> None:
    relay, addr = L.relay(lang, **FAST_RELAY)
    host, a, b, other = Peer(), Peer(), Peer(), Peer()
    try:
        host.send(addr, encode(HOST_REGISTER, 0, 1, 0, session_id=0, token=1))
        c(host.recv(0.4) is None, "HOST_REGISTER with session 0 must be ignored")
        _register(c, host, addr, 7)
        _register(c, host, addr, 7)
        other.send(addr, encode(HOST_REGISTER, 0, 1, 0, session_id=7, token=2))
        d = other.recv(2)
        if c.header(d, CONNECT_DENY, 0, 0, "duplicate session deny", seq=0):
            c.eq(d.payload["reason"], "Session already exists", "duplicate session reason")

        a.send(addr, encode(CONNECT_REQUEST, 1, 0, 1, name="a", session_id=99))
        d = a.recv(2)
        if c.header(d, CONNECT_DENY, 0, 0, "unknown session deny", seq=0):
            c.eq(d.payload["reason"], "Session not found", "unknown session reason")

        raw_req = encode(CONNECT_REQUEST, 11, 0, 1, name="alice", session_id=7)
        a.send(addr, raw_req)
        fwd = host.recv(2, of_type(CONNECT_REQUEST))
        if c(fwd is not None, "connect request not forwarded"):
            c.eq(fwd.raw, raw_req, "forwarded CONNECT_REQUEST bytes")
        a.send(addr, raw_req)
        c(host.recv(0.3, of_type(CONNECT_REQUEST)) is None, "duplicate pending CONNECT_REQUEST must be ignored")
        host.send(addr, encode(CONNECT_REQUEST, 1, 1, 1, name="h", session_id=7))
        c(host.recv(0.3, of_type(CONNECT_REQUEST, CONNECT_DENY)) is None,
          "CONNECT_REQUEST from the host's address must be ignored")
        host.send(addr, encode(CONNECT_ACCEPT, 21, 1, 0, client_id=2, session_id=7, token=5))
        acc = a.recv(2)
        c.header(acc, CONNECT_ACCEPT, 1, 2, "forwarded accept", seq=21)
        _join(c, host, b, addr, 7, 3, "bob")

        game = encode(0x10, 40, 2, 0, data=b"\x01\x02")
        a.send(addr, game)
        got_h, got_b = host.recv(1, of_type(0x10)), b.recv(1, of_type(0x10))
        c(got_h is not None and got_h.raw == game, "broadcast from client must reach host unchanged")
        c(got_b is not None and got_b.raw == game, "broadcast from client must reach other clients")
        c(a.recv(0.2, of_type(0x10)) is None, "broadcast must not echo to its sender")

        a.send(addr, encode(0x10, 41, 3, 0, data=b"x"))
        c(host.recv(0.3, of_type(0x10)) is None, "packet with spoofed sender ID must be dropped")
        a.send(addr, encode(SESSION_CONFIG, 42, 2, 3, tick_rate=1, max_packet_size=1))
        c(b.recv(0.3, of_type(SESSION_CONFIG)) is None, "SESSION_CONFIG from a client must be dropped")
        a.send(addr, encode(PING, 43, 2, 0, timestamp=123456789))
        pong = a.recv(1, of_type(PONG))
        if c.header(pong, PONG, 0, 2, "relay keepalive PONG", seq=0):
            c.eq(pong.payload["timestamp"], 123456789, "relay PONG timestamp")
        c(host.recv(0.2, of_type(PING)) is None, "PING to dest 0 must not be forwarded")
        a.send(addr, encode(PING, 44, 2, 1, timestamp=5))
        c(host.recv(1, of_type(PING)) is not None, "PING to the host must be forwarded")
        host.send(addr, encode(0x11, 45, 1, 3, data=b"to-b"))
        got = b.recv(1, of_type(0x11))
        c(got is not None and got.payload["data"] == b"to-b", "unicast host->client")
        c(a.recv(0.2, of_type(0x11)) is None, "unicast must reach only its destination")
        a.send(addr, encode(0x12, 46, 2, 9, data=b""))
        c(host.recv(0.2, of_type(0x12)) is None and b.recv(0.2, of_type(0x12)) is None,
          "packet to an unknown destination must be dropped")
        host.send(addr, encode(0x13, 47, 1, 0, data=b"all"))
        c(a.recv(1, of_type(0x13)) is not None and b.recv(1, of_type(0x13)) is not None,
          "host broadcast reaches every client")

        other.send(addr, encode(CONNECT_REQUEST, 12, 0, 1, name="carl", session_id=7))
        host.recv(1, of_type(CONNECT_REQUEST))
        host.send(addr, encode(CONNECT_DENY, 22, 1, 0, reason="Name taken"))
        d = other.recv(1, of_type(CONNECT_DENY))
        if c.header(d, CONNECT_DENY, 1, 0, "forwarded deny", seq=22):
            c.eq(d.payload["reason"], "Name taken", "forwarded deny reason")

        moved = Peer()
        moved.send(addr, encode(RECONNECT_REQUEST, 13, 2, 1, token=5, session_id=7, client_id=2))
        rr = host.recv(1, of_type(RECONNECT_REQUEST))
        c.header(rr, RECONNECT_REQUEST, 2, 1, "forwarded reconnect", seq=13)
        moved.send(addr, encode(RECONNECT_REQUEST, 14, 2, 1, token=5, session_id=7, client_id=2))
        c(host.recv(0.3, of_type(RECONNECT_REQUEST)) is None, "repeated pending reconnect must not be forwarded")
        host.send(addr, encode(CONNECT_ACCEPT, 23, 1, 0, client_id=2, session_id=7, token=6))
        acc = moved.recv(1, of_type(CONNECT_ACCEPT))
        c.header(acc, CONNECT_ACCEPT, 1, 2, "reconnect accept to new address", seq=23)
        host.send(addr, encode(0x14, 48, 1, 0, data=b""))
        c(moved.recv(1, of_type(0x14)) is not None, "rebound client gets broadcasts at its new address")
        c(a.recv(0.3, of_type(0x14)) is None, "old address of a rebound client gets nothing")
        other.send(addr, encode(RECONNECT_REQUEST, 15, 2, 1, token=5, session_id=99, client_id=2))
        d = other.recv(1, of_type(CONNECT_DENY))
        if c.header(d, CONNECT_DENY, 0, 0, "reconnect to unknown session"):
            c.eq(d.payload["reason"], "Session not found", "reconnect unknown session reason")
        moved.send(addr, encode(RECONNECT_REQUEST, 16, 2, 1, token=1, session_id=7, client_id=2))
        host.recv(1, of_type(RECONNECT_REQUEST))
        host.send(addr, encode(CONNECT_DENY, 24, 1, 2, reason="Reconnect denied"))
        d = moved.recv(1, of_type(CONNECT_DENY))
        c.header(d, CONNECT_DENY, 1, 2, "reconnect deny to requester", seq=24)

        b.send(addr, encode(DISCONNECT_NOTICE, 33, 3, 0))
        n1, n2 = host.recv(1, of_type(DISCONNECT_NOTICE)), moved.recv(1, of_type(DISCONNECT_NOTICE))
        c.header(n1, DISCONNECT_NOTICE, 3, 0, "client leave notice to host", seq=33)
        c.header(n2, DISCONNECT_NOTICE, 3, 0, "client leave notice to other client", seq=33)
        host.send(addr, encode(DISCONNECT_NOTICE, 34, 1, 0))
        n = moved.recv(1, of_type(DISCONNECT_NOTICE))
        c.header(n, DISCONNECT_NOTICE, 1, 0, "host leave notice", seq=34)
        other.send(addr, encode(CONNECT_REQUEST, 17, 0, 1, name="late", session_id=7))
        d = other.recv(1, of_type(CONNECT_DENY))
        c(d is not None and d.payload["reason"] == "Session not found", "session ends when its host leaves")

        _register(c, host, addr, 8)
        _join(c, host, a, addr, 8, 2, "x")
        _join(c, host, b, addr, 8, 3, "y")
        a.send(addr, encode(HOST_REGISTER, 0, 1, 0, session_id=9, token=9))
        acc = a.recv(1, of_type(CONNECT_ACCEPT))
        c(acc is not None and acc.payload["session_id"] == 9, "client address may register a new session")
        n = b.recv(1, of_type(DISCONNECT_NOTICE))
        c.header(n, DISCONNECT_NOTICE, 2, 0, "client turned host leaves its old session")

        for raw in (b"", b"\x45\x4e\x01", b"\x00" * 8, encode(CONNECT_REQUEST, 0, 0, 1, name="z", session_id=8)[:12]):
            other.send(addr, raw)
        _register(c, other, addr, 10)
        c(relay.cmd("state") == "STATE RUNNING", "relay survives malformed packets")
        c.eq(relay.cmd("stop"), "STOPPED", "relay stop")
    finally:
        relay.close()
        for p in (host, a, b, other):
            p.close()


def relay_limits(L: Launcher, lang: str, c: Check) -> None:
    relay, addr = L.relay(lang, maxClientsPerSession=1, maxTotalConnections=2, maxPendingConnections=1,
                          bufferSize=100, **FAST_RELAY)
    peers = [Peer() for _ in range(8)]
    h1, h2, a, b, d, e, f, g = peers
    try:
        _register(c, h1, addr, 1)
        _register(c, h2, addr, 2)
        _join(c, h1, a, addr, 1, 2)
        b.send(addr, encode(CONNECT_REQUEST, 1, 0, 1, name="b", session_id=1))
        r = b.recv(1)
        c(r is not None and r.payload.get("reason") == "Session full", "maxClientsPerSession enforced")
        d.send(addr, encode(CONNECT_REQUEST, 1, 0, 1, name="d", session_id=2))
        c(h2.recv(1, of_type(CONNECT_REQUEST)) is not None, "pending connect forwarded")
        e.send(addr, encode(CONNECT_REQUEST, 1, 0, 1, name="e", session_id=2))
        r = e.recv(1)
        c(r is not None and r.payload.get("reason") == "Relay busy", "maxPendingConnections enforced")
        h2.send(addr, encode(CONNECT_ACCEPT, 2, 1, 0, client_id=2, session_id=2, token=1))
        d.recv(1)
        f.send(addr, encode(CONNECT_REQUEST, 1, 0, 1, name="f", session_id=2))
        r = f.recv(1)
        c(r is not None and r.payload.get("reason") == "Relay full", "maxTotalConnections checked before session size")
        a.send(addr, encode(0x10, 5, 2, 1, data=b"\x00" * 92))
        c(h1.recv(1, of_type(0x10)) is not None, "datagram of exactly bufferSize accepted")
        a.send(addr, encode(0x10, 6, 2, 1, data=b"\x00" * 93))
        c(h1.recv(0.3, of_type(0x10)) is None, "datagram over bufferSize dropped")
    finally:
        relay.close()
        for p in peers:
            p.close()


def relay_rate_limit(L: Launcher, lang: str, c: Check) -> None:
    relay, addr = L.relay(lang, maxPacketsPerSecond=5, **FAST_RELAY)
    host, a = Peer(), Peer()
    try:
        _register(c, host, addr, 3)
        _join(c, host, a, addr, 3, 2)
        time.sleep(1.1)
        for i in range(10):
            a.send(addr, encode(0x10, 100 + i, 2, 1, data=bytes([i])))
        got = [p for p in host.drain(0.3) if p.type == 0x10]
        c.eq(len(got), 5, "packets delivered from a 10-packet burst with maxPacketsPerSecond=5")
        time.sleep(1.1)
        a.send(addr, encode(0x10, 200, 2, 1, data=b""))
        c(host.recv(1, of_type(0x10)) is not None, "bucket refills after a second")
    finally:
        relay.close()
        host.close()
        a.close()


def relay_eviction(L: Launcher, lang: str, c: Check) -> None:
    relay, addr = L.relay(lang, relayClientTimeoutMs=600, relayCleanupIntervalMs=50)
    host, a, b = Peer(), Peer(), Peer()
    try:
        _register(c, host, addr, 3)
        _join(c, host, a, addr, 3, 2)
        _join(c, host, b, addr, 3, 3)
        deadline = time.monotonic() + 2.0
        notice = None
        while time.monotonic() < deadline and notice is None:
            host.send(addr, encode(0x15, 0, 1, 3, data=b""))
            b.send(addr, encode(0x15, 0, 3, 1, data=b""))
            for p in host.drain(0.1):
                if p.type == DISCONNECT_NOTICE:
                    notice = p
        if c(notice is not None, "silent client evicted"):
            c.eq((notice.sender, notice.dest), (2, 0), "eviction notice (sender, dest)")
        n = b.recv(2.0, lambda p: p.type == DISCONNECT_NOTICE and p.sender == 1)
        if c(n is not None, "client notified when silent host evicted"):
            c.eq((n.sender, n.dest), (1, 0), "evicted host notice (sender, dest)")
        b.send(addr, encode(CONNECT_REQUEST, 1, 0, 1, name="z", session_id=3))
        d = b.recv(1, of_type(CONNECT_DENY))
        c(d is not None and d.payload["reason"] == "Session not found", "evicted host's session is gone")
    finally:
        relay.close()
        for p in (host, a, b):
            p.close()

FAST_HOST = {"hostAckTimeoutMs": 200, "hostMaxAckRetries": 2, "reliablePacketTimeoutMs": 200,
             "reliablePacketMaxRetries": 2, "hostSessionTokenTimeoutMs": 800, "hostPingIntervalMs": 400,
             "hostGracefulShutdownTimeoutMs": 300}


def _start_host(L: Launcher, lang: str, c: Check, relay: Peer, sid: int = 42, **cfg) -> tuple[Runner, tuple]:
    host = L.host(lang, sid, relay.addr, **{**FAST_HOST, **cfg})
    reg = relay.recv(30, of_type(HOST_REGISTER))
    if reg is None:
        host.close()
        raise Failure(f"{lang} host sent no HOST_REGISTER")
    c.header(reg, HOST_REGISTER, 1, 0, "HOST_REGISTER")
    c.eq(reg.payload["session_id"], sid, "HOST_REGISTER session")
    c(reg.payload["token"] != 0, "host token must be non-zero")
    hostaddr = relay.last_from
    relay.send(hostaddr, encode(CONNECT_ACCEPT, 0, 0, 1, client_id=1, session_id=sid, token=reg.payload["token"]))
    if host.expect("READY", 10) is None:
        host.close()
        raise Failure(f"{lang} host did not start")
    return host, hostaddr


def _admit(c: Check, relay: Peer, hostaddr, name: str, cid: int, sid: int = 42, what: str = "") -> int:
    relay.send(hostaddr, encode(CONNECT_REQUEST, 50, 0, 1, name=name, session_id=sid))
    return _check_admission(c, relay, name, cid, sid, what or name)


def _check_admission(c: Check, relay: Peer, name: str, cid: int, sid: int, what: str) -> int:
    got = [relay.recv(1, of_type(CONNECT_ACCEPT, SESSION_CONFIG, PACKET_TYPE_REGISTRY)) for _ in range(3)]
    types = [p.type if p else None for p in got]
    c.eq(types, [CONNECT_ACCEPT, SESSION_CONFIG, PACKET_TYPE_REGISTRY], f"{what}: admission packet order")
    acc, cfg, reg = got
    token = 0
    if c.header(acc, CONNECT_ACCEPT, 1, 0, f"{what}: accept"):
        c.eq((acc.payload["client_id"], acc.payload["session_id"]), (cid, sid), f"{what}: accept ids")
        token = acc.payload["token"]
        c(token != 0, f"{what}: token must be non-zero")
    if c.header(cfg, SESSION_CONFIG, 1, cid, f"{what}: SESSION_CONFIG"):
        c.eq(cfg.payload, {"version": 1, "tick_rate": 60, "max_packet_size": 1200}, f"{what}: SESSION_CONFIG payload")
    if c.header(reg, PACKET_TYPE_REGISTRY, 1, cid, f"{what}: registry"):
        c.eq(reg.payload["entries"], [(0x10, "POSITION", "Player position")], f"{what}: registry entries")
    return token


def host_admission(L: Launcher, lang: str, c: Check) -> None:
    relay = Peer()
    host, ha = _start_host(L, lang, c, relay)
    try:
        t_alice = _admit(c, relay, ha, "alice", 2)
        c.eq(host.expect("CONNECT", 2), f"CONNECT 2 42 {hx('alice')}", "connect callback")
        again = relay.recv(1, of_type(SESSION_CONFIG))
        c(again is not None and again.dest == 2, "unacknowledged SESSION_CONFIG resent")
        if again:
            relay.send(ha, encode(ACK, 1, 2, 1, sequences=[again.seq]))
        relay.drain(0.15)
        c(relay.recv(0.5, of_type(SESSION_CONFIG)) is None, "SESSION_CONFIG not resent after ACK")

        for name, reason in (("alice", "Name taken"), (" bob", "Invalid name"), ("", "Invalid name")):
            relay.send(ha, encode(CONNECT_REQUEST, 51, 0, 1, name=name or "x", session_id=42) if name else
                       encode(CONNECT_REQUEST, 51, 0, 1, name="\x01", session_id=42))
            d = relay.recv(1, of_type(CONNECT_DENY))
            if c.header(d, CONNECT_DENY, 1, 0, f"deny {name!r}"):
                c.eq(d.payload["reason"], reason, f"deny reason for {name!r}")
            c(host.expect("DENY", 1) is not None, f"deny callback for {name!r}")
        _admit(c, relay, ha, "bob", 3)
        c.eq(host.expect("CONNECT", 1), f"CONNECT 3 42 {hx('bob')}", "connect callback for bob")
        relay.send(ha, encode(ACK, 1, 3, 1, sequences=list(range(0, 100))))
        c.eq(host.cmd("clients"), f"CLIENTS 2:{hx('alice')},3:{hx('bob')}", "connected clients")

        relay.send(ha, encode(PING, 60, 2, 1, timestamp=987654321))
        pong = relay.recv(1, of_type(PONG))
        if c.header(pong, PONG, 1, 2, "host PONG"):
            c.eq(pong.payload["timestamp"], 987654321, "host PONG timestamp")
        c.eq(host.expect("PING", 1), "PING 2", "ping callback")
        relay.send(ha, encode(0x20, 61, 2, 1, data=b"\xca\xfe"))
        c.eq(host.expect("PACKET", 1), "PACKET 32 2 61 cafe", "game packet callback")
        relay.send(ha, encode(0x20, 62, 3, 1, data=b""))
        c.eq(host.expect("PACKET", 1), "PACKET 32 3 62 -", "empty game packet callback")

        sent = host.cmd("send 16 0 abcd")
        p = relay.recv(1, of_type(0x10))
        if c(sent is not None and sent.startswith("SENT"), "send broadcast") and c.header(p, 0x10, 1, 0, "host broadcast"):
            c.eq((p.seq, p.payload["data"]), (int(sent.split()[1]), b"\xab\xcd"), "host broadcast (seq, payload)")
        c.eq(host.cmd("send 16 1 aa"), "ERROR", "host send to itself refused")
        c.eq(host.cmd("send 16 255 aa"), "ERROR", "host send to 255 refused")
        c.eq(host.cmd("send 5 2 aa"), "ERROR", "host send of core type refused")
        c.eq(host.cmd("send 16 2 " + "00" * 1201), "ERROR", "host payload over maxPacketSize refused")
        c(host.cmd("send 16 2 " + "00" * 1200).startswith("SENT"), "host payload of maxPacketSize accepted")
        relay.drain(0.1)

        c.eq(host.cmd("reliable 16 0 aa"), "ERROR", "reliable broadcast refused")
        sent = host.cmd("reliable 17 2 aa")
        seq = int(sent.split()[1]) if sent and sent.startswith("SENT") else -1
        first = relay.recv(1, of_type(0x11))
        resent = relay.recv(1, of_type(0x11))
        c(first is not None and resent is not None and resent.raw == first.raw, "reliable packet resent unchanged")
        relay.send(ha, encode(ACK, 2, 2, 1, sequences=[seq]))
        relay.drain(0.1)
        c(relay.recv(0.5, of_type(0x11)) is None, "reliable packet not resent after ACK")
        sent = host.cmd("reliable 18 3 bb")
        seq = int(sent.split()[1]) if sent and sent.startswith("SENT") else -1
        copies = [p for p in relay.drain(0.9) if p.type == 0x12]
        c.eq(len(copies), 3, "reliable packet sent once plus reliablePacketMaxRetries resends")
        c.eq(host.expect("FAILED", 2), f"FAILED {seq}", "delivery failed callback")

        c.eq(host.cmd("ack 2 77"), "ACKED 1", "first acknowledge")
        a = relay.recv(1, of_type(ACK))
        if c.header(a, ACK, 1, 2, "host ACK"):
            c.eq(a.payload["sequences"], [77], "host ACK sequences")
        c.eq(host.cmd("ack 2 77"), "ACKED 0", "duplicate acknowledge")
        c.eq(host.cmd("ack 3 77"), "ACKED 1", "duplicates are per sender")

        k = relay.recv(1.5, lambda p: p.type == PING and p.sender == 1)
        c.header(k, PING, 1, 0, "host keepalive PING")

        relay.send(ha, encode(DISCONNECT_NOTICE, 70, 2, 0))
        c.eq(host.expect("DISCONNECT", 1), "DISCONNECT 2", "disconnect callback")
        c.eq(host.cmd("clients"), f"CLIENTS 3:{hx('bob')}", "client removed")
        relay.send(ha, encode(CONNECT_REQUEST, 52, 0, 1, name="alice", session_id=42))
        d = relay.recv(1, of_type(CONNECT_DENY))
        c(d is not None and d.payload["reason"] == "Name taken", "name of a disconnected client stays reserved")
        c.eq(host.expect("DENY", 1), f"DENY {hx('alice')} {hx('Name taken')}", "deny callback for reserved name")
        _admit(c, relay, ha, "carol", 4, what="carol (lowest free id skips reserved 2)")
        c.eq(host.expect("CONNECT", 1), f"CONNECT 4 42 {hx('carol')}", "connect callback for carol")
        relay.send(ha, encode(RECONNECT_REQUEST, 53, 2, 1, token=t_alice ^ 1, session_id=42, client_id=2))
        d = relay.recv(1, of_type(CONNECT_DENY))
        if c.header(d, CONNECT_DENY, 1, 2, "reconnect deny"):
            c.eq(d.payload["reason"], "Reconnect denied", "wrong token reason")
        c.eq(host.expect("DENY", 1), f"DENY {hx('alice')} {hx('Reconnect denied')}", "reconnect deny callback")
        relay.send(ha, encode(RECONNECT_REQUEST, 54, 2, 1, token=t_alice, session_id=42, client_id=2))
        t2 = _check_admission(c, relay, "alice", 2, 42, "reconnect")
        c(t2 != t_alice, "reconnect issues a new token")
        c.eq(host.expect("CONNECT", 1), f"CONNECT 2 42 {hx('alice')}", "reconnect callback")
        relay.send(ha, encode(RECONNECT_REQUEST, 55, 3, 1, token=1, session_id=42, client_id=9))
        d = relay.recv(1, of_type(CONNECT_DENY))
        c(d is not None and d.payload["reason"] == "Reconnect denied" and d.dest == 9, "reconnect for unknown id")
        relay.send(ha, encode(DISCONNECT_NOTICE, 71, 3, 0))
        host.expect("DISCONNECT", 1)
        time.sleep(1.0)
        relay.send(ha, encode(RECONNECT_REQUEST, 56, 3, 1, token=1, session_id=42, client_id=3))
        d = relay.recv(1, of_type(CONNECT_DENY))
        c(d is not None and d.payload["reason"] == "Reconnect denied", "expired reservation is forgotten")
        relay.send(ha, encode(CONNECT_REQUEST, 57, 0, 1, name="bob", session_id=42))
        acc = relay.recv(1, of_type(CONNECT_ACCEPT))
        c(acc is not None and acc.payload["client_id"] == 3, "expired name and id are free again")
        relay.drain(0.1)

        c.eq(host.cmd("stop"), "STOPPED", "host stop")
        n = relay.recv(1, of_type(DISCONNECT_NOTICE))
        c.header(n, DISCONNECT_NOTICE, 1, 0, "host stop notice")
        c.eq(host.cmd("state"), "STATE STOPPED", "host state after stop")
    finally:
        host.close()
        relay.close()


def host_limits(L: Launcher, lang: str, c: Check) -> None:
    relay = Peer()
    host, ha = _start_host(L, lang, c, relay, maxClientsPerSession=1)
    try:
        _admit(c, relay, ha, "one", 2)
        relay.send(ha, encode(CONNECT_REQUEST, 1, 0, 1, name="two", session_id=42))
        d = relay.recv(1, of_type(CONNECT_DENY))
        c(d is not None and d.payload["reason"] == "Session full", "host maxClientsPerSession")
        relay.send(ha, encode(CONNECT_REQUEST, 1, 0, 1, name="one", session_id=42))
        d = relay.recv(1, of_type(CONNECT_DENY))
        c(d is not None and d.payload["reason"] == "Session full", "Session full checked before Name taken")
    finally:
        host.close()
        relay.close()
    relay = Peer()
    try:
        host = L.host(lang, 43, relay.addr, clientConnectionTimeoutMs=3000)
        reg = relay.recv(30, of_type(HOST_REGISTER))
        if c(reg is not None, "host sends HOST_REGISTER"):
            relay.send(relay.last_from, encode(CONNECT_DENY, 0, 0, 0, reason="Session already exists"))
        c(host.expect("START_FAILED", 10) is not None, "host start fails when registration is denied")
        host.close()
        host = L.host(lang, 44, relay.addr, clientConnectionTimeoutMs=500)
        c(host.expect("START_FAILED", 20) is not None, "host start fails when the relay is silent")
        host.close()
        host = L.host(lang, 0, relay.addr)
        c(host.expect("START_FAILED", 20) is not None, "host refuses session id 0")
        host.close()
    finally:
        relay.close()

FAST_CLIENT = {"reliablePacketTimeoutMs": 200, "reliablePacketMaxRetries": 2, "clientPingIntervalMs": 400,
               "clientInitialReconnectDelayMs": 100, "clientConnectionTimeoutMs": 1500}


def _start_client(L: Launcher, lang: str, c: Check, relay: Peer, name: str = "carol", **cfg) -> tuple[Runner, tuple]:
    client = L.client(lang, name, 42, relay.addr, **{**FAST_CLIENT, **cfg})
    req = relay.recv(30, of_type(CONNECT_REQUEST))
    if req is None:
        client.close()
        raise Failure(f"{lang} client sent no CONNECT_REQUEST")
    c.header(req, CONNECT_REQUEST, 0, 1, "CONNECT_REQUEST")
    c.eq(req.payload, {"version": 1, "name": name, "session_id": 42, "game_id": 0}, "CONNECT_REQUEST payload")
    ca = relay.last_from
    relay.send(ca, encode(CONNECT_ACCEPT, 0, 1, 2, client_id=2, session_id=43, token=7))
    relay.send(ca, encode(CONNECT_ACCEPT, 0, 1, 1, client_id=1, session_id=42, token=7))
    relay.send(ca, encode(CONNECT_ACCEPT, 0, 1, 2, client_id=2, session_id=42, token=0xFEDCBA9876543210))
    ready = client.expect("READY", 10)
    if ready is None:
        client.close()
        raise Failure(f"{lang} client did not join")
    c.eq(ready, "READY 2", "client accepts only an accept for its session with a client ID 2-254")
    return client, ca


def client_session(L: Launcher, lang: str, c: Check) -> None:
    relay = Peer()
    client, ca = _start_client(L, lang, c, relay)
    try:
        relay.send(ca, encode(SESSION_CONFIG, 7, 3, 2, tick_rate=1, max_packet_size=1))
        c(relay.recv(0.3, of_type(ACK)) is None, "SESSION_CONFIG not from the host is ignored")
        relay.send(ca, encode(SESSION_CONFIG, 8, 1, 2, tick_rate=30, max_packet_size=8))
        a = relay.recv(1, of_type(ACK))
        if c.header(a, ACK, 2, 1, "SESSION_CONFIG ACK"):
            c.eq(a.payload["sequences"], [8], "SESSION_CONFIG ACK sequences")
        c.eq(client.expect("CONFIG", 1), "CONFIG 1 30 8", "session config callback")
        relay.send(ca, encode(PACKET_TYPE_REGISTRY, 9, 1, 2, entries=[(0x10, "POS", "Position"), (0x11, "", "")]))
        c.eq(client.expect("REGISTRY", 1), f"REGISTRY 16:{hx('POS')}:{hx('Position')},17:-:-", "registry callback")
        relay.send(ca, encode(PACKET_TYPE_REGISTRY, 9, 3, 2, entries=[]))
        c(client.expect("REGISTRY", 0.3) is None, "registry not from the host is ignored")

        relay.send(ca, encode(PING, 10, 3, 2, timestamp=2 ** 63 + 5))
        p = relay.recv(1, of_type(PONG))
        if c.header(p, PONG, 2, 3, "client PONG to the PING's sender"):
            c.eq(p.payload["timestamp"], 2 ** 63 + 5, "client PONG timestamp (unsigned 64-bit)")
        relay.send(ca, encode(PONG, 11, 1, 2, timestamp=2 ** 64 - 1))
        c.eq(client.expect("PONG", 1), f"PONG {2 ** 64 - 1}", "pong callback")

        relay.send(ca, encode(0x30, 12, 1, 2, data=b"\x01"))
        relay.send(ca, encode(0x30, 13, 3, 9, data=b"\x02"))
        relay.send(ca, encode(0x30, 14, 3, 0, data=b"\x03"))
        c.eq(client.expect("PACKET", 1), "PACKET 48 1 12 01", "unicast game packet")
        c.eq(client.expect("PACKET", 1), "PACKET 48 3 14 03", "broadcast game packet (packet for another ID dropped)")
        relay.send(ca, encode(DISCONNECT_NOTICE, 15, 3, 0))
        c.eq(client.expect("DISCONNECT", 1), "DISCONNECT 3", "peer disconnect callback")
        c.eq(client.cmd("state"), "STATE RUNNING", "client keeps running when a peer leaves")

        sent = client.cmd("send 16 1 aabb")
        p = relay.recv(1, of_type(0x10))
        if c(sent is not None and sent.startswith("SENT"), "client send") and c.header(p, 0x10, 2, 1, "client unicast"):
            c.eq((p.seq, p.payload["data"]), (int(sent.split()[1]), b"\xaa\xbb"), "client send (seq, payload)")
        c(client.cmd("send 16 0 " + "00" * 8).startswith("SENT"), "payload of SESSION_CONFIG max accepted")
        c.eq(client.cmd("send 16 0 " + "00" * 9), "ERROR", "payload over SESSION_CONFIG max refused")
        c.eq(client.cmd("send 16 255 aa"), "ERROR", "client send to 255 refused")
        c.eq(client.cmd("send 15 1 aa"), "ERROR", "client send of core type refused")
        relay.drain(0.1)

        c.eq(client.cmd("reliable 16 0 aa"), "ERROR", "client reliable broadcast refused")
        sent = client.cmd("reliable 17 1 aa")
        seq = int(sent.split()[1]) if sent and sent.startswith("SENT") else -1
        relay.recv(1, of_type(0x11))
        relay.send(ca, encode(ACK, 16, 1, 2, sequences=[seq]))
        relay.drain(0.1)
        c(relay.recv(0.5, of_type(0x11)) is None, "client reliable packet stops after ACK")
        sent = client.cmd("reliable 18 3 bb")
        seq = int(sent.split()[1]) if sent and sent.startswith("SENT") else -1
        copies = [p for p in relay.drain(0.9) if p.type == 0x12]
        c.eq(len(copies), 3, "client reliable packet sent once plus resends")
        c.eq(client.expect("FAILED", 2), f"FAILED {seq}", "client delivery failed callback")
        c.eq(client.cmd("ack 3 9"), "ACKED 1", "client first acknowledge")
        a = relay.recv(1, of_type(ACK))
        if c.header(a, ACK, 2, 3, "client ACK to sender"):
            c.eq(a.payload["sequences"], [9], "client ACK sequences")
        c.eq(client.cmd("ack 3 9"), "ACKED 0", "client duplicate acknowledge")

        k = relay.recv(1.5, of_type(PING))
        c.header(k, PING, 2, 1, "client keepalive PING")

        c.eq(client.cmd("stop"), "STOPPED", "client stop")
        n = relay.recv(1, of_type(DISCONNECT_NOTICE))
        c.header(n, DISCONNECT_NOTICE, 2, 0, "client stop notice")
        threading.Thread(target=lambda: _answer_reconnect(relay, deny=True), daemon=True).start()
        c.eq(client.cmd("reconnect 3"), "RECONNECT_FAILED", "denied reconnect ends attempts")
        holder: dict = {}
        threading.Thread(target=lambda: holder.update(_answer_reconnect(relay, deny=False)), daemon=True).start()
        c.eq(client.cmd("reconnect 3"), "RECONNECTED 2", "reconnect")
        if c(bool(holder), "reconnect request seen"):
            c.eq(holder["header"], (RECONNECT_REQUEST, 2, 1), "RECONNECT_REQUEST header (type, sender, dest)")
            c.eq(holder["payload"], {"token": 0xFEDCBA9876543210, "session_id": 42, "client_id": 2},
                 "RECONNECT_REQUEST payload")
        c.eq(client.cmd("state"), "STATE RUNNING", "running after reconnect")
        relay.send(relay.last_from, encode(0x31, 20, 1, 2, data=b"\x09"))
        c.eq(client.expect("PACKET", 1.5), "PACKET 49 1 20 09", "client works after reconnect")
        holder.clear()
        threading.Thread(target=lambda: holder.update(_answer_reconnect(relay, deny=False)), daemon=True).start()
        c.eq(client.cmd("reconnect 3"), "RECONNECTED 2", "reconnect while running")
        c(holder.get("payload", {}).get("token") == 0x0102030405060708, "reconnect uses the latest token")
    finally:
        client.close()
        relay.close()


def _answer_reconnect(relay: Peer, deny: bool) -> dict:
    r = relay.recv(5, of_type(RECONNECT_REQUEST))
    if r is None:
        return {}
    if deny:
        relay.send(relay.last_from, encode(CONNECT_DENY, 0, 1, 2, reason="Reconnect denied"))
    else:
        relay.send(relay.last_from, encode(CONNECT_ACCEPT, 0, 1, 2, client_id=2, session_id=42, token=0x0102030405060708))
    return {"header": (r.type, r.sender, r.dest), "payload": r.payload}


def client_failures(L: Launcher, lang: str, c: Check) -> None:
    relay = Peer()
    try:
        client = L.client(lang, "dave", 42, relay.addr, clientConnectionTimeoutMs=3000)
        if c(relay.recv(30, of_type(CONNECT_REQUEST)) is not None, "client sends CONNECT_REQUEST"):
            relay.send(relay.last_from, encode(CONNECT_DENY, 0, 0, 0, reason="Session full"))
        c(client.expect("START_FAILED", 10) is not None, "denied connect fails")
        client.close()
        client = L.client(lang, "dave", 42, relay.addr, clientConnectionTimeoutMs=500)
        c(client.expect("START_FAILED", 20) is not None, "connect times out")
        client.close()
        quiet = Peer()
        client = L.client(lang, "bad\x01", 42, quiet.addr)
        c(client.expect("START_FAILED", 20) is not None, "invalid name refused locally")
        c(quiet.recv(0.5, of_type(CONNECT_REQUEST)) is None, "no CONNECT_REQUEST for an invalid name")
        client.close()
        quiet.close()
        client = L.client(lang, "dave", 42, ("127.0.0.1", 0))
        c(client.expect("START_FAILED", 20) is not None, "port 0 relay address refused")
        client.close()
    finally:
        relay.close()

def interop(L: Launcher, relay_lang: str, host_lang: str, client_langs: list[str], c: Check,
            certs: "Certs | None" = None) -> None:
    relay_cfg = {"dtls": certs.server(certs.good)} if certs else {}
    peer_cfg = {"dtls": certs.trust} if certs else {}
    relay, addr = L.relay(relay_lang, **relay_cfg)
    client_addr = ("localhost", addr[1]) if certs else addr
    procs: list[Runner] = [relay]
    try:
        host = L.host(host_lang, 5, addr, **peer_cfg)
        procs.append(host)
        if not c(host.expect("READY", 30) is not None, "host registers"):
            return
        clients = []
        for i, lang in enumerate(client_langs):
            cl = L.client(lang, f"{lang}-{i}", 5, client_addr, **peer_cfg)
            procs.append(cl)
            ready = cl.expect("READY", 30)
            if not c(ready is not None, f"{lang} client joins"):
                return
            clients.append((lang, cl, int(ready.split()[1])))
        for lang, cl, cid in clients:
            c(cl.expect("CONFIG", 3) == "CONFIG 1 60 1200", f"{lang} client gets SESSION_CONFIG")
            c(cl.expect("REGISTRY", 3) == f"REGISTRY 16:{hx('POSITION')}:{hx('Player position')}",
              f"{lang} client gets registry")
            c(host.expect(f"CONNECT {cid} 5 ", 3) is not None, f"host sees {lang} client connect")
        c(host.cmd("send 16 0 c0ffee").startswith("SENT"), "host broadcast")
        for lang, cl, cid in clients:
            c(cl.expect("PACKET 16 1 ", 3) is not None, f"{lang} client gets host broadcast")
            c(cl.cmd("send 17 1 0" + str(cid % 10)).startswith("SENT"), f"{lang} client send")
            c(host.expect(f"PACKET 17 {cid} ", 3) is not None, f"host gets packet from {lang} client")
        if len(clients) > 1:
            (la, ca_, ida), (lb, cb, idb) = clients[0], clients[1]
            ca_.cmd(f"send 18 {idb} 0102")
            c(cb.expect(f"PACKET 18 {ida} ", 3) is not None, f"{la} -> {lb} unicast")
        lang, cl, cid = clients[-1]
        sent = host.cmd(f"reliable 19 {cid} 99")
        got = cl.expect("PACKET 19 1 ", 3)
        if c(got is not None and sent is not None, f"reliable host -> {lang}"):
            seq = got.split()[3]
            c(seq == sent.split()[1], "reliable sequence matches")
            c.eq(cl.cmd(f"ack 1 {seq}"), "ACKED 1", f"{lang} acknowledges")
        c(host.expect("FAILED", 1.0) is None, "acknowledged reliable packet does not fail")
        c.eq(cl.cmd("stop"), "STOPPED", f"{lang} client stops")
        c(host.expect(f"DISCONNECT {cid}", 3) is not None, f"host sees {lang} client leave")
        for other_lang, other, _ in clients[:-1]:
            c(other.expect(f"DISCONNECT {cid}", 3) is not None, f"{other_lang} client sees {lang} client leave")
        c.eq(cl.cmd("reconnect 3"), f"RECONNECTED {cid}", f"{lang} client reconnects")
        c(host.expect(f"CONNECT {cid} 5 ", 3) is not None, "host sees reconnect")
        c.eq(host.cmd("stop"), "STOPPED", "host stops")
        for lang, cl, _ in clients:
            c(cl.expect("DISCONNECT 1", 3) is not None, f"{lang} client sees the host leave")
    finally:
        for p in procs:
            p.close()

class Certs:
    def __init__(self, directory: Path) -> None:
        self.dir = directory
        directory.mkdir(parents=True, exist_ok=True)
        self.ca = self._ca("ca", "Neon Test CA")
        self.trust = f"trust:{self.ca[0]}"
        self.good = self._leaf("relay", self.ca, "DNS:localhost,IP:127.0.0.1")
        self.wrong_name = self._leaf("wrong-name", self.ca, "DNS:relay.invalid,IP:10.255.255.1")
        self.other_ca = self._leaf("other-ca", self._ca("other", "Untrusted CA"), "DNS:localhost,IP:127.0.0.1")

    def _run(self, *args: str) -> None:
        subprocess.run(["openssl", *args], check=True, cwd=self.dir, capture_output=True)

    def _key(self, name: str) -> str:
        self._run("genpkey", "-algorithm", "EC", "-pkeyopt", "ec_paramgen_curve:P-256", "-out", f"{name}.key")
        return str(self.dir / f"{name}.key")

    def _ca(self, name: str, cn: str) -> tuple[str, str]:
        key = self._key(name)
        self._run("req", "-x509", "-new", "-key", key, "-subj", f"/CN={cn}", "-days", "2",
                  "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign",
                  "-out", f"{name}.pem")
        return str(self.dir / f"{name}.pem"), key

    def _leaf(self, name: str, ca: tuple[str, str], san: str) -> tuple[str, str]:
        key = self._key(name)
        self._run("req", "-new", "-key", key, "-subj", "/CN=neon-relay", "-out", f"{name}.csr")
        (self.dir / f"{name}.ext").write_text(
            f"subjectAltName={san}\nbasicConstraints=CA:FALSE\n"
            "keyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\n")
        self._run("x509", "-req", "-in", f"{name}.csr", "-CA", ca[0], "-CAkey", ca[1], "-CAcreateserial",
                  "-days", "2", "-extfile", f"{name}.ext", "-out", f"{name}.pem")
        return str(self.dir / f"{name}.pem"), key

    @staticmethod
    def server(cert: tuple[str, str]) -> str:
        return f"server:{cert[0]}:{cert[1]}"


def dtls_verification(L: Launcher, lang: str, c: Check, certs: Certs) -> None:
    quick = {"clientConnectionTimeoutMs": 2000}
    procs: list[Runner] = []
    try:
        relay, addr = L.relay(lang, dtls=certs.server(certs.good))
        procs.append(relay)
        raw = Peer()
        raw.send(addr, encode(HOST_REGISTER, 0, 0, 0, session_id=9, token=1))
        c(raw.recv(1.0) is None, "DTLS relay ignores a plaintext packet")
        raw.close()
        host = L.host(lang, 9, addr, dtls=certs.trust, **quick)
        procs.append(host)
        c(host.expect("READY", 30) is not None, "host verifies a relay certificate for its IP address")
        client = L.client(lang, "verified", 9, ("localhost", addr[1]), dtls=certs.trust, **quick)
        procs.append(client)
        c(client.expect("READY", 30) is not None, "client verifies a relay certificate for its host name")
        slow = {"clientConnectionTimeoutMs": 20000}
        for what, cert in (("for another name", certs.wrong_name), ("from an untrusted CA", certs.other_ca)):
            bad, bad_addr = L.relay("go", dtls=certs.server(cert))
            procs.append(bad)
            h = L.host(lang, 9, bad_addr, dtls=certs.trust, **slow)
            procs.append(h)
            c(h.expect("START_FAILED", 10) is not None and not h.has("READY", 0.2),
              f"host refuses a relay certificate {what}")
            cl = L.client(lang, "refuses", 9, ("localhost", bad_addr[1]), dtls=certs.trust, **slow)
            procs.append(cl)
            c(cl.expect("START_FAILED", 10) is not None and not cl.has("READY", 0.2),
              f"client refuses a relay certificate {what}")
        insecure_relay, insecure_addr = L.relay("go", dtls=certs.server(certs.wrong_name))
        procs.append(insecure_relay)
        h = L.host(lang, 10, insecure_addr, dtls="insecure", **quick)
        procs.append(h)
        c(h.expect("READY", 30) is not None, "insecure host accepts any certificate")
    finally:
        for p in procs:
            p.close()


def dtls_session_expiry(L: Launcher, lang: str, c: Check, certs: Certs) -> None:
    procs: list[Runner] = []
    try:
        relay, addr = L.relay(lang, dtls=certs.server(certs.good), relayClientTimeoutMs=1500,
                              relayCleanupIntervalMs=200)
        procs.append(relay)
        host = L.host(lang, 12, addr, dtls=certs.trust, hostPingIntervalMs=300)
        procs.append(host)
        if not c(host.expect("READY", 30) is not None, "host registers"):
            return
        client = L.client(lang, "idle", 12, ("localhost", addr[1]), dtls=certs.trust, clientPingIntervalMs=60000)
        procs.append(client)
        ready = client.expect("READY", 30)
        if not c(ready is not None, "client joins"):
            return
        cid = ready.split()[1]
        c(host.expect(f"CONNECT {cid} 12 ", 3) is not None, "host sees the client")
        c(host.expect(f"DISCONNECT {cid}", 6) is not None, "relay evicts the silent client")
        c.eq(client.cmd("reconnect 3", 30), f"RECONNECTED {cid}", "client reconnects with a new DTLS session")
        c(host.expect(f"CONNECT {cid} 12 ", 3) is not None, "host sees the reconnect")
        c(client.cmd("send 17 1 aa").startswith("SENT"), "client sends after reconnecting")
        c(host.expect(f"PACKET 17 {cid} ", 3) is not None, "host gets the packet")
    finally:
        for p in procs:
            p.close()

SUITES = {
    "relay": [relay_routing, relay_limits, relay_rate_limit, relay_eviction],
    "host": [host_admission, host_limits],
    "client": [client_session, client_failures],
}


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--langs", default=",".join(LANGS))
    ap.add_argument("--only", default="relay,host,client,interop,dtls")
    ap.add_argument("--interop", choices=["full", "quick"], default="full",
                    help="full: every relay x every host, each with one client per language")
    args = ap.parse_args()
    langs = [x for x in args.langs.split(",") if x]
    only = args.only.split(",")
    L = Launcher()
    results: list[tuple[str, str, list[str]]] = []

    def run(name: str, lang: str, fn) -> None:
        c = Check()
        start = time.monotonic()
        try:
            fn(c)
        except Failure as e:
            c.failures.append(str(e))
        except Exception:
            c.failures.append(traceback.format_exc(limit=3))
        status = "PASS" if not c.failures else "FAIL"
        print(f"{status} {name:28s} {lang:24s} {time.monotonic() - start:5.1f}s", flush=True)
        for f in c.failures:
            print(f"     - {f}", flush=True)
        results.append((name, lang, c.failures))

    for suite in ("relay", "host", "client"):
        if suite not in only:
            continue
        for fn in SUITES[suite]:
            for lang in langs:
                run(fn.__name__, lang, lambda c, fn=fn, lang=lang: fn(L, lang, c))

    if "interop" in only:
        relays = langs if args.interop == "full" else langs[:1]
        for r in relays:
            for h in langs:
                run("interop", f"relay={r} host={h}", lambda c, r=r, h=h: interop(L, r, h, langs, c))

    if "dtls" in only:
        certs = Certs(L.tmp / "certs")
        for lang in langs:
            run("dtls_verification", lang, lambda c, lang=lang: dtls_verification(L, lang, c, certs))
        for lang in langs:
            run("dtls_session_expiry", lang, lambda c, lang=lang: dtls_session_expiry(L, lang, c, certs))
        relays = langs if args.interop == "full" else langs[:1]
        for r in relays:
            for h in langs:
                run("dtls_interop", f"relay={r} host={h}",
                    lambda c, r=r, h=h: interop(L, r, h, langs, c, certs))

    failed = [r for r in results if r[2]]
    print(f"\n{len(results) - len(failed)}/{len(results)} scenario runs passed")
    shutil.rmtree(L.tmp, ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
