package com.quietterminal.neon.relay;

import com.quietterminal.neon.core.AbstractLifecycle;
import com.quietterminal.neon.core.NeonConfig;
import com.quietterminal.neon.core.NeonPacket;
import com.quietterminal.neon.core.NeonSocket;
import com.quietterminal.neon.core.PacketHeader;
import com.quietterminal.neon.core.PacketPayload;
import com.quietterminal.neon.core.PacketType;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.SocketAddress;
import java.util.ArrayDeque;
import java.util.HashMap;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.logging.Level;
import java.util.logging.Logger;

/**
 * UDP relay server for the Neon multiplayer protocol.
 *
 * <p>
 * A {@code NeonRelay} routes packets between session hosts and clients. It
 * manages session
 * membership, enforces per-source rate limits, mediates the connect and
 * reconnect handshakes, and
 * evicts silent peers. It never interprets game packets. The exact behaviour is
 * specified in
 * ARCHITECTURE.md and is identical in every QTI Neon implementation.
 *
 * <pre>{@code
 * NeonRelay relay = new NeonRelay("0.0.0.0", NeonConfig.defaults());
 * Thread.ofVirtual().start(relay::startAndRun);
 * }</pre>
 *
 * <p>
 * Subclasses can intercept packets by overriding
 * {@link #onPacket(NeonPacket, SocketAddress)} and
 * reply with {@link #send(NeonPacket, SocketAddress)}.
 */
public class NeonRelay extends AbstractLifecycle implements AutoCloseable {

    private static final Logger logger = Logger.getLogger(NeonRelay.class.getName());

    private record PendingConnection(int sessionId, long requestedAtMs) {
    }

    private record PendingReconnect(int sessionId, byte clientId, SocketAddress address, long requestedAtMs) {
    }

    private final NeonSocket socket;
    private final NeonConfig config;
    private final SessionManager sessions = new SessionManager();
    private final Map<SocketAddress, RateLimiter> rateLimiters = new HashMap<>();
    private final Map<SocketAddress, PendingConnection> pendingConnections = new LinkedHashMap<>();
    private final Map<Integer, ArrayDeque<SocketAddress>> pendingBySession = new HashMap<>();
    private final Map<String, PendingReconnect> pendingReconnects = new LinkedHashMap<>();
    private long lastCleanupMs = System.currentTimeMillis();

    /**
     * Creates a relay bound to {@code bindAddress} on
     * {@link NeonConfig#getRelayPort()}.
     *
     * @param bindAddress IP address or host name to bind, e.g. {@code "0.0.0.0"}
     * @param config      protocol configuration
     * @throws IOException if the socket cannot be bound
     */
    public NeonRelay(String bindAddress, NeonConfig config) throws IOException {
        this.config = config;
        this.socket = new NeonSocket(new InetSocketAddress(bindAddress, config.getRelayPort()), config);
    }

    @Override
    protected void doStart() {
        if (config.isDtlsEnabled())
            socket.enableServerDtls(config.getSslContext());
        logger.info("NeonRelay started on port " + config.getRelayPort());
    }

    @Override
    protected void doStop() throws IOException {
        socket.close();
    }

    /**
     * Starts the relay and runs the packet loop until {@link #stop()} is called.
     * Intended to run on a
     * dedicated thread.
     *
     * @throws Exception if startup fails
     */
    public void startAndRun() throws Exception {
        start();
        run();
    }

    private void run() {
        while (isRunning()) {
            try {
                processPackets();
                performCleanup(System.currentTimeMillis());
                Thread.sleep(config.getRelayMainLoopSleepMs());
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                break;
            } catch (IOException e) {
                if (!socket.isClosed())
                    logger.warning("IO error in relay loop: " + e.getMessage());
                break;
            } catch (RuntimeException e) {
                logger.log(Level.WARNING, "Unexpected error in relay loop; continuing", e);
            }
        }
    }

    private void processPackets() throws IOException {
        NeonSocket.ReceivedNeonPacket received;
        while ((received = socket.receivePacket()) != null) {
            SocketAddress source = received.source();
            long now = System.currentTimeMillis();
            RateLimiter limiter = rateLimiters.get(source);
            if (limiter == null) {
                if (rateLimiters.size() >= config.getMaxRateLimiters()) {
                    logger.fine(() -> "Rate limiter capacity reached; packet discarded from " + source);
                    continue;
                }
                limiter = new RateLimiter(config.getMaxPacketsPerSecond(), now);
                rateLimiters.put(source, limiter);
            }
            if (!limiter.allowPacket(now)) {
                logger.fine(() -> "Rate limited: " + source);
                continue;
            }
            sessions.touch(source, now);
            handlePacket(received.packet(), source, now);
        }
    }

