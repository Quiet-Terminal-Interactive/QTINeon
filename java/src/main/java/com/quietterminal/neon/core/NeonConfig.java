package com.quietterminal.neon.core;

import javax.net.ssl.SSLContext;

/**
 * Immutable configuration shared by {@code NeonRelay}, {@code NeonHost} and
 * {@code NeonClient}.
 *
 * <p>
 * Obtain defaults with {@link #defaults()} or customise with
 * {@link #builder()}. Every QTI Neon
 * implementation has the same options with the same defaults and validation
 * rules; see
 * CONFIGURATION.md. All durations are in milliseconds.
 *
 * <p>
 * One instance can be shared by several components, except when DTLS is
 * enabled: the relay needs a
 * server {@link SSLContext} and hosts and clients need a client one.
 */
public final class NeonConfig {

    private final int bufferSize;
    private final boolean enforceBufferSize;
    private final int relayPort;
    private final int relayCleanupIntervalMs;
    private final int relayClientTimeoutMs;
    private final int relayMainLoopSleepMs;
    private final int maxPendingConnections;
    private final int maxRateLimiters;
    private final int maxPacketsPerSecond;
    private final int maxClientsPerSession;
    private final int maxTotalConnections;
    private final int hostAckTimeoutMs;
    private final int hostMaxAckRetries;
    private final int hostSessionTokenTimeoutMs;
    private final int hostGracefulShutdownTimeoutMs;
    private final int hostProcessingLoopSleepMs;
    private final int hostPingIntervalMs;
    private final short hostSessionTickRate;
    private final short hostSessionMaxPacketSize;
    private final int clientConnectionTimeoutMs;
    private final int clientPingIntervalMs;
    private final int clientInitialReconnectDelayMs;
    private final int clientMaxReconnectDelayMs;
    private final int clientMaxReconnectAttempts;
    private final int clientProcessingLoopSleepMs;
    private final int reliablePacketTimeoutMs;
    private final int reliablePacketMaxRetries;
    private final SSLContext sslContext;

    private NeonConfig(Builder b) {
        this.bufferSize = b.bufferSize;
        this.enforceBufferSize = b.enforceBufferSize;
        this.relayPort = b.relayPort;
        this.relayCleanupIntervalMs = b.relayCleanupIntervalMs;
        this.relayClientTimeoutMs = b.relayClientTimeoutMs;
        this.relayMainLoopSleepMs = b.relayMainLoopSleepMs;
        this.maxPendingConnections = b.maxPendingConnections;
        this.maxRateLimiters = b.maxRateLimiters;
        this.maxPacketsPerSecond = b.maxPacketsPerSecond;
        this.maxClientsPerSession = b.maxClientsPerSession;
        this.maxTotalConnections = b.maxTotalConnections;
        this.hostAckTimeoutMs = b.hostAckTimeoutMs;
        this.hostMaxAckRetries = b.hostMaxAckRetries;
        this.hostSessionTokenTimeoutMs = b.hostSessionTokenTimeoutMs;
        this.hostGracefulShutdownTimeoutMs = b.hostGracefulShutdownTimeoutMs;
        this.hostProcessingLoopSleepMs = b.hostProcessingLoopSleepMs;
        this.hostPingIntervalMs = b.hostPingIntervalMs;
        this.hostSessionTickRate = b.hostSessionTickRate;
        this.hostSessionMaxPacketSize = b.hostSessionMaxPacketSize;
        this.clientConnectionTimeoutMs = b.clientConnectionTimeoutMs;
        this.clientPingIntervalMs = b.clientPingIntervalMs;
        this.clientInitialReconnectDelayMs = b.clientInitialReconnectDelayMs;
        this.clientMaxReconnectDelayMs = b.clientMaxReconnectDelayMs;
        this.clientMaxReconnectAttempts = b.clientMaxReconnectAttempts;
        this.clientProcessingLoopSleepMs = b.clientProcessingLoopSleepMs;
        this.reliablePacketTimeoutMs = b.reliablePacketTimeoutMs;
        this.reliablePacketMaxRetries = b.reliablePacketMaxRetries;
        this.sslContext = b.sslContext;
    }

    /** Returns a configuration with every option at its default. */
    public static NeonConfig defaults() {
        return new Builder().build();
    }

