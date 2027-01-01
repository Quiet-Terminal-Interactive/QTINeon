"""Retransmission tracking and duplicate filtering for acknowledged packets."""

from __future__ import annotations

import threading
from collections import deque
from typing import NamedTuple

from ._protocol import NeonPacket


class _Entry:
    __slots__ = ("packet", "destination_id", "sent_at_ms", "retries")

    def __init__(self, packet: NeonPacket, sent_at_ms: float) -> None:
        self.packet = packet
        self.destination_id = packet.header.destination_id
        self.sent_at_ms = sent_at_ms
        self.retries = 0


class ProcessResult(NamedTuple):
    """What `_AckTracker.process` decided."""

    resend: list[NeonPacket]
    """Packets to send again now."""
    failed: list[int]
    """Sequences that ran out of retries."""


class _AckTracker:
    """Tracks packets waiting for an ACK and decides when to resend them.

    A tracked packet is resent each time ``timeout_ms`` passes without an ACK.
    After ``max_retries`` resends, the next timeout reports it as failed.
    Thread-safe.
    """

    def __init__(self, timeout_ms: int, max_retries: int) -> None:
        self._timeout_ms = timeout_ms
        self._max_retries = max_retries
        self._pending: dict[int, _Entry] = {}
        self._lock = threading.Lock()

    def track(self, packet: NeonPacket, now_ms: float) -> None:
        with self._lock:
            self._pending[packet.header.sequence] = _Entry(packet, now_ms)

    def acknowledge(self, sequence: int) -> bool:
        with self._lock:
            return self._pending.pop(sequence & 0xFFFF, None) is not None

    def forget_destination(self, destination_id: int) -> None:
        with self._lock:
            for seq in [s for s, e in self._pending.items() if e.destination_id == destination_id]:
                del self._pending[seq]

    def process(self, now_ms: float) -> ProcessResult:
        resend: list[NeonPacket] = []
        failed: list[int] = []
        with self._lock:
            for seq, entry in list(self._pending.items()):
                if now_ms - entry.sent_at_ms < self._timeout_ms:
                    continue
                if entry.retries >= self._max_retries:
                    failed.append(seq)
                    del self._pending[seq]
                else:
                    entry.retries += 1
                    entry.sent_at_ms = now_ms
                    resend.append(entry.packet)
        return ProcessResult(resend, failed)

    @property
    def has_pending(self) -> bool:
        with self._lock:
            return bool(self._pending)

    def clear(self) -> None:
        with self._lock:
            self._pending.clear()


DUPLICATE_WINDOW = 1024
"""How many sequence numbers `_DuplicateFilter` remembers per sender."""


class _DuplicateFilter:
    """Remembers the last `DUPLICATE_WINDOW` acknowledged sequences of each sender. Thread-safe."""

    def __init__(self) -> None:
        self._windows: dict[int, tuple[set[int], deque[int]]] = {}
        self._lock = threading.Lock()

    def first_time(self, sender_id: int, sequence: int) -> bool:
        """Record (*sender_id*, *sequence*); return ``True`` the first time it is seen."""
        seq = sequence & 0xFFFF
        with self._lock:
            seen, order = self._windows.setdefault(sender_id, (set(), deque()))
            if seq in seen:
                return False
            seen.add(seq)
            order.append(seq)
            if len(order) > DUPLICATE_WINDOW:
                seen.discard(order.popleft())
            return True

    def forget(self, sender_id: int) -> None:
        with self._lock:
            self._windows.pop(sender_id, None)
