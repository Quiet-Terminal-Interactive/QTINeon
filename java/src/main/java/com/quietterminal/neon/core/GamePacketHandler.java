package com.quietterminal.neon.core;

/**
 * Receives game packets (type {@code >= 0x10}) delivered to a host or client.
 */
@FunctionalInterface
public interface GamePacketHandler {
    /**
     * @param packetType the packet type byte
     * @param senderId   client ID of the sender (1 = host)
     * @param payload    the packet payload
     * @param sequence   the sender's sequence number for this packet (0–65535);
     *                   pass it to
     *                   {@code acknowledgePacket} when the sender used
     *                   {@code sendReliablePacket}
     */
    void onPacket(byte packetType, byte senderId, byte[] payload, int sequence);
}
