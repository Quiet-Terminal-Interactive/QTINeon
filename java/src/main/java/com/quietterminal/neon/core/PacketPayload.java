package com.quietterminal.neon.core;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.CharBuffer;
import java.nio.charset.CharacterCodingException;
import java.nio.charset.CodingErrorAction;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

/**
 * Marker interface for Neon packet payloads.
 *
 * <p>
 * Each implementing record corresponds to a specific {@link PacketType}. Use
 * Java pattern
 * matching ({@code instanceof} or {@code switch}) to dispatch on the concrete
 * type.
 *
 * <p>
 * Encoding and decoding enforce the same limits: anything {@code toBytes()}
 * produces can be
 * decoded, and anything a decoder rejects cannot be encoded. Strings must be
 * valid UTF-8.
 */
public interface PacketPayload {

    /** Maximum UTF-8 byte length of a player name or packet type name. */
    int MAX_NAME_LENGTH = 64;
    /** Maximum UTF-8 byte length of a {@link ConnectDeny} reason. */
    int MAX_REASON_LENGTH = 256;
    /** Maximum UTF-8 byte length of a {@link PacketTypeEntry} description. */
    int MAX_DESCRIPTION_LENGTH = 255;
    /**
     * Maximum number of entries in a {@link PacketTypeRegistry} or sequences in an
     * {@link Ack}.
     */
    int MAX_ENTRY_COUNT = 100;

    byte[] toBytes();

    /**
     * Returns {@code true} if {@code name} is a valid player name: 1–64 UTF-8
     * bytes, no control
     * characters ({@code U+0000–U+001F}, {@code U+007F}), and no leading or
     * trailing space.
     */
    static boolean isValidName(String name) {
        if (name == null || name.isEmpty())
            return false;
        int len;
        try {
            len = utf8(name, "Name").length;
        } catch (IllegalArgumentException e) {
            return false;
        }
        if (len > MAX_NAME_LENGTH)
            return false;
        for (int i = 0; i < name.length(); i++) {
            char c = name.charAt(i);
            if (c < 0x20 || c == 0x7F)
                return false;
        }
        return name.charAt(0) != ' ' && name.charAt(name.length() - 1) != ' ';
    }

    /**
     * Encodes {@code s} as UTF-8, rejecting text that is not well-formed (a lone
     * surrogate).
     */
    static byte[] utf8(String s, String what) {
        if (s == null)
            throw new IllegalArgumentException(what + " must not be null");
        try {
            ByteBuffer bb = StandardCharsets.UTF_8.newEncoder()
                    .onMalformedInput(CodingErrorAction.REPORT)
                    .onUnmappableCharacter(CodingErrorAction.REPORT)
                    .encode(CharBuffer.wrap(s));
            byte[] bytes = new byte[bb.remaining()];
            bb.get(bytes);
            return bytes;
        } catch (CharacterCodingException e) {
            throw new IllegalArgumentException(what + " is not valid Unicode", e);
        }
    }

    private static byte[] encode(String s, int min, int max, String what) {
        byte[] bytes = utf8(s, what);
        if (bytes.length < min || bytes.length > max)
            throw new IllegalArgumentException(
                    what + " must be " + min + "-" + max + " UTF-8 bytes, got " + bytes.length);
        return bytes;
    }

    private static String decode(ByteBuffer buf, int len, String what) {
        byte[] bytes = new byte[len];
        buf.get(bytes);
        try {
            return StandardCharsets.UTF_8.newDecoder()
                    .onMalformedInput(CodingErrorAction.REPORT)
                    .onUnmappableCharacter(CodingErrorAction.REPORT)
                    .decode(ByteBuffer.wrap(bytes))
                    .toString();
        } catch (CharacterCodingException e) {
            throw new IllegalArgumentException(what + " is not valid UTF-8", e);
        }
    }

    private static void requireCount(int count, String what) {
        if (count > MAX_ENTRY_COUNT)
            throw new IllegalArgumentException("Too many " + what + ": " + count);
    }

