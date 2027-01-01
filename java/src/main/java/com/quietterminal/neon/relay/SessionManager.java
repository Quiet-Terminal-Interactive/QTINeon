package com.quietterminal.neon.relay;

import java.net.SocketAddress;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

/**
 * Relay-side session membership. Each member is a host (client ID 1) or a
 * client (2–254) bound to
 * one address. Accessed only from the relay loop thread.
 */
final class SessionManager {

    /** One session member. */
    static final class Peer {
        final int sessionId;
        final byte clientId;
        final SocketAddress address;
        long lastSeenMs;

        Peer(int sessionId, byte clientId, SocketAddress address, long now) {
            this.sessionId = sessionId;
            this.clientId = clientId;
            this.address = address;
            this.lastSeenMs = now;
        }

        boolean isHost() {
            return clientId == 1;
        }
    }

    private final Map<Integer, Map<Byte, Peer>> sessions = new HashMap<>();
    private final Map<SocketAddress, Peer> byAddress = new HashMap<>();

    boolean hasSession(int sessionId) {
        return sessions.containsKey(sessionId);
    }

    Peer host(int sessionId) {
        Map<Byte, Peer> members = sessions.get(sessionId);
        return members == null ? null : members.get((byte) 1);
    }

    Peer member(int sessionId, byte clientId) {
        Map<Byte, Peer> members = sessions.get(sessionId);
        return members == null ? null : members.get(clientId);
    }

    Peer peerAt(SocketAddress address) {
        return byAddress.get(address);
    }

    /** Members of {@code sessionId} ordered by client ID. */
    List<Peer> members(int sessionId) {
        Map<Byte, Peer> members = sessions.get(sessionId);
        if (members == null)
            return List.of();
        TreeMap<Integer, Peer> ordered = new TreeMap<>();
        for (Peer p : members.values())
            ordered.put(p.clientId & 0xFF, p);
        return new ArrayList<>(ordered.values());
    }

    int clientCount(int sessionId) {
        Map<Byte, Peer> members = sessions.get(sessionId);
        if (members == null)
            return 0;
        return members.size() - (members.containsKey((byte) 1) ? 1 : 0);
    }

    int totalClients() {
        int total = 0;
        for (int sessionId : sessions.keySet())
            total += clientCount(sessionId);
        return total;
    }

    void registerHost(int sessionId, SocketAddress address, long now) {
        Map<Byte, Peer> members = new HashMap<>();
        Peer host = new Peer(sessionId, (byte) 1, address, now);
        members.put((byte) 1, host);
        sessions.put(sessionId, members);
        byAddress.put(address, host);
    }

    /**
     * Binds {@code clientId} in {@code sessionId} to {@code address}, replacing any
     * previous binding
     * of that ID and any other membership held by that address.
     */
    void bind(int sessionId, byte clientId, SocketAddress address, long now) {
        Map<Byte, Peer> members = sessions.get(sessionId);
        if (members == null)
            return;
        Peer atAddress = byAddress.get(address);
        if (atAddress != null)
            remove(atAddress);
        Peer previous = members.get(clientId);
        if (previous != null)
            remove(previous);
        Peer peer = new Peer(sessionId, clientId, address, now);
        members.put(clientId, peer);
        byAddress.put(address, peer);
    }

    /**
     * Removes one member. Removing a host leaves the session; use
     * {@link #removeSession}.
     */
    void remove(Peer peer) {
        Map<Byte, Peer> members = sessions.get(peer.sessionId);
        if (members != null && members.get(peer.clientId) == peer)
            members.remove(peer.clientId);
        if (byAddress.get(peer.address) == peer)
            byAddress.remove(peer.address);
    }

    /** Removes the session and returns its former members. */
    List<Peer> removeSession(int sessionId) {
        List<Peer> members = members(sessionId);
        sessions.remove(sessionId);
        for (Peer p : members) {
            if (byAddress.get(p.address) == p)
                byAddress.remove(p.address);
        }
        return members;
    }

    void touch(SocketAddress address, long now) {
        Peer peer = byAddress.get(address);
        if (peer != null)
            peer.lastSeenMs = now;
    }

    /**
     * Members silent for longer than {@code thresholdMs}: stale hosts first, then
     * stale clients.
     */
    List<Peer> stalePeers(long now, long thresholdMs) {
        List<Peer> hosts = new ArrayList<>();
        List<Peer> clients = new ArrayList<>();
        for (int sessionId : new ArrayList<>(sessions.keySet())) {
            for (Peer p : members(sessionId)) {
                if (now - p.lastSeenMs > thresholdMs)
                    (p.isHost() ? hosts : clients).add(p);
            }
        }
        hosts.addAll(clients);
        return hosts;
    }
}
