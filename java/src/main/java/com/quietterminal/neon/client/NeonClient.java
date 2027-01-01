package com.quietterminal.neon.client;

import com.quietterminal.neon.core.AbstractLifecycle;
import com.quietterminal.neon.core.AckTracker;
import com.quietterminal.neon.core.DuplicateFilter;
import com.quietterminal.neon.core.GamePacketHandler;
import com.quietterminal.neon.core.NeonConfig;
import com.quietterminal.neon.core.NeonPacket;
import com.quietterminal.neon.core.NeonSocket;
import com.quietterminal.neon.core.PacketHeader;
import com.quietterminal.neon.core.PacketPayload;
import com.quietterminal.neon.core.PacketType;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.SocketTimeoutException;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Consumer;
import java.util.logging.Level;
import java.util.logging.Logger;

/**
 * Relay-connected client for the Neon protocol.
 *
 * <p>
 * Call {@link #connect(int, String)} to join a session, then drive the client
 * with {@link #run()} on a dedicated thread (or call {@link #processPackets()}
 * from your own loop). The client pings the host periodically, acknowledges
 * {@code SESSION_CONFIG}, and can rejoin with {@link #reconnect()} using the
 * token it was issued. Its behaviour is identical in every QTI Neon
 * implementation; see ARCHITECTURE.md.
 *
 * <pre>{@code
 * NeonClient client = new NeonClient("player1", NeonConfig.defaults());
 * client.setUnhandledPacketCallback((type, from, payload, seq) -> handle(type, from, payload));
 * if (client.connect(42, "relay.example.com:7777"))
 *     Thread.ofVirtual().start(client::run);
 * }</pre>
 */
public final class NeonClient extends AbstractLifecycle implements AutoCloseable {

    private static final Logger logger = Logger.getLogger(NeonClient.class.getName());

    private volatile NeonSocket socket;
    private final NeonConfig config;
    private final String name;
    private volatile InetSocketAddress relayAddr;
    private volatile Byte clientId;
    private volatile int sessionId;
    private volatile long sessionToken;
    private volatile PacketPayload.SessionConfig sessionConfig;
    private final AtomicInteger nextSequence = new AtomicInteger(0);
    private final AckTracker reliable;
    private final DuplicateFilter duplicates = new DuplicateFilter();
    private volatile long lastPingMs;
    private volatile boolean reconnecting;

    private volatile Consumer<PacketPayload.Pong> pongCallback;
    private volatile Consumer<PacketPayload.SessionConfig> sessionConfigCallback;
    private volatile Consumer<PacketPayload.PacketTypeRegistry> packetTypeRegistryCallback;
    private volatile GamePacketHandler unhandledPacketCallback;
    private volatile Consumer<Byte> disconnectCallback;
    private volatile Consumer<Integer> deliveryFailedCallback;

    /**
     * Creates a client.
     *
     * @param name   player name: 1–64 UTF-8 bytes, no control characters, no
     *               leading or trailing
     *               space (see {@link PacketPayload#isValidName(String)})
     * @param config protocol configuration
     * @throws IOException if the local socket cannot be opened
     */
    public NeonClient(String name, NeonConfig config) throws IOException {
        this.name = name;
        this.config = config;
        this.reliable = new AckTracker(config.getReliablePacketTimeoutMs(), config.getReliablePacketMaxRetries());
        this.socket = new NeonSocket(config);
    }

    /**
     * Joins a session through the relay. Blocks until the host accepts or denies
     * the request, or
     * {@link NeonConfig#getClientConnectionTimeoutMs()} passes.
     *
     * @param sessionId    the session to join
     * @param relayAddress relay address as {@code "host:port"}
     * @return {@code true} if the client joined the session
     */
    public boolean connect(int sessionId, String relayAddress) {
        try {
            this.sessionId = sessionId;
            this.relayAddr = NeonSocket.parseAddress(relayAddress);
            if (!PacketPayload.isValidName(name))
                throw new IllegalArgumentException("Invalid player name");
            start();
            return true;
        } catch (Exception e) {
            logger.warning("Connection failed: " + e.getMessage());
            return false;
        }
    }