    /** Returns a builder initialised with the defaults. */
    public static Builder builder() {
        return new Builder();
    }

    /**
     * Maximum UDP datagram size in bytes that is accepted when
     * {@link #isEnforceBufferSize()} is true. Default 65535.
     */
    public int getBufferSize() {
        return bufferSize;
    }

    /**
     * If true, received datagrams longer than {@link #getBufferSize()} are
     * discarded. If false, datagrams of any size up to 65535 bytes are accepted.
     * Default true.
     */
    public boolean isEnforceBufferSize() {
        return enforceBufferSize;
    }

    /** UDP port the relay binds to. 0 picks an ephemeral port. Default 7777. */
    public int getRelayPort() {
        return relayPort;
    }

    /**
     * How often the relay evicts stale peers, pending requests and rate limiters
     * (ms). Default 5000.
     */
    public int getRelayCleanupIntervalMs() {
        return relayCleanupIntervalMs;
    }

    /**
     * How long a peer, pending connection or rate limiter may be silent before the
     * relay evicts it (ms). Default 15000.
     */
    public int getRelayClientTimeoutMs() {
        return relayClientTimeoutMs;
    }

    /** Sleep between relay loop iterations (ms). Default 1. */
    public int getRelayMainLoopSleepMs() {
        return relayMainLoopSleepMs;
    }

    /**
     * Maximum connection requests, and separately reconnect requests, the relay
     * holds while waiting for hosts. Default 64.
     */
    public int getMaxPendingConnections() {
        return maxPendingConnections;
    }

    /**
     * Maximum number of source addresses the relay tracks for rate limiting.
     * Packets from new sources are dropped when full. Default 1024.
     */
    public int getMaxRateLimiters() {
        return maxRateLimiters;
    }

    /**
     * Maximum packets per second the relay accepts from one source address. Default
     * 100.
     */
    public int getMaxPacketsPerSecond() {
        return maxPacketsPerSecond;
    }

    /**
     * Maximum connected clients in one session, enforced by both the relay and the
     * host. Default 32.
     */
    public int getMaxClientsPerSession() {
        return maxClientsPerSession;
    }

    /** Maximum connected clients across all sessions on one relay. Default 1024. */
    public int getMaxTotalConnections() {
        return maxTotalConnections;
    }

    /**
     * How long the host waits for a SESSION_CONFIG acknowledgement before resending
     * it (ms). Default 2000.
     */
    public int getHostAckTimeoutMs() {
        return hostAckTimeoutMs;
    }

    /**
     * How many times the host resends an unacknowledged SESSION_CONFIG. Default 5.
     */
    public int getHostMaxAckRetries() {
        return hostMaxAckRetries;
    }

    /**
     * How long a disconnected client's reconnect token stays valid (ms). Default
     * 300000.
     */
    public int getHostSessionTokenTimeoutMs() {
        return hostSessionTokenTimeoutMs;
    }

    /**
     * How long {@code NeonHost.stop()} waits for outstanding acknowledgements (ms).
     * Default 3000.
     */
    public int getHostGracefulShutdownTimeoutMs() {
        return hostGracefulShutdownTimeoutMs;
    }

    /** Sleep between host loop iterations (ms). Default 10. */
    public int getHostProcessingLoopSleepMs() {
        return hostProcessingLoopSleepMs;
    }

    /**
     * How often the host pings the relay to keep its session registered (ms).
     * Default 5000.
     */
    public int getHostPingIntervalMs() {
        return hostPingIntervalMs;
    }

    /** Tick rate advertised to clients in SESSION_CONFIG. Default 60. */
    public short getHostSessionTickRate() {
        return hostSessionTickRate;
    }

    /**
     * Maximum game packet payload size in bytes, advertised to clients and enforced
     * on send. Default 1200.
     */
    public short getHostSessionMaxPacketSize() {
        return hostSessionMaxPacketSize;
    }

    /**
     * Timeout for the DTLS handshake, relay registration, connect and each
     * reconnect attempt (ms). Default 5000.
     */
    public int getClientConnectionTimeoutMs() {
        return clientConnectionTimeoutMs;
    }

    /** How often a client pings the host (ms). Default 5000. */
    public int getClientPingIntervalMs() {
        return clientPingIntervalMs;
    }

