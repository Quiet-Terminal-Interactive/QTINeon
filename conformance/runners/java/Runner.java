import com.quietterminal.neon.client.NeonClient;
import com.quietterminal.neon.core.DtlsConfig;
import com.quietterminal.neon.core.GamePacketRegistry;
import com.quietterminal.neon.core.NeonConfig;
import com.quietterminal.neon.core.PacketPayload;
import com.quietterminal.neon.host.NeonHost;
import com.quietterminal.neon.relay.NeonRelay;

import java.io.BufferedReader;
import java.io.ByteArrayInputStream;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.KeyFactory;
import java.security.KeyStore;
import java.security.PrivateKey;
import java.security.cert.Certificate;
import java.security.cert.CertificateFactory;
import java.security.spec.PKCS8EncodedKeySpec;
import java.util.Base64;
import java.io.InputStreamReader;
import java.lang.reflect.Method;
import java.nio.charset.StandardCharsets;
import java.util.HexFormat;
import java.util.Map;
import java.util.StringJoiner;

public final class Runner {
    private static final HexFormat HEX = HexFormat.of();

    static synchronized void emit(String line) {
        System.out.println(line);
        System.out.flush();
    }

    static String hex(byte[] b) {
        return b.length == 0 ? "-" : HEX.formatHex(b);
    }

    static String hex(String s) {
        return hex(s.getBytes(StandardCharsets.UTF_8));
    }

    static byte[] unhex(String s) {
        return s.equals("-") ? new byte[0] : HEX.parseHex(s);
    }

    static byte[] pem(Path file) throws Exception {
        String text = Files.readString(file).replaceAll("-----[A-Z ]+-----", "").replaceAll("\\s", "");
        return Base64.getDecoder().decode(text);
    }

    static Certificate certificate(String file) throws Exception {
        return CertificateFactory.getInstance("X.509")
                .generateCertificate(new ByteArrayInputStream(Files.readAllBytes(Path.of(file))));
    }

    static javax.net.ssl.SSLContext dtls(String spec) throws Exception {
        String[] p = spec.split(":");
        KeyStore ks = KeyStore.getInstance("PKCS12");
        ks.load(null, null);
        switch (p[0]) {
            case "server" -> {
                PrivateKey key = KeyFactory.getInstance("EC")
                        .generatePrivate(new PKCS8EncodedKeySpec(pem(Path.of(p[2]))));
                char[] pw = "neon".toCharArray();
                ks.setKeyEntry("relay", key, pw, new Certificate[] { certificate(p[1]) });
                return DtlsConfig.fromKeyStore(ks, pw);
            }
            case "trust" -> {
                ks.setCertificateEntry("ca", certificate(p[1]));
                return DtlsConfig.withTrustStore(ks);
            }
            case "insecure" -> {
                return DtlsConfig.insecureTrustAll();
            }
            default -> throw new IllegalArgumentException(spec);
        }
    }

    static NeonConfig config(String[] args, int from) throws Exception {
        NeonConfig.Builder b = NeonConfig.builder();
        for (int i = from; i < args.length; i++) {
            String[] kv = args[i].split("=", 2);
            if (kv[0].equals("dtls")) {
                b.sslContext(dtls(kv[1]));
                continue;
            }
            for (Method m : NeonConfig.Builder.class.getMethods()) {
                if (!m.getName().equals(kv[0]) || m.getParameterCount() != 1)
                    continue;
                Class<?> t = m.getParameterTypes()[0];
                if (t == int.class)
                    m.invoke(b, Integer.parseInt(kv[1]));
                else if (t == short.class)
                    m.invoke(b, Short.parseShort(kv[1]));
                else if (t == boolean.class)
                    m.invoke(b, Boolean.parseBoolean(kv[1]));
                else
                    continue;
                break;
            }
        }
        return b.build();
    }

    public static void main(String[] args) throws Exception {
        switch (args[0]) {
            case "relay" -> relay(args);
            case "host" -> host(args);
            case "client" -> client(args);
            default -> throw new IllegalArgumentException(args[0]);
        }
    }

    static void relay(String[] args) throws Exception {
        NeonRelay relay = new NeonRelay("127.0.0.1", config(args, 1));
        Thread t = new Thread(() -> {
            try {
                relay.startAndRun();
            } catch (Exception e) {
                emit("START_FAILED");
            }
        });
        t.setDaemon(true);
        t.start();
        while (!relay.isRunning()) {
            if (relay.getState().name().equals("FAILED"))
                return;
            Thread.sleep(5);
        }
        emit("READY " + relay.getLocalAddress().getPort());
        commands(line -> switch (line[0]) {
            case "state" -> "STATE " + relay.getState();
            case "stop" -> {
                relay.stop();
                yield "STOPPED";
            }
            default -> "ERROR";
        });
    }

