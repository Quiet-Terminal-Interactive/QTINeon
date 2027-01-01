package com.quietterminal.neon.host;

import com.quietterminal.neon.core.AbstractLifecycle;
import com.quietterminal.neon.core.AckTracker;
import com.quietterminal.neon.core.DuplicateFilter;
import com.quietterminal.neon.core.GamePacketHandler;
import com.quietterminal.neon.core.GamePacketRegistry;
import com.quietterminal.neon.core.NeonConfig;
import com.quietterminal.neon.core.NeonPacket;
import com.quietterminal.neon.core.NeonSocket;
import com.quietterminal.neon.core.PacketHeader;
import com.quietterminal.neon.core.PacketPayload;
import com.quietterminal.neon.core.PacketType;
import com.quietterminal.neon.core.TriConsumer;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.SocketTimeoutException;
import java.security.SecureRandom;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.BiConsumer;
import java.util.function.Consumer;
import java.util.logging.Level;
import java.util.logging.Logger;

/**
 * Session host for the Neon protocol.
 *
 * <p>
 * The host registers a session with the relay, admits clients (assigning client
 * IDs and
 * reconnect tokens), delivers {@code SESSION_CONFIG} reliably, answers pings,
 * and hands game
 * packets to the application. Its behaviour is identical in every QTI Neon
 * implementation; see
 * ARCHITECTURE.md.
 *
 * <pre>{@code
 * NeonHost host = new NeonHost(42, "relay.example.com:7777", NeonConfig.defaults());
 * host.setClientConnectCallback((id, name, sid) -> System.out.println(name + " joined"));
 * host.setUnhandledPacketCallback((type, from, payload, seq) -> handle(type, from, payload));
 * Thread.ofVirtual().start(() -> { try { host.startAndRun(); } catch (Exception e) { ... } });
 * }</pre>
 */
public final class NeonHost extends AbstractLifecycle implements AutoCloseable {

    private static final Logger logger = Logger.getLogger(NeonHost.class.getName());

    private record Client(String name, long token) {
    }

    private record ReservedClient(String name, long token, long disconnectedAtMs) {
    }

    private final NeonSocket socket;
    private final NeonConfig config;
    private final int sessionId;
    private final InetSocketAddress relayAddr;
    private final AtomicInteger nextSequence = new AtomicInteger(0);
    private final SecureRandom random = new SecureRandom();
    private final AckTracker configAcks;
    private final AckTracker reliable;
    private final DuplicateFilter duplicates = new DuplicateFilter();

    private final Object lock = new Object();
    private final Map<Byte, Client> connected = new HashMap<>();
    private final Map<Byte, ReservedClient> reserved = new HashMap<>();
    private long lastPingMs;

    private volatile TriConsumer<Byte, String, Integer> clientConnectCallback;
    private volatile BiConsumer<String, String> clientDenyCallback;
    private volatile Consumer<Byte> clientDisconnectCallback;
    private volatile Consumer<Byte> pingReceivedCallback;
    private volatile GamePacketHandler unhandledPacketCallback;
    private volatile Consumer<Integer> deliveryFailedCallback;
    private volatile GamePacketRegistry gamePacketRegistry;

    /**
     * Creates a host for {@code sessionId}.
     *
     * @param sessionId    session to register; must be positive
     * @param relayAddress relay address as {@code "host:port"}
     * @param config       protocol configuration
     * @throws IOException if the local socket cannot be opened
     */
    public NeonHost(int sessionId, String relayAddress, NeonConfig config) throws IOException {
        if (sessionId <= 0)
            throw new IllegalArgumentException("sessionId must be 1-2147483647, got " + sessionId);
        this.sessionId = sessionId;
        this.config = config;
        this.relayAddr = NeonSocket.parseAddress(relayAddress);
        this.configAcks = new AckTracker(config.getHostAckTimeoutMs(), config.getHostMaxAckRetries());
        this.reliable = new AckTracker(config.getReliablePacketTimeoutMs(), config.getReliablePacketMaxRetries());
        this.socket = new NeonSocket(config);
        this.socket.setExpectedPeer(relayAddr);
    }