    /**
     * Delay before the second reconnect attempt; doubles after each failed attempt
     * (ms). Default 1000.
     */
    public int getClientInitialReconnectDelayMs() {
        return clientInitialReconnectDelayMs;
    }

    /** Upper bound for the reconnect delay (ms). Default 30000. */
    public int getClientMaxReconnectDelayMs() {
        return clientMaxReconnectDelayMs;
    }

    /** Default number of reconnect attempts. Default 6. */
    public int getClientMaxReconnectAttempts() {
        return clientMaxReconnectAttempts;
    }

    /** Sleep between client loop iterations (ms). Default 10. */
    public int getClientProcessingLoopSleepMs() {
        return clientProcessingLoopSleepMs;
    }

    /**
     * How long to wait for an ACK before resending a reliable packet (ms). Default
     * 2000.
     */
    public int getReliablePacketTimeoutMs() {
        return reliablePacketTimeoutMs;
    }

    /**
     * How many times a reliable packet is resent before delivery is reported as
     * failed. Default 5.
     */
    public int getReliablePacketMaxRetries() {
        return reliablePacketMaxRetries;
    }

    /** The DTLS context, or {@code null} when DTLS is disabled. */
    public SSLContext getSslContext() {
        return sslContext;
    }

    /** Returns {@code true} if an {@link SSLContext} is configured. */
    public boolean isDtlsEnabled() {
        return sslContext != null;
    }

    /** Builder for {@link NeonConfig}. {@link #build()} validates every option. */
    public static final class Builder {

        private int bufferSize = 65535;
        private boolean enforceBufferSize = true;
        private int relayPort = 7777;
        private int relayCleanupIntervalMs = 5000;
        private int relayClientTimeoutMs = 15000;
        private int relayMainLoopSleepMs = 1;
        private int maxPendingConnections = 64;
        private int maxRateLimiters = 1024;
        private int maxPacketsPerSecond = 100;
        private int maxClientsPerSession = 32;
        private int maxTotalConnections = 1024;
        private int hostAckTimeoutMs = 2000;
        private int hostMaxAckRetries = 5;
        private int hostSessionTokenTimeoutMs = 300000;
        private int hostGracefulShutdownTimeoutMs = 3000;
        private int hostProcessingLoopSleepMs = 10;
        private int hostPingIntervalMs = 5000;
        private short hostSessionTickRate = (short) 60;
        private short hostSessionMaxPacketSize = (short) 1200;
        private int clientConnectionTimeoutMs = 5000;
        private int clientPingIntervalMs = 5000;
        private int clientInitialReconnectDelayMs = 1000;
        private int clientMaxReconnectDelayMs = 30000;
        private int clientMaxReconnectAttempts = 6;
        private int clientProcessingLoopSleepMs = 10;
        private int reliablePacketTimeoutMs = 2000;
        private int reliablePacketMaxRetries = 5;
        private SSLContext sslContext;

        private Builder() {
        }

        /**
         * Maximum UDP datagram size in bytes that is accepted when
         * {@link #isEnforceBufferSize()} is true. Default 65535.
         */
        public Builder bufferSize(int v) {
            this.bufferSize = v;
            return this;
        }

        /**
         * If true, received datagrams longer than {@link #getBufferSize()} are
         * discarded. If false, datagrams of any size up to 65535 bytes are accepted.
         * Default true.
         */
        public Builder enforceBufferSize(boolean v) {
            this.enforceBufferSize = v;
            return this;
        }

        /** UDP port the relay binds to. 0 picks an ephemeral port. Default 7777. */
        public Builder relayPort(int v) {
            this.relayPort = v;
            return this;
        }

        /**
         * How often the relay evicts stale peers, pending requests and rate limiters
         * (ms). Default 5000.
         */
        public Builder relayCleanupIntervalMs(int v) {
            this.relayCleanupIntervalMs = v;
            return this;
        }

        /**
         * How long a peer, pending connection or rate limiter may be silent before the
         * relay evicts it (ms). Default 15000.
         */
        public Builder relayClientTimeoutMs(int v) {
            this.relayClientTimeoutMs = v;
            return this;
        }

        /** Sleep between relay loop iterations (ms). Default 1. */
        public Builder relayMainLoopSleepMs(int v) {
            this.relayMainLoopSleepMs = v;
            return this;
        }

