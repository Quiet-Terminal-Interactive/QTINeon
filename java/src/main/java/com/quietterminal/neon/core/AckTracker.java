package com.quietterminal.neon.core;

import java.util.ArrayList;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Tracks packets that are waiting for an ACK and decides when to resend them.
 * Used by
 * {@code NeonHost} for {@code SESSION_CONFIG} delivery and by hosts and clients
 * for reliable game
 * packets. Thread-safe.
 *
 * <p>
 * A tracked packet is resent each time {@code timeoutMs} passes without an ACK.
 * After
 * {@code maxRetries} resends, the next timeout reports it as failed and stops
 * tracking it.
 */
public final class AckTracker {

    /**
     * What {@link #process(long)} decided: packets to resend now and sequences that
     * failed.
     */
    public record Result(List<NeonPacket> resend, List<Integer> failed) {
    }

    private static final class Entry {
        final NeonPacket packet;
        final byte destinationId;
        long sentAtMs;
        int retries;

        Entry(NeonPacket packet, byte destinationId, long sentAtMs) {
            this.packet = packet;
            this.destinationId = destinationId;
            this.sentAtMs = sentAtMs;
        }
    }

    private final long timeoutMs;
    private final int maxRetries;
    private final Map<Integer, Entry> pending = new LinkedHashMap<>();

    public AckTracker(long timeoutMs, int maxRetries) {
        this.timeoutMs = timeoutMs;
        this.maxRetries = maxRetries;
    }

    /**
     * Starts tracking {@code packet}, which was just sent. Its header sequence
     * identifies it.
     */
    public synchronized void track(NeonPacket packet, long now) {
        int seq = Short.toUnsignedInt(packet.header().sequence());
        pending.put(seq, new Entry(packet, packet.header().destinationId(), now));
    }

    /**
     * Stops tracking {@code sequence}. Returns {@code true} if it was being
     * tracked.
     */
    public synchronized boolean acknowledge(int sequence) {
        return pending.remove(sequence & 0xFFFF) != null;
    }

    /** Stops tracking every packet addressed to {@code destinationId}. */
    public synchronized void forgetDestination(byte destinationId) {
        pending.values().removeIf(e -> e.destinationId == destinationId);
    }

    /**
     * Returns the packets due for a resend (marking them resent) and the sequences
     * that failed.
     */
    public synchronized Result process(long now) {
        List<NeonPacket> resend = new ArrayList<>();
        List<Integer> failed = new ArrayList<>();
        Iterator<Map.Entry<Integer, Entry>> it = pending.entrySet().iterator();
        while (it.hasNext()) {
            Map.Entry<Integer, Entry> e = it.next();
            Entry entry = e.getValue();
            if (now - entry.sentAtMs < timeoutMs)
                continue;
            if (entry.retries >= maxRetries) {
                failed.add(e.getKey());
                it.remove();
            } else {
                entry.retries++;
                entry.sentAtMs = now;
                resend.add(entry.packet);
            }
        }
        return new Result(resend, failed);
    }

    /** Returns {@code true} while any packet is waiting for an ACK. */
    public synchronized boolean hasPending() {
        return !pending.isEmpty();
    }

    /** Stops tracking everything. */
    public synchronized void clear() {
        pending.clear();
    }
}