    /** Called with (clientId, name, sessionId) when a client joins or rejoins. */
    public void setClientConnectCallback(TriConsumer<Byte, String, Integer> cb) {
        this.clientConnectCallback = cb;
    }

    /**
     * Called with (name, reason) when the host denies a connection or reconnection
     * by a known name.
     */
    public void setClientDenyCallback(BiConsumer<String, String> cb) {
        this.clientDenyCallback = cb;
    }

    /**
     * Called with the client ID when a client disconnects or the relay evicts it.
     */
    public void setClientDisconnectCallback(Consumer<Byte> cb) {
        this.clientDisconnectCallback = cb;
    }

    /** Called with the sender's client ID for every PING received from a client. */
    public void setPingReceivedCallback(Consumer<Byte> cb) {
        this.pingReceivedCallback = cb;
    }

    /** Called for every game packet (type {@code >= 0x10}) received. */
    public void setUnhandledPacketCallback(GamePacketHandler cb) {
        this.unhandledPacketCallback = cb;
    }

    /**
     * Called with the sequence number of a reliable packet that was never
     * acknowledged.
     */
    public void setDeliveryFailedCallback(Consumer<Integer> cb) {
        this.deliveryFailedCallback = cb;
    }

    /**
     * Sets the game packet types advertised to clients. Without one, an empty
     * registry is sent.
     */
    public void setGamePacketRegistry(GamePacketRegistry registry) {
        this.gamePacketRegistry = registry;
    }

    @Override
    protected void doStart() throws Exception {
        if (config.isDtlsEnabled())
            socket.performClientHandshake(config.getSslContext(), relayAddr, config.getClientConnectionTimeoutMs());
        long hostToken = newToken();
        socket.sendPacket(NeonPacket.create(PacketType.HOST_REGISTER, nextSeq(), (byte) 1, (byte) 0,
                new PacketPayload.HostRegister(sessionId, hostToken)), relayAddr);
        long deadline = System.currentTimeMillis() + config.getClientConnectionTimeoutMs();
        socket.setBlocking(true);
        try {
            while (true) {
                long remaining = deadline - System.currentTimeMillis();
                if (remaining <= 0)
                    throw new SocketTimeoutException("Relay registration timed out");
                socket.setTimeout((int) remaining);
                NeonSocket.ReceivedNeonPacket received = socket.receivePacket();
                if (received == null)
                    throw new IOException("No response from relay during registration");
                PacketPayload payload = received.packet().payload();
                if (payload instanceof PacketPayload.ConnectAccept ca && ca.clientId() == 1
                        && ca.sessionId() == sessionId) {
                    logger.info("Registered with relay for session " + sessionId);
                    lastPingMs = System.currentTimeMillis();
                    return;
                }
                if (payload instanceof PacketPayload.ConnectDeny deny)
                    throw new IOException("Registration denied: " + deny.reason());
            }
        } catch (SocketTimeoutException e) {
            throw new IOException("Relay registration timed out", e);
        } finally {
            socket.setBlocking(false);
            socket.setTimeout(0);
        }
    }

    @Override
    protected void doStop() throws Exception {
        long deadline = System.currentTimeMillis() + config.getHostGracefulShutdownTimeoutMs();
        while (configAcks.hasPending() && System.currentTimeMillis() < deadline) {
            try {
                processPackets();
                retransmit(System.currentTimeMillis());
            } catch (IOException ignored) {
                break;
            }
            try {
                Thread.sleep(10);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                break;
            }
        }
        try {
            socket.sendPacket(NeonPacket.create(PacketType.DISCONNECT_NOTICE, nextSeq(), (byte) 1, (byte) 0,
                    new PacketPayload.DisconnectNotice()), relayAddr);
        } catch (IOException ignored) {
        }
        socket.close();
    }

    /**
     * Starts the host and runs its loop until {@link #stop()} is called. Intended
     * to run on a
     * dedicated thread.
     *
     * @throws Exception if registration fails
     */
    public void startAndRun() throws Exception {
        start();
        run();
    }

