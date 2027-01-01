package com.quietterminal.neon.relay;

/**
 * Per-source token bucket. The bucket holds {@code maxTokensPerSecond} tokens
 * and is refilled to full
 * once at least one second has passed since the last refill; each accepted
 * packet takes one token.
 */
final class RateLimiter {

    private final int maxTokens;
    private int tokens;
    private long lastRefillMs;
    private long lastAccessMs;

    RateLimiter(int maxTokensPerSecond, long now) {
        this.maxTokens = maxTokensPerSecond;
        this.tokens = maxTokensPerSecond;
        this.lastRefillMs = now;
        this.lastAccessMs = now;
    }

    /** Takes a token if one is available. */
    boolean allowPacket(long now) {
        lastAccessMs = now;
        if (now - lastRefillMs >= 1000) {
            tokens = maxTokens;
            lastRefillMs = now;
        }
        if (tokens > 0) {
            tokens--;
            return true;
        }
        return false;
    }

    long lastAccessMs() {
        return lastAccessMs;
    }
}