    /**
     * Called for every packet that passes rate limiting, before the relay's default
     * handling. The
     * default implementation does nothing.
     *
     * @param packet the received packet
     * @param source the address it came from
     * @return {@code true} to consume the packet and skip default handling
     * @throws IOException if sending a reply fails
     */
    protected boolean onPacket(NeonPacket packet, SocketAddress source) throws IOException {
        return false;
    }

    /**
     * Sends a packet to {@code dest}, encrypting it if a DTLS session with that
     * address exists.
     *
     * @throws IOException if the send fails
     */
    protected void send(NeonPacket packet, SocketAddress dest) throws IOException {
        socket.sendPacket(packet, dest);
    }

    private void handlePacket(NeonPacket packet, SocketAddress source, long now) throws IOException {
        if (onPacket(packet, source))
            return;
        PacketHeader header = packet.header();
        switch (packet.payload()) {
            case PacketPayload.HostRegister req -> handleHostRegister(req, source, now);
            case PacketPayload.ConnectRequest req -> handleConnectRequest(req, header, source, now);
            case PacketPayload.ConnectAccept accept -> handleConnectAccept(accept, header, source, now);
            case PacketPayload.ConnectDeny deny -> handleConnectDeny(deny, header, source);
            case PacketPayload.ReconnectRequest req -> handleReconnectRequest(req, header, source, now);
            case PacketPayload.DisconnectNotice ignored -> handleDisconnectNotice(header, source);
            default -> routePacket(packet, source);
        }
    }

    private void handleHostRegister(PacketPayload.HostRegister req, SocketAddress source, long now)
            throws IOException {
        int sessionId = req.sessionId();
        if (sessionId <= 0) {
            logger.warning("Rejected HOST_REGISTER: invalid sessionId=" + sessionId);
            return;
        }
        SessionManager.Peer existing = sessions.host(sessionId);
        if (existing != null && !existing.address.equals(source)) {
            sendDeny(source, "Session already exists");
            return;
        }
        if (existing == null) {
            SessionManager.Peer other = sessions.peerAt(source);
            if (other != null)
                removeMember(other, (short) 0);
            sessions.registerHost(sessionId, source, now);
            logger.info("Host registered for session " + sessionId + " from " + source);
        }
        socket.sendPacket(NeonPacket.create(PacketType.CONNECT_ACCEPT, (short) 0, (byte) 0, (byte) 1,
                new PacketPayload.ConnectAccept((byte) 1, sessionId, req.hostToken())), source);
    }

    private void handleConnectRequest(PacketPayload.ConnectRequest req, PacketHeader header,
            SocketAddress source, long now) throws IOException {
        if (isHostAddress(source))
            return;
        int sessionId = req.sessionId();
        SessionManager.Peer host = sessions.host(sessionId);
        if (host == null) {
            sendDeny(source, "Session not found");
            return;
        }
        if (pendingConnections.containsKey(source))
            return;
        if (sessions.totalClients() >= config.getMaxTotalConnections()) {
            sendDeny(source, "Relay full");
            return;
        }
        if (sessions.clientCount(sessionId) >= config.getMaxClientsPerSession()) {
            sendDeny(source, "Session full");
            return;
        }
        if (pendingConnections.size() >= config.getMaxPendingConnections()) {
            sendDeny(source, "Relay busy");
            return;
        }
        pendingConnections.put(source, new PendingConnection(sessionId, now));
        pendingBySession.computeIfAbsent(sessionId, k -> new ArrayDeque<>()).addLast(source);
        socket.sendPacket(NeonPacket.create(PacketType.CONNECT_REQUEST, header.sequence(), (byte) 0,
                (byte) 1, req), host.address);
    }