    private void run() {
        while (isRunning()) {
            try {
                processPackets();
                tick(System.currentTimeMillis());
                Thread.sleep(config.getHostProcessingLoopSleepMs());
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                break;
            } catch (IOException e) {
                if (!socket.isClosed())
                    logger.warning("IO error in host loop: " + e.getMessage());
                break;
            } catch (RuntimeException e) {
                logger.log(Level.WARNING, "Unexpected error in host loop; continuing", e);
            }
        }
    }

    private void processPackets() throws IOException {
        NeonSocket.ReceivedNeonPacket received;
        while ((received = socket.receivePacket()) != null)
            handlePacket(received.packet());
    }

    private void tick(long now) throws IOException {
        retransmit(now);
        expireReservations(now);
        if (now - lastPingMs >= config.getHostPingIntervalMs()) {
            lastPingMs = now;
            socket.sendPacket(NeonPacket.create(PacketType.PING, nextSeq(), (byte) 1, (byte) 0,
                    new PacketPayload.Ping(System.currentTimeMillis())), relayAddr);
        }
    }

    private void handlePacket(NeonPacket packet) throws IOException {
        PacketHeader header = packet.header();
        switch (packet.payload()) {
            case PacketPayload.ConnectRequest req -> handleConnectRequest(req);
            case PacketPayload.ReconnectRequest req -> handleReconnectRequest(req);
            case PacketPayload.Ping ping -> handlePing(ping, header);
            case PacketPayload.Ack ack -> {
                for (short seq : ack.sequences()) {
                    configAcks.acknowledge(Short.toUnsignedInt(seq));
                    reliable.acknowledge(Short.toUnsignedInt(seq));
                }
            }
            case PacketPayload.DisconnectNotice ignored -> handleDisconnect(header.clientId());
            case PacketPayload.GamePacket gp -> {
                GamePacketHandler cb = unhandledPacketCallback;
                if (cb != null)
                    cb.onPacket(header.packetType(), header.clientId(), gp.payload(),
                            Short.toUnsignedInt(header.sequence()));
            }
            default -> {
            }
        }
    }

    private void handleConnectRequest(PacketPayload.ConnectRequest req) throws IOException {
        String name = req.name();
        byte id;
        long token;
        synchronized (lock) {
            String reason = null;
            if (!PacketPayload.isValidName(name))
                reason = "Invalid name";
            else if (connected.size() >= config.getMaxClientsPerSession())
                reason = "Session full";
            else if (nameInUse(name))
                reason = "Name taken";
            id = reason == null ? lowestFreeId() : 0;
            if (reason == null && id == 0)
                reason = "Session full";
            if (reason != null) {
                deny(name, reason, (byte) 0);
                return;
            }
            token = newToken();
            connected.put(id, new Client(name, token));
            duplicates.forget(id);
        }
        admit(id, name, token);
        logger.info("Client " + (id & 0xFF) + " (" + name + ") connected to session " + sessionId);
    }

    private void handleReconnectRequest(PacketPayload.ReconnectRequest req) throws IOException {
        byte id = req.previousClientId();
        String name;
        long token;
        synchronized (lock) {
            Client current = connected.get(id);
            ReservedClient held = reserved.get(id);
            String knownName = current != null ? current.name() : held != null ? held.name() : null;
            long expected = current != null ? current.token() : held != null ? held.token() : 0;
            if (req.sessionId() != sessionId || knownName == null || expected != req.token()) {
                deny(knownName, "Reconnect denied", id);
                return;
            }
            if (current == null
                    && System.currentTimeMillis() - held.disconnectedAtMs() > config.getHostSessionTokenTimeoutMs()) {
                reserved.remove(id);
                deny(knownName, "Token expired", id);
                return;
            }
            name = knownName;
            token = newToken();
            reserved.remove(id);
            connected.put(id, new Client(name, token));
        }
        configAcks.forgetDestination(id);
        admit(id, name, token);
        logger.info("Client " + (id & 0xFF) + " (" + name + ") reconnected to session " + sessionId);
    }

