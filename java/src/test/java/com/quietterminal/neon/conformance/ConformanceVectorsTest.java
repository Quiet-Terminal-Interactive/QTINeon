package com.quietterminal.neon.conformance;

import com.quietterminal.neon.core.NeonPacket;
import com.quietterminal.neon.core.PacketHeader;
import com.quietterminal.neon.core.PacketPayload;
import org.junit.jupiter.api.DynamicTest;
import org.junit.jupiter.api.TestFactory;

import java.io.IOException;
import java.math.BigInteger;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.*;

/**
 * Checks the codec against conformance/vectors.json, shared by every
 * implementation.
 */
class ConformanceVectorsTest {

    private static final HexFormat HEX = HexFormat.of();

    @SuppressWarnings("unchecked")
    private static Map<String, Object> vectors() throws IOException {
        Path path = Path.of("..", "conformance", "vectors.json");
        return (Map<String, Object>) MiniJson.parse(Files.readString(path, StandardCharsets.UTF_8));
    }

    private static int num(Map<String, Object> m, String k) {
        return ((Long) m.get(k)).intValue();
    }

    private static long u64(Map<String, Object> m, String k) {
        return new BigInteger((String) m.get(k)).longValue();
    }

    @SuppressWarnings("unchecked")
    private static PacketPayload payloadOf(Map<String, Object> p) {
        return switch ((String) p.get("type")) {
            case "connect_request" -> new PacketPayload.ConnectRequest((byte) num(p, "client_version"),
                    (String) p.get("name"), num(p, "session_id"), num(p, "game_id"));
            case "connect_accept" -> new PacketPayload.ConnectAccept((byte) num(p, "client_id"),
                    num(p, "session_id"), u64(p, "token"));
            case "connect_deny" -> new PacketPayload.ConnectDeny((String) p.get("reason"));
            case "session_config" -> new PacketPayload.SessionConfig((byte) num(p, "version"),
                    (short) num(p, "tick_rate"), (short) num(p, "max_packet_size"));
            case "packet_type_registry" -> {
                List<PacketPayload.PacketTypeEntry> entries = new ArrayList<>();
                for (Object o : (List<Object>) p.get("entries")) {
                    Map<String, Object> e = (Map<String, Object>) o;
                    entries.add(new PacketPayload.PacketTypeEntry((byte) num(e, "packet_id"),
                            (String) e.get("name"), (String) e.get("description")));
                }
                yield new PacketPayload.PacketTypeRegistry(entries);
            }
            case "host_register" -> new PacketPayload.HostRegister(num(p, "session_id"), u64(p, "host_token"));
            case "ping" -> new PacketPayload.Ping(u64(p, "timestamp"));
            case "pong" -> new PacketPayload.Pong(u64(p, "original_timestamp"));
            case "disconnect_notice" -> new PacketPayload.DisconnectNotice();
            case "ack" -> {
                List<Short> seqs = new ArrayList<>();
                for (Object o : (List<Object>) p.get("sequences"))
                    seqs.add((short) ((Long) o).intValue());
                yield new PacketPayload.Ack(seqs);
            }
            case "reconnect_request" -> new PacketPayload.ReconnectRequest(u64(p, "token"),
                    num(p, "session_id"), (byte) num(p, "previous_client_id"));
            case "game_packet" -> new PacketPayload.GamePacket(HEX.parseHex((String) p.get("payload")));
            default -> throw new IllegalArgumentException("Unknown payload type " + p.get("type"));
        };
    }

    @TestFactory
    @SuppressWarnings("unchecked")
    List<DynamicTest> validVectorsDecodeAndEncodeExactly() throws IOException {
        List<DynamicTest> tests = new ArrayList<>();
        for (Object o : (List<Object>) vectors().get("valid")) {
            Map<String, Object> v = (Map<String, Object>) o;
            tests.add(DynamicTest.dynamicTest((String) v.get("name"), () -> {
                byte[] bytes = HEX.parseHex((String) v.get("bytes"));
                Map<String, Object> h = (Map<String, Object>) v.get("header");
                PacketPayload expectedPayload = payloadOf((Map<String, Object>) v.get("payload"));

                NeonPacket decoded = NeonPacket.fromBytes(bytes);
                PacketHeader hdr = decoded.header();
                assertEquals(num(h, "packet_type"), hdr.packetType() & 0xFF);
                assertEquals(num(h, "sequence"), hdr.sequence() & 0xFFFF);
                assertEquals(num(h, "client_id"), hdr.clientId() & 0xFF);
                assertEquals(num(h, "destination_id"), hdr.destinationId() & 0xFF);
                assertEquals(expectedPayload, decoded.payload());

                NeonPacket built = new NeonPacket(PacketHeader.create((byte) num(h, "packet_type"),
                        (short) num(h, "sequence"), (byte) num(h, "client_id"), (byte) num(h, "destination_id")),
                        expectedPayload);
                assertArrayEquals(bytes, built.toBytes());
            }));
        }
        return tests;
    }

    @TestFactory
    @SuppressWarnings("unchecked")
    List<DynamicTest> invalidVectorsAreRejected() throws IOException {
        List<DynamicTest> tests = new ArrayList<>();
        for (Object o : (List<Object>) vectors().get("invalid")) {
            Map<String, Object> v = (Map<String, Object>) o;
            tests.add(DynamicTest.dynamicTest((String) v.get("name"), () -> {
                byte[] bytes = HEX.parseHex((String) v.get("bytes"));
                assertThrows(IllegalArgumentException.class, () -> NeonPacket.fromBytes(bytes));
            }));
        }
        return tests;
    }
}