    private void handleConnectAccept(PacketPayload.ConnectAccept accept, PacketHeader header,
            SocketAddress source, long now) throws IOException {
        int sessionId = accept.sessionId();
        byte clientId = accept.clientId();
        SessionManager.Peer host = sessions.host(sessionId);
        if (host == null || !host.address.equals(source)) {
            logger.fine(() -> "Ignoring CONNECT_ACCEPT from non-host " + source);
            return;
        }
        int cid = clientId & 0xFF;
        if (cid < 2 || cid > 254)
            return;
        NeonPacket forward = NeonPacket.create(PacketType.CONNECT_ACCEPT, header.sequence(), (byte) 1,
                clientId, accept);

        PendingReconnect reconnect = pendingReconnects.remove(reconnectKey(sessionId, clientId));
        if (reconnect != null) {
            sessions.bind(sessionId, clientId, reconnect.address(), now);
            socket.sendPacket(forward, reconnect.address());
            logger.info("Reconnect confirmed: client " + cid + " session " + sessionId);
            return;
        }

        SocketAddress clientAddr = popPending(sessionId);
        if (clientAddr == null) {
            logger.warning("CONNECT_ACCEPT for session " + sessionId + " but no pending clients");
            return;
        }
        sessions.bind(sessionId, clientId, clientAddr, now);
        socket.sendPacket(forward, clientAddr);
        logger.info("Client " + cid + " joined session " + sessionId);
    }

    private void handleConnectDeny(PacketPayload.ConnectDeny deny, PacketHeader header, SocketAddress source)
            throws IOException {
        SessionManager.Peer sender = sessions.peerAt(source);
        if (sender == null || !sender.isHost())
            return;
        int sessionId = sender.sessionId;
        int dest = header.destinationId() & 0xFF;
        if (dest >= 2 && dest <= 254) {
            PendingReconnect reconnect = pendingReconnects.remove(reconnectKey(sessionId, header.destinationId()));
            if (reconnect != null) {
                socket.sendPacket(NeonPacket.create(PacketType.CONNECT_DENY, header.sequence(), (byte) 1,
                        header.destinationId(), deny), reconnect.address());
                return;
            }
        }
        SocketAddress clientAddr = popPending(sessionId);
        if (clientAddr != null) {
            socket.sendPacket(NeonPacket.create(PacketType.CONNECT_DENY, header.sequence(), (byte) 1, (byte) 0,
                    deny), clientAddr);
        }
    }

    private void handleReconnectRequest(PacketPayload.ReconnectRequest req, PacketHeader header,
            SocketAddress source, long now) throws IOException {
        if (isHostAddress(source))
            return;
        int sessionId = req.sessionId();
        SessionManager.Peer host = sessions.host(sessionId);
        if (host == null) {
            sendDeny(source, "Session not found");
            return;
        }
        String key = reconnectKey(sessionId, req.previousClientId());
        boolean isNew = !pendingReconnects.containsKey(key);
        if (isNew && pendingReconnects.size() >= config.getMaxPendingConnections()) {
            sendDeny(source, "Relay busy");
            return;
        }
        pendingReconnects.put(key, new PendingReconnect(sessionId, req.previousClientId(), source, now));
        if (isNew) {
            socket.sendPacket(NeonPacket.create(PacketType.RECONNECT_REQUEST, header.sequence(),
                    req.previousClientId(), (byte) 1, req), host.address);
        }
    }

    private void handleDisconnectNotice(PacketHeader header, SocketAddress source) throws IOException {
        SessionManager.Peer peer = sessions.peerAt(source);
        if (peer != null)
            removeMember(peer, header.sequence());
        PendingConnection pending = pendingConnections.remove(source);
        if (pending != null) {
            ArrayDeque<SocketAddress> queue = pendingBySession.get(pending.sessionId());
            if (queue != null) {
                queue.remove(source);
                if (queue.isEmpty())
                    pendingBySession.remove(pending.sessionId());
            }
        }
        pendingReconnects.values().removeIf(r -> r.address().equals(source));
        rateLimiters.remove(source);
        socket.removeDtlsSession(source);
    }

    private void routePacket(NeonPacket packet, SocketAddress source) throws IOException {
        SessionManager.Peer sender = sessions.peerAt(source);
        if (sender == null) {
            logger.fine(() -> "Unroutable from " + source + ": not in any session");
            return;
        }
        PacketHeader header = packet.header();
        if (header.clientId() != sender.clientId) {
            logger.fine(() -> "Dropped packet with spoofed sender ID from " + source);
            return;
        }
        byte type = header.packetType();
        if ((type == PacketType.SESSION_CONFIG.getValue() || type == PacketType.PACKET_TYPE_REGISTRY.getValue())
                && !sender.isHost())
            return;
        if (packet.payload() instanceof PacketPayload.Ping ping && header.destinationId() == 0) {
            socket.sendPacket(NeonPacket.create(PacketType.PONG, (short) 0, (byte) 0, sender.clientId,
                    new PacketPayload.Pong(ping.timestamp())), source);
            return;
        }
        byte[] bytes = packet.toBytes();
        if (header.destinationId() == 0) {
            for (SessionManager.Peer member : sessions.members(sender.sessionId)) {
                if (member != sender)
                    socket.send(bytes, member.address);
            }
            return;
        }
        SessionManager.Peer dest = sessions.member(sender.sessionId, header.destinationId());
        if (dest == null || dest == sender) {
            logger.fine(() -> "Unroutable from " + source + ": destination "
                    + (header.destinationId() & 0xFF) + " not found");
            return;
        }
        socket.send(bytes, dest.address);
    }