        /**
         * Maximum connection requests, and separately reconnect requests, the relay
         * holds while waiting for hosts. Default 64.
         */
        public Builder maxPendingConnections(int v) {
            this.maxPendingConnections = v;
            return this;
        }

        /**
         * Maximum number of source addresses the relay tracks for rate limiting.
         * Packets from new sources are dropped when full. Default 1024.
         */
        public Builder maxRateLimiters(int v) {
            this.maxRateLimiters = v;
            return this;
        }

        /**
         * Maximum packets per second the relay accepts from one source address. Default
         * 100.
         */
        public Builder maxPacketsPerSecond(int v) {
            this.maxPacketsPerSecond = v;
            return this;
        }

        /**
         * Maximum connected clients in one session, enforced by both the relay and the
         * host. Default 32.
         */
        public Builder maxClientsPerSession(int v) {
            this.maxClientsPerSession = v;
            return this;
        }

        /** Maximum connected clients across all sessions on one relay. Default 1024. */
        public Builder maxTotalConnections(int v) {
            this.maxTotalConnections = v;
            return this;
        }

        /**
         * How long the host waits for a SESSION_CONFIG acknowledgement before resending
         * it (ms). Default 2000.
         */
        public Builder hostAckTimeoutMs(int v) {
            this.hostAckTimeoutMs = v;
            return this;
        }

        /**
         * How many times the host resends an unacknowledged SESSION_CONFIG. Default 5.
         */
        public Builder hostMaxAckRetries(int v) {
            this.hostMaxAckRetries = v;
            return this;
        }

        /**
         * How long a disconnected client's reconnect token stays valid (ms). Default
         * 300000.
         */
        public Builder hostSessionTokenTimeoutMs(int v) {
            this.hostSessionTokenTimeoutMs = v;
            return this;
        }

        /**
         * How long {@code NeonHost.stop()} waits for outstanding acknowledgements (ms).
         * Default 3000.
         */
        public Builder hostGracefulShutdownTimeoutMs(int v) {
            this.hostGracefulShutdownTimeoutMs = v;
            return this;
        }

        /** Sleep between host loop iterations (ms). Default 10. */
        public Builder hostProcessingLoopSleepMs(int v) {
            this.hostProcessingLoopSleepMs = v;
            return this;
        }

        /**
         * How often the host pings the relay to keep its session registered (ms).
         * Default 5000.
         */
        public Builder hostPingIntervalMs(int v) {
            this.hostPingIntervalMs = v;
            return this;
        }

        /** Tick rate advertised to clients in SESSION_CONFIG. Default 60. */
        public Builder hostSessionTickRate(short v) {
            this.hostSessionTickRate = v;
            return this;
        }

        /**
         * Maximum game packet payload size in bytes, advertised to clients and enforced
         * on send. Default 1200.
         */
        public Builder hostSessionMaxPacketSize(short v) {
            this.hostSessionMaxPacketSize = v;
            return this;
        }

        /**
         * Timeout for the DTLS handshake, relay registration, connect and each
         * reconnect attempt (ms). Default 5000.
         */
        public Builder clientConnectionTimeoutMs(int v) {
            this.clientConnectionTimeoutMs = v;
            return this;
        }

        /** How often a client pings the host (ms). Default 5000. */
        public Builder clientPingIntervalMs(int v) {
            this.clientPingIntervalMs = v;
            return this;
        }

        /**
         * Delay before the second reconnect attempt; doubles after each failed attempt
         * (ms). Default 1000.
         */
        public Builder clientInitialReconnectDelayMs(int v) {
            this.clientInitialReconnectDelayMs = v;
            return this;
        }

        /** Upper bound for the reconnect delay (ms). Default 30000. */
        public Builder clientMaxReconnectDelayMs(int v) {
            this.clientMaxReconnectDelayMs = v;
            return this;
        }

        /** Default number of reconnect attempts. Default 6. */
        public Builder clientMaxReconnectAttempts(int v) {
            this.clientMaxReconnectAttempts = v;
            return this;
        }

        /** Sleep between client loop iterations (ms). Default 10. */
        public Builder clientProcessingLoopSleepMs(int v) {
            this.clientProcessingLoopSleepMs = v;
            return this;
        }

        /**
         * How long to wait for an ACK before resending a reliable packet (ms). Default
         * 2000.
         */
        public Builder reliablePacketTimeoutMs(int v) {
            this.reliablePacketTimeoutMs = v;
            return this;
        }