    @Override
    protected void doStart() throws Exception {
        socket.setExpectedPeer(relayAddr);
        if (config.isDtlsEnabled())
            socket.performClientHandshake(config.getSslContext(), relayAddr, config.getClientConnectionTimeoutMs());
        socket.sendPacket(NeonPacket.create(PacketType.CONNECT_REQUEST, nextSeq(), (byte) 0, (byte) 1,
                new PacketPayload.ConnectRequest(PacketHeader.VERSION, name, sessionId, 0)), relayAddr);
        PacketPayload.ConnectAccept accept = awaitAccept((byte) 0);
        this.clientId = accept.clientId();
        this.sessionToken = accept.token();
        this.lastPingMs = System.currentTimeMillis();
        logger.info("Connected as client " + (clientId & 0xFF) + " to session " + sessionId);
    }

    /**
     * Waits for the CONNECT_ACCEPT (or CONNECT_DENY) answering a connect or
     * reconnect request. Other
     * packets are discarded.
     *
     * @param expectedId the client ID the accept must carry, or 0 to accept any
     */
    private PacketPayload.ConnectAccept awaitAccept(byte expectedId) throws IOException {
        long deadline = System.currentTimeMillis() + config.getClientConnectionTimeoutMs();
        socket.setBlocking(true);
        try {
            while (true) {
                long remaining = deadline - System.currentTimeMillis();
                if (remaining <= 0)
                    throw new SocketTimeoutException("Connection timed out");
                socket.setTimeout((int) remaining);
                NeonSocket.ReceivedNeonPacket received = socket.receivePacket();
                if (received == null)
                    throw new IOException("No response from relay");
                PacketPayload payload = received.packet().payload();
                if (payload instanceof PacketPayload.ConnectAccept ca && ca.sessionId() == sessionId
                        && (expectedId == 0 ? (ca.clientId() & 0xFF) >= 2 && (ca.clientId() & 0xFF) <= 254
                                : ca.clientId() == expectedId))
                    return ca;
                if (payload instanceof PacketPayload.ConnectDeny deny)
                    throw new DeniedException(deny.reason());
            }
        } catch (SocketTimeoutException e) {
            throw new IOException("Connection timed out", e);
        } finally {
            socket.setBlocking(false);
            socket.setTimeout(0);
        }
    }

    private static final class DeniedException extends IOException {
        DeniedException(String reason) {
            super("Connection denied: " + reason);
        }
    }

    @Override
    protected void doStop() throws Exception {
        try {
            socket.sendPacket(NeonPacket.create(PacketType.DISCONNECT_NOTICE, nextSeq(), myId(), (byte) 0,
                    new PacketPayload.DisconnectNotice()), relayAddr);
        } catch (IOException ignored) {
        }
        socket.close();
    }

    /**
     * Runs the client loop until the client stops. Intended to run on a dedicated
     * thread.
     */
    public void run() {
        while (isRunning()) {
            try {
                processPackets();
                Thread.sleep(config.getClientProcessingLoopSleepMs());
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                break;
            } catch (IOException e) {
                if (!socket.isClosed())
                    logger.warning("IO error in client loop: " + e.getMessage());
                break;
            } catch (RuntimeException e) {
                logger.log(Level.WARNING, "Unexpected error in client loop; continuing", e);
            }
        }
    }

    /**
     * Handles every waiting packet, then sends the periodic ping and any due
     * reliable resends. Call
     * this from your own loop instead of {@link #run()} if you prefer.
     */
    public void processPackets() throws IOException {
        if (reconnecting)
            return;
        NeonSocket.ReceivedNeonPacket received;
        while (isRunning() && (received = socket.receivePacket()) != null)
            handlePacket(received.packet());
        if (isRunning())
            tick(System.currentTimeMillis());
    }

    private void tick(long now) throws IOException {
        if (now - lastPingMs >= config.getClientPingIntervalMs()) {
            lastPingMs = now;
            socket.sendPacket(NeonPacket.create(PacketType.PING, nextSeq(), myId(), (byte) 1,
                    new PacketPayload.Ping(System.currentTimeMillis())), relayAddr);
        }
        AckTracker.Result result = reliable.process(now);
        for (NeonPacket pkt : result.resend())
            socket.sendPacket(pkt, relayAddr);
        Consumer<Integer> cb = deliveryFailedCallback;
        for (int seq : result.failed()) {
            if (cb != null)
                cb.accept(seq);
        }
    }