    /** Client request to join a session. */
    record ConnectRequest(byte clientVersion, String name, int sessionId, int gameId) implements PacketPayload {
        @Override
        public byte[] toBytes() {
            byte[] nameBytes = encode(name, 1, MAX_NAME_LENGTH, "Name");
            ByteBuffer buf = ByteBuffer.allocate(1 + 2 + nameBytes.length + 4 + 4)
                    .order(ByteOrder.LITTLE_ENDIAN);
            buf.put(clientVersion);
            buf.putShort((short) nameBytes.length);
            buf.put(nameBytes);
            buf.putInt(sessionId);
            buf.putInt(gameId);
            return buf.array();
        }

        public static ConnectRequest fromBytes(byte[] data) {
            ByteBuffer buf = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN);
            if (buf.remaining() < 3)
                throw new IllegalArgumentException("ConnectRequest too short");
            byte version = buf.get();
            int nameLen = Short.toUnsignedInt(buf.getShort());
            if (nameLen < 1 || nameLen > MAX_NAME_LENGTH)
                throw new IllegalArgumentException("Invalid name length: " + nameLen);
            if (buf.remaining() < nameLen + 8)
                throw new IllegalArgumentException("ConnectRequest truncated");
            String name = decode(buf, nameLen, "Name");
            int sessionId = buf.getInt();
            int gameId = buf.getInt();
            return new ConnectRequest(version, name, sessionId, gameId);
        }
    }

    /** Connection approval carrying the assigned client ID and reconnect token. */
    record ConnectAccept(byte clientId, int sessionId, long token) implements PacketPayload {
        @Override
        public byte[] toBytes() {
            ByteBuffer buf = ByteBuffer.allocate(13).order(ByteOrder.LITTLE_ENDIAN);
            buf.put(clientId);
            buf.putInt(sessionId);
            buf.putLong(token);
            return buf.array();
        }

        public static ConnectAccept fromBytes(byte[] data) {
            if (data.length < 13)
                throw new IllegalArgumentException("ConnectAccept too short: " + data.length);
            ByteBuffer buf = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN);
            return new ConnectAccept(buf.get(), buf.getInt(), buf.getLong());
        }
    }

    /** Connection or reconnection rejection with a human-readable reason. */
    record ConnectDeny(String reason) implements PacketPayload {
        @Override
        public byte[] toBytes() {
            byte[] reasonBytes = encode(reason, 1, MAX_REASON_LENGTH, "Reason");
            ByteBuffer buf = ByteBuffer.allocate(2 + reasonBytes.length).order(ByteOrder.LITTLE_ENDIAN);
            buf.putShort((short) reasonBytes.length);
            buf.put(reasonBytes);
            return buf.array();
        }

        public static ConnectDeny fromBytes(byte[] data) {
            ByteBuffer buf = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN);
            if (buf.remaining() < 2)
                throw new IllegalArgumentException("ConnectDeny too short");
            int reasonLen = Short.toUnsignedInt(buf.getShort());
            if (reasonLen < 1 || reasonLen > MAX_REASON_LENGTH)
                throw new IllegalArgumentException("Invalid reason length: " + reasonLen);
            if (buf.remaining() < reasonLen)
                throw new IllegalArgumentException("ConnectDeny truncated");
            return new ConnectDeny(decode(buf, reasonLen, "Reason"));
        }
    }

    /** Session parameters sent reliably by the host to each client. */
    record SessionConfig(byte version, short tickRate, short maxPacketSize) implements PacketPayload {
        @Override
        public byte[] toBytes() {
            ByteBuffer buf = ByteBuffer.allocate(5).order(ByteOrder.LITTLE_ENDIAN);
            buf.put(version);
            buf.putShort(tickRate);
            buf.putShort(maxPacketSize);
            return buf.array();
        }

        public static SessionConfig fromBytes(byte[] data) {
            if (data.length < 5)
                throw new IllegalArgumentException("SessionConfig too short: " + data.length);
            ByteBuffer buf = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN);
            return new SessionConfig(buf.get(), buf.getShort(), buf.getShort());
        }
    }

    /** One advertised game packet type. */
    record PacketTypeEntry(byte packetId, String name, String description) {
        byte[] toBytes() {
            byte[] nameBytes = encode(name, 0, MAX_NAME_LENGTH, "Packet type name");
            byte[] descBytes = encode(description, 0, MAX_DESCRIPTION_LENGTH, "Packet type description");
            ByteBuffer buf = ByteBuffer.allocate(1 + 1 + nameBytes.length + 1 + descBytes.length)
                    .order(ByteOrder.LITTLE_ENDIAN);
            buf.put(packetId);
            buf.put((byte) nameBytes.length);
            buf.put(nameBytes);
            buf.put((byte) descBytes.length);
            buf.put(descBytes);
            return buf.array();
        }

        static PacketTypeEntry fromBuffer(ByteBuffer buf) {
            if (buf.remaining() < 3)
                throw new IllegalArgumentException("PacketTypeEntry too short");
            byte id = buf.get();
            int nameLen = buf.get() & 0xFF;
            if (nameLen > MAX_NAME_LENGTH)
                throw new IllegalArgumentException("PacketTypeEntry name too long: " + nameLen);
            if (buf.remaining() < nameLen + 1)
                throw new IllegalArgumentException("PacketTypeEntry truncated");
            String name = decode(buf, nameLen, "Packet type name");
            int descLen = buf.get() & 0xFF;
            if (buf.remaining() < descLen)
                throw new IllegalArgumentException("PacketTypeEntry description truncated");
            String description = decode(buf, descLen, "Packet type description");
            return new PacketTypeEntry(id, name, description);
        }
    }

    /** Host-to-client manifest of game packet types. */
    record PacketTypeRegistry(List<PacketTypeEntry> entries) implements PacketPayload {
        public PacketTypeRegistry {
            entries = List.copyOf(entries);
        }

        @Override
        public byte[] toBytes() {
            requireCount(entries.size(), "packet type entries");
            List<byte[]> encoded = entries.stream().map(PacketTypeEntry::toBytes).toList();
            int totalSize = 2 + encoded.stream().mapToInt(b -> b.length).sum();
            ByteBuffer buf = ByteBuffer.allocate(totalSize).order(ByteOrder.LITTLE_ENDIAN);
            buf.putShort((short) entries.size());
            for (byte[] entry : encoded)
                buf.put(entry);
            return buf.array();
        }

        public static PacketTypeRegistry fromBytes(byte[] data) {
            ByteBuffer buf = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN);
            if (buf.remaining() < 2)
                throw new IllegalArgumentException("PacketTypeRegistry too short");
            int count = Short.toUnsignedInt(buf.getShort());
            requireCount(count, "packet type entries");
            List<PacketTypeEntry> entries = new ArrayList<>(count);
            for (int i = 0; i < count; i++)
                entries.add(PacketTypeEntry.fromBuffer(buf));
            return new PacketTypeRegistry(entries);
        }
    }

    /** Host request to register a session with the relay. */
    record HostRegister(int sessionId, long hostToken) implements PacketPayload {
        @Override
        public byte[] toBytes() {
            ByteBuffer buf = ByteBuffer.allocate(12).order(ByteOrder.LITTLE_ENDIAN);
            buf.putInt(sessionId);
            buf.putLong(hostToken);
            return buf.array();
        }

        public static HostRegister fromBytes(byte[] data) {
            if (data.length < 12)
                throw new IllegalArgumentException("HostRegister too short: " + data.length);
            ByteBuffer buf = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN);
            return new HostRegister(buf.getInt(), buf.getLong());
        }
    }

    /** Keepalive request carrying the sender's wall-clock time in milliseconds. */
    record Ping(long timestamp) implements PacketPayload {
        @Override
        public byte[] toBytes() {
            return ByteBuffer.allocate(8).order(ByteOrder.LITTLE_ENDIAN).putLong(timestamp).array();
        }

        public static Ping fromBytes(byte[] data) {
            if (data.length < 8)
                throw new IllegalArgumentException("Ping too short: " + data.length);
            return new Ping(ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN).getLong());
        }
    }

    /** Keepalive response echoing a {@link Ping#timestamp()}. */
    record Pong(long originalTimestamp) implements PacketPayload {
        @Override
        public byte[] toBytes() {
            return ByteBuffer.allocate(8).order(ByteOrder.LITTLE_ENDIAN).putLong(originalTimestamp).array();
        }

        public static Pong fromBytes(byte[] data) {
            if (data.length < 8)
                throw new IllegalArgumentException("Pong too short: " + data.length);
            return new Pong(ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN).getLong());
        }
    }

    /** Clean disconnect notification. Empty payload. */
    record DisconnectNotice() implements PacketPayload {
        @Override
        public byte[] toBytes() {
            return new byte[0];
        }

        public static DisconnectNotice fromBytes(byte[] data) {
            return new DisconnectNotice();
        }
    }

    /**
     * Acknowledgement of one or more sequence numbers. Sequences are unsigned
     * 16-bit values carried
     * in Java {@code short}s; use {@link Short#toUnsignedInt(short)} to read them.
     */
    record Ack(List<Short> sequences) implements PacketPayload {
        public Ack {
            sequences = List.copyOf(sequences);
        }

        @Override
        public byte[] toBytes() {
            requireCount(sequences.size(), "ack sequences");
            ByteBuffer buf = ByteBuffer.allocate(2 + 2 * sequences.size()).order(ByteOrder.LITTLE_ENDIAN);
            buf.putShort((short) sequences.size());
            for (short seq : sequences)
                buf.putShort(seq);
            return buf.array();
        }

        public static Ack fromBytes(byte[] data) {
            ByteBuffer buf = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN);
            if (buf.remaining() < 2)
                throw new IllegalArgumentException("Ack too short");
            int count = Short.toUnsignedInt(buf.getShort());
            requireCount(count, "ack sequences");
            if (buf.remaining() < count * 2)
                throw new IllegalArgumentException("Ack truncated");
            List<Short> sequences = new ArrayList<>(count);
            for (int i = 0; i < count; i++)
                sequences.add(buf.getShort());
            return new Ack(sequences);
        }
    }

    /** Client request to rejoin a session with a previously issued token. */
    record ReconnectRequest(long token, int sessionId, byte previousClientId) implements PacketPayload {
        @Override
        public byte[] toBytes() {
            ByteBuffer buf = ByteBuffer.allocate(13).order(ByteOrder.LITTLE_ENDIAN);
            buf.putLong(token);
            buf.putInt(sessionId);
            buf.put(previousClientId);
            return buf.array();
        }

        public static ReconnectRequest fromBytes(byte[] data) {
            if (data.length < 13)
                throw new IllegalArgumentException("ReconnectRequest too short: " + data.length);
            ByteBuffer buf = ByteBuffer.wrap(data).order(ByteOrder.LITTLE_ENDIAN);
            return new ReconnectRequest(buf.getLong(), buf.getInt(), buf.get());
        }
    }

    /**
     * Application-defined payload for any packet type {@code >= 0x10}. Opaque to
     * the library.
     */
    record GamePacket(byte[] payload) implements PacketPayload {
        public GamePacket {
            payload = payload.clone();
        }

        @Override
        public byte[] payload() {
            return payload.clone();
        }

        @Override
        public byte[] toBytes() {
            return payload.clone();
        }

        public static GamePacket fromBytes(byte[] data) {
            return new GamePacket(data);
        }

        @Override
        public boolean equals(Object o) {
            if (this == o)
                return true;
            if (!(o instanceof GamePacket other))
                return false;
            return Arrays.equals(payload, other.payload);
        }

        @Override
        public int hashCode() {
            return Arrays.hashCode(payload);
        }

        @Override
        public String toString() {
            return "GamePacket[" + payload.length + " bytes]";
        }
    }
}