    /**
     * Sends CONNECT_ACCEPT, SESSION_CONFIG and PACKET_TYPE_REGISTRY, then fires the
     * connect callback.
     */
    private void admit(byte id, String name, long token) throws IOException {
        socket.sendPacket(NeonPacket.create(PacketType.CONNECT_ACCEPT, nextSeq(), (byte) 1, (byte) 0,
                new PacketPayload.ConnectAccept(id, sessionId, token)), relayAddr);
        NeonPacket cfg = NeonPacket.create(PacketType.SESSION_CONFIG, nextSeq(), (byte) 1, id,
                new PacketPayload.SessionConfig(PacketHeader.VERSION, config.getHostSessionTickRate(),
                        config.getHostSessionMaxPacketSize()));
        socket.sendPacket(cfg, relayAddr);
        configAcks.track(cfg, System.currentTimeMillis());
        GamePacketRegistry registry = gamePacketRegistry;
        PacketPayload.PacketTypeRegistry types = registry != null ? registry.buildRegistry()
                : new PacketPayload.PacketTypeRegistry(List.of());
        socket.sendPacket(NeonPacket.create(PacketType.PACKET_TYPE_REGISTRY, nextSeq(), (byte) 1, id, types),
                relayAddr);
        TriConsumer<Byte, String, Integer> cb = clientConnectCallback;
        if (cb != null)
            cb.accept(id, name, sessionId);
    }

    private void handlePing(PacketPayload.Ping ping, PacketHeader header) throws IOException {
        byte sender = header.clientId();
        if (sender == 0)
            return;
        socket.sendPacket(NeonPacket.create(PacketType.PONG, nextSeq(), (byte) 1, sender,
                new PacketPayload.Pong(ping.timestamp())), relayAddr);
        Consumer<Byte> cb = pingReceivedCallback;
        if (cb != null)
            cb.accept(sender);
    }

    private void handleDisconnect(byte id) {
        Client client;
        synchronized (lock) {
            client = connected.remove(id);
            if (client == null)
                return;
            reserved.put(id, new ReservedClient(client.name(), client.token(), System.currentTimeMillis()));
        }
        configAcks.forgetDestination(id);
        reliable.forgetDestination(id);
        Consumer<Byte> cb = clientDisconnectCallback;
        if (cb != null)
            cb.accept(id);
        logger.info("Client " + (id & 0xFF) + " (" + client.name() + ") disconnected from session " + sessionId);
    }

    private void retransmit(long now) throws IOException {
        AckTracker.Result cfg = configAcks.process(now);
        for (NeonPacket pkt : cfg.resend())
            socket.sendPacket(pkt, relayAddr);
        for (int seq : cfg.failed())
            logger.warning("SESSION_CONFIG with sequence " + seq + " was never acknowledged");
        AckTracker.Result rel = reliable.process(now);
        for (NeonPacket pkt : rel.resend())
            socket.sendPacket(pkt, relayAddr);
        Consumer<Integer> cb = deliveryFailedCallback;
        for (int seq : rel.failed()) {
            if (cb != null)
                cb.accept(seq);
        }
    }

    private void expireReservations(long now) {
        synchronized (lock) {
            reserved.values().removeIf(r -> now - r.disconnectedAtMs() > config.getHostSessionTokenTimeoutMs());
        }
    }

    private boolean nameInUse(String name) {
        for (Client c : connected.values()) {
            if (c.name().equals(name))
                return true;
        }
        for (ReservedClient r : reserved.values()) {
            if (r.name().equals(name))
                return true;
        }
        return false;
    }

    private byte lowestFreeId() {
        for (int id = 2; id <= 254; id++) {
            if (!connected.containsKey((byte) id) && !reserved.containsKey((byte) id))
                return (byte) id;
        }
        return 0;
    }

    private void deny(String name, String reason, byte destId) throws IOException {
        socket.sendPacket(NeonPacket.create(PacketType.CONNECT_DENY, nextSeq(), (byte) 1, destId,
                new PacketPayload.ConnectDeny(reason)), relayAddr);
        BiConsumer<String, String> cb = clientDenyCallback;
        if (cb != null && name != null && !name.isEmpty())
            cb.accept(name, reason);
    }