    private void handlePacket(NeonPacket packet) throws IOException {
        PacketHeader header = packet.header();
        byte dest = header.destinationId();
        if (dest != 0 && dest != myId())
            return;
        byte sender = header.clientId();
        switch (packet.payload()) {
            case PacketPayload.Pong pong -> {
                Consumer<PacketPayload.Pong> cb = pongCallback;
                if (cb != null)
                    cb.accept(pong);
            }
            case PacketPayload.SessionConfig sc -> {
                if (sender != 1)
                    return;
                sessionConfig = sc;
                socket.sendPacket(NeonPacket.create(PacketType.ACK, nextSeq(), myId(), (byte) 1,
                        new PacketPayload.Ack(List.of(header.sequence()))), relayAddr);
                Consumer<PacketPayload.SessionConfig> cb = sessionConfigCallback;
                if (cb != null)
                    cb.accept(sc);
            }
            case PacketPayload.PacketTypeRegistry reg -> {
                if (sender != 1)
                    return;
                Consumer<PacketPayload.PacketTypeRegistry> cb = packetTypeRegistryCallback;
                if (cb != null)
                    cb.accept(reg);
            }
            case PacketPayload.Ping ping -> {
                if (sender != 0)
                    socket.sendPacket(NeonPacket.create(PacketType.PONG, nextSeq(), myId(), sender,
                            new PacketPayload.Pong(ping.timestamp())), relayAddr);
            }
            case PacketPayload.Ack ack -> {
                for (short seq : ack.sequences())
                    reliable.acknowledge(Short.toUnsignedInt(seq));
            }
            case PacketPayload.DisconnectNotice ignored -> {
                Consumer<Byte> cb = disconnectCallback;
                if (cb != null)
                    cb.accept(sender);
            }
            case PacketPayload.GamePacket gp -> {
                GamePacketHandler cb = unhandledPacketCallback;
                if (cb != null)
                    cb.onPacket(header.packetType(), sender, gp.payload(), Short.toUnsignedInt(header.sequence()));
            }
            default -> {
            }
        }
    }

    /**
     * Rejoins the session with {@link NeonConfig#getClientMaxReconnectAttempts()}
     * attempts.
     */
    public boolean reconnect() {
        return reconnect(0);
    }

    /**
     * Rejoins the session using the stored token, for example after a network
     * change or after
     * {@link #stop()}. Attempts are spaced by an exponential backoff starting at
     * {@link NeonConfig#getClientInitialReconnectDelayMs()}. A denial ends the
     * attempts immediately.
     * On success the client is running again; call {@link #run()} again if its loop
     * had exited.
     *
     * @param maxAttempts number of attempts; 0 or less uses the configured default
     * @return {@code true} if the client rejoined
     */
    public boolean reconnect(int maxAttempts) {
        Byte id = clientId;
        if (id == null || relayAddr == null) {
            logger.warning("Cannot reconnect: never connected");
            return false;
        }
        State state = getState();
        if (state == State.STARTING || state == State.STOPPING)
            return false;
        int attempts = maxAttempts > 0 ? maxAttempts : config.getClientMaxReconnectAttempts();
        reconnecting = true;
        try {
            return reconnectLoop(id, attempts);
        } finally {
            reconnecting = false;
        }
    }

    private boolean reconnectLoop(byte id, int attempts) {
        long delay = config.getClientInitialReconnectDelayMs();
        for (int attempt = 0; attempt < attempts; attempt++) {
            if (attempt > 0) {
                try {
                    Thread.sleep(delay);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    return false;
                }
                delay = Math.min(delay * 2, config.getClientMaxReconnectDelayMs());
            }
            try {
                if (attemptReconnect(id))
                    return true;
            } catch (DeniedException e) {
                logger.warning("Reconnect failed: " + e.getMessage());
                return false;
            } catch (IOException e) {
                logger.fine(() -> "Reconnect attempt failed: " + e.getMessage());
            }
        }
        return false;
    }

    private boolean attemptReconnect(byte id) throws IOException {
        if (socket.isClosed() || config.isDtlsEnabled()) {
            if (!socket.isClosed())
                socket.close();
            socket = new NeonSocket(config);
            socket.setExpectedPeer(relayAddr);
            if (config.isDtlsEnabled())
                socket.performClientHandshake(config.getSslContext(), relayAddr,
                        config.getClientConnectionTimeoutMs());
        }
        socket.sendPacket(NeonPacket.create(PacketType.RECONNECT_REQUEST, nextSeq(), id, (byte) 1,
                new PacketPayload.ReconnectRequest(sessionToken, sessionId, id)), relayAddr);
        PacketPayload.ConnectAccept accept = awaitAccept(id);
        sessionToken = accept.token();
        lastPingMs = System.currentTimeMillis();
        forceRunning();
        logger.info("Reconnected as client " + (id & 0xFF));
        return true;
    }

