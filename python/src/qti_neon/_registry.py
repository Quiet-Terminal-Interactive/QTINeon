"""Game packet type registry."""

from __future__ import annotations

import threading
from dataclasses import dataclass

from ._protocol import MAX_DESCRIPTION_LENGTH, MAX_ENTRY_COUNT, MAX_NAME_LENGTH, PacketTypeEntry, PacketTypeRegistry


def _utf8(s: object, what: str) -> bytes:
    if not isinstance(s, str):
        raise ValueError(f"{what} must be a string")
    try:
        return s.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError(f"{what} is not valid Unicode") from None


@dataclass(frozen=True)
class GamePacketDescriptor:
    """Metadata for a single registered game packet type."""

    packet_id: int
    """Wire type byte, ``0x10``-``0xFF``."""
    name: str
    """Short human-readable name."""
    description: str
    """Longer description for debugging and tooling."""


class GamePacketRegistry:
    """Registry of application-defined game packet types.

    Registered types are advertised to connecting clients via a
    `~qti_neon._protocol.PacketTypeRegistry` packet.

    Example:

    ```python
    registry = GamePacketRegistry()
    registry.register(0x10, "POSITION", "Player position update")
    registry.register(0x11, "CHAT",     "Chat message")

    host.set_game_packet_registry(registry)
    ```
    """

    def __init__(self) -> None:
        self._descriptors: list[GamePacketDescriptor] = []
        self._lock = threading.Lock()

    def register(self, packet_id: int, name: str, description: str = "") -> None:
        """Register a game packet type.

        Args:
            packet_id: Type byte, ``0x10``-``0xFF``, not already registered.
            name: Short name, at most 64 UTF-8 bytes.
            description: Description, at most 255 UTF-8 bytes.

        Raises:
            ValueError: if any argument is out of range, *packet_id* is already
                registered, or 100 types are already registered.
        """
        if not 0x10 <= packet_id <= 0xFF:
            raise ValueError(f"packet_id must be 0x10-0xFF, got 0x{packet_id:02x}")
        if len(_utf8(name, "name")) > MAX_NAME_LENGTH:
            raise ValueError("name must be at most 64 UTF-8 bytes")
        if len(_utf8(description, "description")) > MAX_DESCRIPTION_LENGTH:
            raise ValueError("description must be at most 255 UTF-8 bytes")
        with self._lock:
            if any(d.packet_id == packet_id for d in self._descriptors):
                raise ValueError(f"packet_id 0x{packet_id:02x} is already registered")
            if len(self._descriptors) >= MAX_ENTRY_COUNT:
                raise ValueError("at most 100 packet types can be registered")
            self._descriptors.append(GamePacketDescriptor(packet_id, name, description))

    def descriptors(self) -> list[GamePacketDescriptor]:
        """Return a snapshot of the registered types in registration order."""
        with self._lock:
            return list(self._descriptors)

    def build_registry(self) -> PacketTypeRegistry:
        """Build the `PacketTypeRegistry` payload from the registered types."""
        with self._lock:
            return PacketTypeRegistry(
                tuple(PacketTypeEntry(d.packet_id, d.name, d.description) for d in self._descriptors)
            )

    @property
    def is_empty(self) -> bool:
        """``True`` when no types have been registered."""
        with self._lock:
            return not self._descriptors