    /**
     * Sends a game packet.
     *
     * @param payload    payload bytes, at most
     *                   {@link NeonConfig#getHostSessionMaxPacketSize()}
     * @param packetType type byte, {@code 0x10}–{@code 0xFF}
     * @param destId     destination client ID, or 0 to broadcast to every client
     * @return the packet's sequence number (0–65535)
     * @throws IOException if the send fails
     */
    public int sendPacket(byte[] payload, byte packetType, byte destId) throws IOException {
        NeonPacket pkt = buildGamePacket(payload, packetType, destId);
        socket.sendPacket(pkt, relayAddr);
        return Short.toUnsignedInt(pkt.header().sequence());
    }

    /**
     * Sends a game packet to one client and resends it until that client
     * acknowledges it with
     * {@code acknowledgePacket}. If it is never acknowledged, the delivery failed
     * callback fires.
     *
     * @param destId destination client ID, 2–254
     * @return the packet's sequence number (0–65535)
     * @throws IOException if the send fails
     */
    public int sendReliablePacket(byte[] payload, byte packetType, byte destId) throws IOException {
        int dest = destId & 0xFF;
        if (dest < 2 || dest > 254)
            throw new IllegalArgumentException(
                    "Reliable packets need a single client destination (2-254), got " + dest);
        NeonPacket pkt = buildGamePacket(payload, packetType, destId);
        socket.sendPacket(pkt, relayAddr);
        reliable.track(pkt, System.currentTimeMillis());
        return Short.toUnsignedInt(pkt.header().sequence());
    }

    /**
     * Acknowledges a packet received from {@code senderId}, so a sender using
     * {@code sendReliablePacket} stops resending it.
     *
     * @return {@code true} the first time this packet is acknowledged,
     *         {@code false} for a duplicate
     * @throws IOException if the ACK cannot be sent
     */
    public boolean acknowledgePacket(byte senderId, int sequence) throws IOException {
        socket.sendPacket(NeonPacket.create(PacketType.ACK, nextSeq(), (byte) 1, senderId,
                new PacketPayload.Ack(List.of((short) sequence))), relayAddr);
        return duplicates.firstTime(senderId, sequence);
    }

    private NeonPacket buildGamePacket(byte[] payload, byte packetType, byte destId) {
        if ((packetType & 0xFF) < 0x10)
            throw new IllegalArgumentException("Game packet types must be >= 0x10");
        if ((destId & 0xFF) == 255 || destId == 1)
            throw new IllegalArgumentException("Invalid destination: " + (destId & 0xFF));
        if (payload.length > config.getHostSessionMaxPacketSize())
            throw new IllegalArgumentException("Payload of " + payload.length + " bytes exceeds maxPacketSize "
                    + config.getHostSessionMaxPacketSize());
        return new NeonPacket(PacketHeader.create(packetType, nextSeq(), (byte) 1, destId),
                new PacketPayload.GamePacket(payload));
    }

    /**
     * Returns a snapshot of connected clients, client ID to name, ordered by ID.
     */
    public Map<Byte, String> connectedClients() {
        synchronized (lock) {
            TreeMap<Integer, Byte> order = new TreeMap<>();
            for (byte id : connected.keySet())
                order.put(id & 0xFF, id);
            Map<Byte, String> result = new LinkedHashMap<>();
            for (byte id : order.values())
                result.put(id, connected.get(id).name());
            return result;
        }
    }

    /** The session this host serves. */
    public int getSessionId() {
        return sessionId;
    }

    /** Returns the local address of the host's socket. */
    public InetSocketAddress getLocalAddress() throws IOException {
        return socket.getLocalAddress();
    }

    private long newToken() {
        long token;
        do {
            token = random.nextLong();
        } while (token == 0);
        return token;
    }

    private short nextSeq() {
        return (short) nextSequence.getAndIncrement();
    }

    @Override
    public void close() throws Exception {
        if (isRunning())
            stop();
        else if (!socket.isClosed())
            socket.close();
    }
}
