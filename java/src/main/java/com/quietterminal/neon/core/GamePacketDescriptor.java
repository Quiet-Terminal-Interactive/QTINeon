package com.quietterminal.neon.core;

/** A registered game packet type: its type byte, name and description. */
public record GamePacketDescriptor(byte packetId, String name, String description) {
}
