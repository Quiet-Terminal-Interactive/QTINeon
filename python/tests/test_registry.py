import pytest

from qti_neon import GamePacketRegistry


def test_registry_rules():
    r = GamePacketRegistry()
    assert r.is_empty
    r.register(0x10, "POSITION", "Player position")
    with pytest.raises(ValueError):
        r.register(0x10, "AGAIN")
    with pytest.raises(ValueError):
        r.register(0x0F, "LOW")
    with pytest.raises(ValueError):
        r.register(0x100, "HIGH")
    with pytest.raises(ValueError):
        r.register(0x11, "n" * 65)
    r.register(0x11, "")
    with pytest.raises(ValueError):
        r.register(0x12, "D", "d" * 256)
    for packet_id in range(0x12, 0x12 + 98):
        r.register(packet_id, "T")
    assert len(r.descriptors()) == 100
    with pytest.raises(ValueError):
        r.register(0xF0, "MORE")
    assert r.descriptors()[0].name == "POSITION"


def test_registry_rejects_text_that_is_not_valid_unicode():
    r = GamePacketRegistry()
    lone = "bad\ud800"
    with pytest.raises(ValueError, match="^name is not valid Unicode$"):
        r.register(0x10, lone)
    with pytest.raises(ValueError, match="^description is not valid Unicode$"):
        r.register(0x10, "OK", lone)
    assert r.is_empty