    /**
     * Sends a game packet.
     *
     * @param payload    payload bytes, at most the session's {@code maxPacketSize}
     *                   once SESSION_CONFIG
     *                   has arrived
     * @param packetType type byte, {@code 0x10}–{@code 0xFF}
     * @param destId     destination: 0 broadcasts to the whole session, 1 is the
     *                   host, 2–254 a client
     * @return the packet's sequence number (0–65535)
     * @throws IOException if the send fails
     */
    public int sendPacket(byte[] payload, byte packetType, byte destId) throws IOException {
        NeonPacket pkt = buildGamePacket(payload, packetType, destId);
        socket.sendPacket(pkt, relayAddr);
        return Short.toUnsignedInt(pkt.header().sequence());
    }

    /**
     * Sends a game packet to one peer and resends it until the peer acknowledges it
     * with
     * {@code acknowledgePacket}. If it is never acknowledged, the delivery failed
     * callback fires.
     *
     * @param destId destination: 1 is the host, 2–254 a client
     * @return the packet's sequence number (0–65535)
     * @throws IOException if the send fails
     */
    public int sendReliablePacket(byte[] payload, byte packetType, byte destId) throws IOException {
        if (destId == 0)
            throw new IllegalArgumentException("Reliable packets need a single destination (1-254)");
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
        requireConnected();
        socket.sendPacket(NeonPacket.create(PacketType.ACK, nextSeq(), myId(), senderId,
                new PacketPayload.Ack(List.of((short) sequence))), relayAddr);
        return duplicates.firstTime(senderId, sequence);
    }

    private NeonPacket buildGamePacket(byte[] payload, byte packetType, byte destId) {
        requireConnected();
        if ((packetType & 0xFF) < 0x10)
            throw new IllegalArgumentException("Game packet types must be >= 0x10");
        if ((destId & 0xFF) == 255)
            throw new IllegalArgumentException("Invalid destination: 255");
        PacketPayload.SessionConfig sc = sessionConfig;
        if (sc != null && payload.length > sc.maxPacketSize())
            throw new IllegalArgumentException("Payload of " + payload.length + " bytes exceeds maxPacketSize "
                    + sc.maxPacketSize());
        return new NeonPacket(PacketHeader.create(packetType, nextSeq(), myId(), destId),
                new PacketPayload.GamePacket(payload));
    }

    private void requireConnected() {
        if (clientId == null)
            throw new IllegalStateException("Not connected");
    }

    /** Called with every PONG received. */
    public void setPongCallback(Consumer<PacketPayload.Pong> cb) {
        this.pongCallback = cb;
    }

    /**
     * Called with the session parameters when the host sends SESSION_CONFIG (after
     * it is ACKed).
     */
    public void setSessionConfigCallback(Consumer<PacketPayload.SessionConfig> cb) {
        this.sessionConfigCallback = cb;
    }

    /** Called with the host's game packet type registry. */
    public void setPacketTypeRegistryCallback(Consumer<PacketPayload.PacketTypeRegistry> cb) {
        this.packetTypeRegistryCallback = cb;
    }

    /**
     * Called for every game packet (type {@code >= 0x10}) addressed to this client.
     */
    public void setUnhandledPacketCallback(GamePacketHandler cb) {
        this.unhandledPacketCallback = cb;
    }

    /**
     * Called with the client ID of a peer that disconnected; 1 means the host left
     * and the session ended.
     */
    public void setDisconnectCallback(Consumer<Byte> cb) {
        this.disconnectCallback = cb;
    }

    /**
     * Called with the sequence number of a reliable packet that was never
     * acknowledged.
     */
    public void setDeliveryFailedCallback(Consumer<Integer> cb) {
        this.deliveryFailedCallback = cb;
    }

    /**
     * The client ID assigned by the host, or {@code null} before the first
     * successful connect.
     */
    public Byte getClientId() {
        return clientId;
    }

    /**
     * The last SESSION_CONFIG received, or {@code null} if none has arrived yet.
     */
    public PacketPayload.SessionConfig getSessionConfig() {
        return sessionConfig;
    }

    /** Returns the local address of the client's socket. */
    public InetSocketAddress getLocalAddress() throws IOException {
        return socket.getLocalAddress();
    }

    private byte myId() {
        Byte id = clientId;
        return id != null ? id : 0;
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