    /**
     * Removes a member and tells the rest of its session with a DISCONNECT_NOTICE
     * sent on its behalf.
     * Removing a host ends the session for everyone.
     */
    private void removeMember(SessionManager.Peer peer, short sequence) throws IOException {
        byte[] notice = NeonPacket.create(PacketType.DISCONNECT_NOTICE, sequence, peer.clientId, (byte) 0,
                new PacketPayload.DisconnectNotice()).toBytes();
        List<SessionManager.Peer> members = sessions.members(peer.sessionId);
        if (peer.isHost()) {
            sessions.removeSession(peer.sessionId);
            pendingBySession.remove(peer.sessionId);
            pendingConnections.values().removeIf(p -> p.sessionId() == peer.sessionId);
            pendingReconnects.values().removeIf(r -> r.sessionId() == peer.sessionId);
            logger.info("Session " + peer.sessionId + " closed");
        } else {
            sessions.remove(peer);
            logger.info("Client " + (peer.clientId & 0xFF) + " left session " + peer.sessionId);
        }
        for (SessionManager.Peer member : members) {
            if (member != peer)
                socket.send(notice, member.address);
        }
    }

    private boolean isHostAddress(SocketAddress address) {
        SessionManager.Peer peer = sessions.peerAt(address);
        return peer != null && peer.isHost();
    }

    private SocketAddress popPending(int sessionId) {
        ArrayDeque<SocketAddress> queue = pendingBySession.get(sessionId);
        if (queue == null)
            return null;
        SocketAddress addr = queue.pollFirst();
        if (queue.isEmpty())
            pendingBySession.remove(sessionId);
        if (addr != null)
            pendingConnections.remove(addr);
        return addr;
    }

    private static String reconnectKey(int sessionId, byte clientId) {
        return sessionId + ":" + (clientId & 0xFF);
    }

    private void sendDeny(SocketAddress dest, String reason) throws IOException {
        socket.sendPacket(NeonPacket.create(PacketType.CONNECT_DENY, (short) 0, (byte) 0, (byte) 0,
                new PacketPayload.ConnectDeny(reason)), dest);
    }

    private void performCleanup(long now) throws IOException {
        if (now - lastCleanupMs < config.getRelayCleanupIntervalMs())
            return;
        lastCleanupMs = now;
        long timeout = config.getRelayClientTimeoutMs();
        socket.expireDtlsSessions(timeout);

        for (SessionManager.Peer peer : sessions.stalePeers(now, timeout)) {
            if (sessions.peerAt(peer.address) == peer) {
                logger.info("Evicting silent " + (peer.isHost() ? "host" : "client " + (peer.clientId & 0xFF))
                        + " of session " + peer.sessionId);
                removeMember(peer, (short) 0);
            }
        }

        Iterator<Map.Entry<SocketAddress, PendingConnection>> it = pendingConnections.entrySet().iterator();
        while (it.hasNext()) {
            Map.Entry<SocketAddress, PendingConnection> e = it.next();
            if (now - e.getValue().requestedAtMs() > timeout) {
                it.remove();
                ArrayDeque<SocketAddress> queue = pendingBySession.get(e.getValue().sessionId());
                if (queue != null) {
                    queue.remove(e.getKey());
                    if (queue.isEmpty())
                        pendingBySession.remove(e.getValue().sessionId());
                }
            }
        }
        pendingReconnects.values().removeIf(r -> now - r.requestedAtMs() > timeout);
        rateLimiters.values().removeIf(l -> now - l.lastAccessMs() > timeout);
    }

    /** Returns the local address the relay is bound to. */
    public InetSocketAddress getLocalAddress() throws IOException {
        return socket.getLocalAddress();
    }

    @Override
    public void close() throws Exception {
        if (isRunning())
            stop();
        else if (!socket.isClosed())
            socket.close();
    }
}