    static void host(String[] args) throws Exception {
        NeonHost host;
        try {
            host = new NeonHost(Integer.parseInt(args[1]), args[2], config(args, 3));
        } catch (Exception e) {
            emit("START_FAILED");
            return;
        }
        GamePacketRegistry registry = new GamePacketRegistry();
        registry.register((byte) 0x10, "POSITION", "Player position");
        host.setGamePacketRegistry(registry);
        host.setClientConnectCallback((id, name, sid) -> emit("CONNECT " + (id & 0xFF) + " " + sid + " " + hex(name)));
        host.setClientDenyCallback((name, reason) -> emit("DENY " + hex(name) + " " + hex(reason)));
        host.setClientDisconnectCallback(id -> emit("DISCONNECT " + (id & 0xFF)));
        host.setPingReceivedCallback(id -> emit("PING " + (id & 0xFF)));
        host.setUnhandledPacketCallback((type, sender, payload,
                seq) -> emit("PACKET " + (type & 0xFF) + " " + (sender & 0xFF) + " " + seq + " " + hex(payload)));
        host.setDeliveryFailedCallback(seq -> emit("FAILED " + seq));
        Thread t = new Thread(() -> {
            try {
                host.startAndRun();
            } catch (Exception e) {
                emit("START_FAILED");
            }
        });
        t.setDaemon(true);
        t.start();
        while (!host.isRunning()) {
            if (host.getState().name().equals("FAILED"))
                return;
            Thread.sleep(5);
        }
        emit("READY " + host.getLocalAddress().getPort());
        commands(line -> switch (line[0]) {
            case "send" -> "SENT " + host.sendPacket(unhex(line[3]), (byte) Integer.parseInt(line[1]),
                    (byte) Integer.parseInt(line[2]));
            case "reliable" -> "SENT " + host.sendReliablePacket(unhex(line[3]), (byte) Integer.parseInt(line[1]),
                    (byte) Integer.parseInt(line[2]));
            case "ack" -> "ACKED "
                    + (host.acknowledgePacket((byte) Integer.parseInt(line[1]), Integer.parseInt(line[2])) ? 1 : 0);
            case "clients" -> {
                StringJoiner j = new StringJoiner(",");
                for (Map.Entry<Byte, String> e : host.connectedClients().entrySet())
                    j.add((e.getKey() & 0xFF) + ":" + hex(e.getValue()));
                yield "CLIENTS " + (j.length() == 0 ? "-" : j.toString());
            }
            case "state" -> "STATE " + host.getState();
            case "stop" -> {
                host.stop();
                yield "STOPPED";
            }
            default -> "ERROR";
        });
    }

    static void client(String[] args) throws Exception {
        NeonClient client;
        try {
            client = new NeonClient(new String(unhex(args[1]), StandardCharsets.UTF_8), config(args, 4));
        } catch (Exception e) {
            emit("START_FAILED");
            return;
        }
        client.setPongCallback(p -> emit("PONG " + Long.toUnsignedString(p.originalTimestamp())));
        client.setSessionConfigCallback(
                c -> emit("CONFIG " + (c.version() & 0xFF) + " " + c.tickRate() + " " + c.maxPacketSize()));
        client.setPacketTypeRegistryCallback(r -> {
            StringJoiner j = new StringJoiner(",");
            for (PacketPayload.PacketTypeEntry e : r.entries())
                j.add((e.packetId() & 0xFF) + ":" + hex(e.name()) + ":" + hex(e.description()));
            emit("REGISTRY " + (j.length() == 0 ? "-" : j.toString()));
        });
        client.setUnhandledPacketCallback((type, sender, payload,
                seq) -> emit("PACKET " + (type & 0xFF) + " " + (sender & 0xFF) + " " + seq + " " + hex(payload)));
        client.setDisconnectCallback(id -> emit("DISCONNECT " + (id & 0xFF)));
        client.setDeliveryFailedCallback(seq -> emit("FAILED " + seq));
        if (!client.connect(Integer.parseInt(args[2]), args[3])) {
            emit("START_FAILED");
            return;
        }
        startLoop(client);
        emit("READY " + (client.getClientId() & 0xFF));
        commands(line -> switch (line[0]) {
            case "send" -> "SENT " + client.sendPacket(unhex(line[3]), (byte) Integer.parseInt(line[1]),
                    (byte) Integer.parseInt(line[2]));
            case "reliable" -> "SENT " + client.sendReliablePacket(unhex(line[3]), (byte) Integer.parseInt(line[1]),
                    (byte) Integer.parseInt(line[2]));
            case "ack" -> "ACKED "
                    + (client.acknowledgePacket((byte) Integer.parseInt(line[1]), Integer.parseInt(line[2])) ? 1 : 0);
            case "reconnect" -> {
                if (client.reconnect(Integer.parseInt(line[1]))) {
                    yield "RECONNECTED " + (client.getClientId() & 0xFF);
                }
                yield "RECONNECT_FAILED";
            }
            case "state" -> "STATE " + client.getState();
            case "stop" -> {
                client.stop();
                yield "STOPPED";
            }
            default -> "ERROR";
        });
    }

    static void startLoop(NeonClient client) {
        Thread loop = new Thread(() -> {
            while (true) {
                try {
                    if (client.isRunning())
                        client.processPackets();
                    Thread.sleep(5);
                } catch (Exception ignored) {
                }
            }
        });
        loop.setDaemon(true);
        loop.start();
    }

    interface Handler {
        String handle(String[] line) throws Exception;
    }

    static void commands(Handler handler) throws Exception {
        BufferedReader in = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        String raw;
        while ((raw = in.readLine()) != null) {
            String[] line = raw.trim().split(" ");
            if (line[0].isEmpty())
                continue;
            if (line[0].equals("quit"))
                break;
            String reply;
            try {
                reply = handler.handle(line);
            } catch (Exception e) {
                reply = "ERROR";
            }
            emit(reply);
        }
        System.exit(0);
    }
}