        /**
         * How many times a reliable packet is resent before delivery is reported as
         * failed. Default 5.
         */
        public Builder reliablePacketMaxRetries(int v) {
            this.reliablePacketMaxRetries = v;
            return this;
        }

        /**
         * Enables DTLS. The relay needs a context with a
         * {@link javax.net.ssl.KeyManager}; hosts and
         * clients need one with a {@link javax.net.ssl.TrustManager} that trusts the
         * relay
         * certificate. Use {@link DtlsConfig} to build one. Pass {@code null} to
         * disable DTLS.
         */
        public Builder sslContext(SSLContext ctx) {
            this.sslContext = ctx;
            return this;
        }

        /**
         * Builds the configuration.
         *
         * @throws IllegalArgumentException if an option is out of range
         */
        public NeonConfig build() {
            requireRange(bufferSize, 8, 65535, "bufferSize");
            requireRange(relayPort, 0, 65535, "relayPort");
            requireRange(relayCleanupIntervalMs, 0, Integer.MAX_VALUE, "relayCleanupIntervalMs");
            requireRange(relayClientTimeoutMs, 0, Integer.MAX_VALUE, "relayClientTimeoutMs");
            requireRange(relayMainLoopSleepMs, 0, Integer.MAX_VALUE, "relayMainLoopSleepMs");
            requireRange(maxPendingConnections, 1, Integer.MAX_VALUE, "maxPendingConnections");
            requireRange(maxRateLimiters, 1, Integer.MAX_VALUE, "maxRateLimiters");
            requireRange(maxPacketsPerSecond, 1, Integer.MAX_VALUE, "maxPacketsPerSecond");
            requireRange(maxClientsPerSession, 1, 253, "maxClientsPerSession");
            requireRange(maxTotalConnections, 1, Integer.MAX_VALUE, "maxTotalConnections");
            requireRange(hostAckTimeoutMs, 0, Integer.MAX_VALUE, "hostAckTimeoutMs");
            requireRange(hostMaxAckRetries, 0, Integer.MAX_VALUE, "hostMaxAckRetries");
            requireRange(hostSessionTokenTimeoutMs, 0, Integer.MAX_VALUE, "hostSessionTokenTimeoutMs");
            requireRange(hostGracefulShutdownTimeoutMs, 0, Integer.MAX_VALUE, "hostGracefulShutdownTimeoutMs");
            requireRange(hostProcessingLoopSleepMs, 0, Integer.MAX_VALUE, "hostProcessingLoopSleepMs");
            requireRange(hostPingIntervalMs, 0, Integer.MAX_VALUE, "hostPingIntervalMs");
            requireRange(hostSessionTickRate, 1, 32767, "hostSessionTickRate");
            requireRange(hostSessionMaxPacketSize, 1, 32767, "hostSessionMaxPacketSize");
            requireRange(clientConnectionTimeoutMs, 0, Integer.MAX_VALUE, "clientConnectionTimeoutMs");
            requireRange(clientPingIntervalMs, 0, Integer.MAX_VALUE, "clientPingIntervalMs");
            requireRange(clientInitialReconnectDelayMs, 0, Integer.MAX_VALUE, "clientInitialReconnectDelayMs");
            requireRange(clientMaxReconnectDelayMs, 0, Integer.MAX_VALUE, "clientMaxReconnectDelayMs");
            requireRange(clientMaxReconnectAttempts, 0, Integer.MAX_VALUE, "clientMaxReconnectAttempts");
            requireRange(clientProcessingLoopSleepMs, 0, Integer.MAX_VALUE, "clientProcessingLoopSleepMs");
            requireRange(reliablePacketTimeoutMs, 0, Integer.MAX_VALUE, "reliablePacketTimeoutMs");
            requireRange(reliablePacketMaxRetries, 0, Integer.MAX_VALUE, "reliablePacketMaxRetries");
            return new NeonConfig(this);
        }

        private static void requireRange(int value, int min, int max, String name) {
            if (value < min || value > max) {
                String bound = max == Integer.MAX_VALUE ? ">= " + min : "between " + min + " and " + max;
                throw new IllegalArgumentException(name + " must be " + bound + ", got " + value);
            }
        }
    }
}
