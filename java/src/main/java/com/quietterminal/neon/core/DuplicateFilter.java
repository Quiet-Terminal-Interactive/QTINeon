package com.quietterminal.neon.core;

import java.util.ArrayDeque;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Map;

/**
 * Remembers the last {@value #WINDOW} sequence numbers acknowledged for each
 * sender, so a reliable
 * packet that is resent after its ACK was lost is recognised as a duplicate.
 * Thread-safe.
 */
public final class DuplicateFilter {

    /** How many sequence numbers are remembered per sender. */
    public static final int WINDOW = 1024;

    private static final class Window {
        final HashSet<Integer> seen = new HashSet<>();
        final ArrayDeque<Integer> order = new ArrayDeque<>();
    }

    private final Map<Byte, Window> windows = new HashMap<>();

    /**
     * Records ({@code senderId}, {@code sequence}). Returns {@code true} the first
     * time it is seen.
     */
    public synchronized boolean firstTime(byte senderId, int sequence) {
        int seq = sequence & 0xFFFF;
        Window w = windows.computeIfAbsent(senderId, k -> new Window());
        if (!w.seen.add(seq))
            return false;
        w.order.addLast(seq);
        if (w.order.size() > WINDOW)
            w.seen.remove(w.order.pollFirst());
        return true;
    }

    /**
     * Forgets everything recorded for {@code senderId}, e.g. when its client ID is
     * reassigned.
     */
    public synchronized void forget(byte senderId) {
        windows.remove(senderId);
    }
}
