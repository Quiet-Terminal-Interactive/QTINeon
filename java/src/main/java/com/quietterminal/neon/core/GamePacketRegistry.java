package com.quietterminal.neon.core;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;

/**
 * Registry of application-defined game packet types, advertised by a host to
 * every connecting
 * client in a {@code PACKET_TYPE_REGISTRY} packet.
 *
 * <pre>{@code
 * GamePacketRegistry registry = new GamePacketRegistry();
 * registry.register((byte) 0x10, "POSITION", "Player position update");
 * host.setGamePacketRegistry(registry);
 * }</pre>
 */
public final class GamePacketRegistry {

    private final List<GamePacketDescriptor> descriptors = new ArrayList<>();

    /**
     * Registers a game packet type.
     *
     * @param packetId    type byte, {@code 0x10}–{@code 0xFF}
     * @param name        short name, at most 64 UTF-8 bytes
     * @param description description, at most 255 UTF-8 bytes
     * @throws IllegalArgumentException if the ID is below {@code 0x10} or already
     *                                  registered, a
     *                                  string is null, not valid Unicode or too
     *                                  long, or 100 types
     *                                  are already registered
     */
    public synchronized void register(byte packetId, String name, String description) {
        if ((packetId & 0xFF) < 0x10)
            throw new IllegalArgumentException(
                    "packetId must be >= 0x10, got 0x" + Integer.toHexString(packetId & 0xFF));
        if (PacketPayload.utf8(name, "name").length > PacketPayload.MAX_NAME_LENGTH)
            throw new IllegalArgumentException("name must be at most 64 UTF-8 bytes");
        if (PacketPayload.utf8(description, "description").length > PacketPayload.MAX_DESCRIPTION_LENGTH)
            throw new IllegalArgumentException("description must be at most 255 UTF-8 bytes");
        for (GamePacketDescriptor d : descriptors) {
            if (d.packetId() == packetId)
                throw new IllegalArgumentException(
                        "packetId 0x" + Integer.toHexString(packetId & 0xFF) + " is already registered");
        }
        if (descriptors.size() >= PacketPayload.MAX_ENTRY_COUNT)
            throw new IllegalArgumentException("at most 100 packet types can be registered");
        descriptors.add(new GamePacketDescriptor(packetId, name, description));
    }

    /** Registers a game packet type with an empty description. */
    public void register(byte packetId, String name) {
        register(packetId, name, "");
    }

    /** Returns the registered types in registration order. */
    public synchronized List<GamePacketDescriptor> descriptors() {
        return Collections.unmodifiableList(new ArrayList<>(descriptors));
    }

    /** Builds the {@code PACKET_TYPE_REGISTRY} payload advertised to clients. */
    public synchronized PacketPayload.PacketTypeRegistry buildRegistry() {
        List<PacketPayload.PacketTypeEntry> entries = new ArrayList<>();
        for (GamePacketDescriptor d : descriptors)
            entries.add(new PacketPayload.PacketTypeEntry(d.packetId(), d.name(), d.description()));
        return new PacketPayload.PacketTypeRegistry(entries);
    }

    /** Returns {@code true} if no types are registered. */
    public synchronized boolean isEmpty() {
        return descriptors.isEmpty();
    }
}
