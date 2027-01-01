"""Tests for the ACK tracker and duplicate filter behind reliable delivery."""

from qti_neon import Ack, GamePacket, NeonPacket, PacketHeader
from qti_neon._ack import DUPLICATE_WINDOW, _AckTracker, _DuplicateFilter


def _packet(seq: int, dest: int = 2) -> NeonPacket:
    return NeonPacket(PacketHeader.create(0x10, seq, 1, dest), GamePacket(b"x"))


class TestAckTracker:
    def test_nothing_due_before_timeout(self):
        t = _AckTracker(100, 2)
        t.track(_packet(1), 0)
        r = t.process(99)
        assert r.resend == [] and r.failed == []
        assert t.has_pending

    def test_resends_then_fails(self):
        t = _AckTracker(100, 2)
        p = _packet(7)
        t.track(p, 0)
        assert t.process(100).resend == [p]
        assert t.process(150).resend == []
        assert t.process(200).resend == [p]
        r = t.process(300)
        assert r.resend == [] and r.failed == [7]
        assert not t.has_pending

    def test_zero_retries_fails_on_first_timeout(self):
        t = _AckTracker(10, 0)
        t.track(_packet(3), 0)
        assert t.process(10).failed == [3]

    def test_acknowledge_stops_tracking(self):
        t = _AckTracker(100, 2)
        t.track(_packet(65535), 0)
        assert t.acknowledge(65535)
        assert not t.acknowledge(65535)
        assert t.process(1000) == ([], [])

    def test_forget_destination(self):
        t = _AckTracker(100, 2)
        t.track(_packet(1, dest=2), 0)
        t.track(_packet(2, dest=3), 0)
        t.forget_destination(2)
        assert [p.header.sequence for p in t.process(100).resend] == [2]


class TestDuplicateFilter:
    def test_first_time_then_duplicate(self):
        f = _DuplicateFilter()
        assert f.first_time(2, 10)
        assert not f.first_time(2, 10)
        assert f.first_time(3, 10)

    def test_window_forgets_oldest(self):
        f = _DuplicateFilter()
        for seq in range(DUPLICATE_WINDOW + 1):
            assert f.first_time(2, seq)
        assert f.first_time(2, 0)
        assert not f.first_time(2, DUPLICATE_WINDOW)

    def test_forget_sender(self):
        f = _DuplicateFilter()
        f.first_time(2, 1)
        f.forget(2)
        assert f.first_time(2, 1)

    def test_sequences_wrap_to_16_bits(self):
        f = _DuplicateFilter()
        assert f.first_time(2, 65536 + 5)
        assert not f.first_time(2, 5)
        assert Ack((5,)).to_bytes() == Ack((65536 + 5,)).to_bytes()
