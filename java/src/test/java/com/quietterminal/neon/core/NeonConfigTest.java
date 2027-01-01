package com.quietterminal.neon.core;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.*;

class NeonConfigTest {

    @Test
    void defaultsMatchTheSpecification() {
        NeonConfig c = NeonConfig.defaults();
        assertEquals(65535, c.getBufferSize());
        assertEquals(true, c.isEnforceBufferSize());
        assertEquals(7777, c.getRelayPort());
        assertEquals(5000, c.getRelayCleanupIntervalMs());
        assertEquals(15000, c.getRelayClientTimeoutMs());
        assertEquals(1, c.getRelayMainLoopSleepMs());
        assertEquals(64, c.getMaxPendingConnections());
        assertEquals(1024, c.getMaxRateLimiters());
        assertEquals(100, c.getMaxPacketsPerSecond());
        assertEquals(32, c.getMaxClientsPerSession());
        assertEquals(1024, c.getMaxTotalConnections());
        assertEquals(2000, c.getHostAckTimeoutMs());
        assertEquals(5, c.getHostMaxAckRetries());
        assertEquals(300000, c.getHostSessionTokenTimeoutMs());
        assertEquals(3000, c.getHostGracefulShutdownTimeoutMs());
        assertEquals(10, c.getHostProcessingLoopSleepMs());
        assertEquals(5000, c.getHostPingIntervalMs());
        assertEquals((short) 60, c.getHostSessionTickRate());
        assertEquals((short) 1200, c.getHostSessionMaxPacketSize());
        assertEquals(5000, c.getClientConnectionTimeoutMs());
        assertEquals(5000, c.getClientPingIntervalMs());
        assertEquals(1000, c.getClientInitialReconnectDelayMs());
        assertEquals(30000, c.getClientMaxReconnectDelayMs());
        assertEquals(6, c.getClientMaxReconnectAttempts());
        assertEquals(10, c.getClientProcessingLoopSleepMs());
        assertEquals(2000, c.getReliablePacketTimeoutMs());
        assertEquals(5, c.getReliablePacketMaxRetries());
        assertNull(c.getSslContext());
        assertFalse(c.isDtlsEnabled());
    }

    @Test
    void builderOverridesEveryOption() {
        NeonConfig c = NeonConfig.builder()
                .bufferSize(9)
                .enforceBufferSize(false)
                .relayPort(9)
                .relayCleanupIntervalMs(9)
                .relayClientTimeoutMs(9)
                .relayMainLoopSleepMs(9)
                .maxPendingConnections(9)
                .maxRateLimiters(9)
                .maxPacketsPerSecond(9)
                .maxClientsPerSession(9)
                .maxTotalConnections(9)
                .hostAckTimeoutMs(9)
                .hostMaxAckRetries(9)
                .hostSessionTokenTimeoutMs(9)
                .hostGracefulShutdownTimeoutMs(9)
                .hostProcessingLoopSleepMs(9)
                .hostPingIntervalMs(9)
                .hostSessionTickRate((short) 7)
                .hostSessionMaxPacketSize((short) 7)
                .clientConnectionTimeoutMs(9)
                .clientPingIntervalMs(9)
                .clientInitialReconnectDelayMs(9)
                .clientMaxReconnectDelayMs(9)
                .clientMaxReconnectAttempts(9)
                .clientProcessingLoopSleepMs(9)
                .reliablePacketTimeoutMs(9)
                .reliablePacketMaxRetries(9)
                .build();
        assertEquals(9, c.getBufferSize());
        assertFalse(c.isEnforceBufferSize());
        assertEquals(9, c.getRelayPort());
        assertEquals(9, c.getRelayCleanupIntervalMs());
        assertEquals(9, c.getRelayClientTimeoutMs());
        assertEquals(9, c.getRelayMainLoopSleepMs());
        assertEquals(9, c.getMaxPendingConnections());
        assertEquals(9, c.getMaxRateLimiters());
        assertEquals(9, c.getMaxPacketsPerSecond());
        assertEquals(9, c.getMaxClientsPerSession());
        assertEquals(9, c.getMaxTotalConnections());
        assertEquals(9, c.getHostAckTimeoutMs());
        assertEquals(9, c.getHostMaxAckRetries());
        assertEquals(9, c.getHostSessionTokenTimeoutMs());
        assertEquals(9, c.getHostGracefulShutdownTimeoutMs());
        assertEquals(9, c.getHostProcessingLoopSleepMs());
        assertEquals(9, c.getHostPingIntervalMs());
        assertEquals((short) 7, c.getHostSessionTickRate());
        assertEquals((short) 7, c.getHostSessionMaxPacketSize());
        assertEquals(9, c.getClientConnectionTimeoutMs());
        assertEquals(9, c.getClientPingIntervalMs());
        assertEquals(9, c.getClientInitialReconnectDelayMs());
        assertEquals(9, c.getClientMaxReconnectDelayMs());
        assertEquals(9, c.getClientMaxReconnectAttempts());
        assertEquals(9, c.getClientProcessingLoopSleepMs());
        assertEquals(9, c.getReliablePacketTimeoutMs());
        assertEquals(9, c.getReliablePacketMaxRetries());
    }

    private static void assertRejected(java.util.function.Consumer<NeonConfig.Builder> change) {
        NeonConfig.Builder b = NeonConfig.builder();
        change.accept(b);
        assertThrows(IllegalArgumentException.class, b::build);
    }

    private static void assertAccepted(java.util.function.Consumer<NeonConfig.Builder> change) {
        NeonConfig.Builder b = NeonConfig.builder();
        change.accept(b);
        assertDoesNotThrow(b::build);
    }

    @Test
    void validationBoundaries() {
        assertAccepted(b -> b.bufferSize(8));
        assertRejected(b -> b.bufferSize(7));
        assertAccepted(b -> b.bufferSize(65535));
        assertRejected(b -> b.bufferSize(65536));
        assertAccepted(b -> b.relayPort(0));
        assertRejected(b -> b.relayPort(-1));
        assertAccepted(b -> b.relayPort(65535));
        assertRejected(b -> b.relayPort(65536));
        assertAccepted(b -> b.relayCleanupIntervalMs(0));
        assertRejected(b -> b.relayCleanupIntervalMs(-1));
        assertAccepted(b -> b.relayClientTimeoutMs(0));
        assertRejected(b -> b.relayClientTimeoutMs(-1));
        assertAccepted(b -> b.relayMainLoopSleepMs(0));
        assertRejected(b -> b.relayMainLoopSleepMs(-1));
        assertAccepted(b -> b.maxPendingConnections(1));
        assertRejected(b -> b.maxPendingConnections(0));
        assertAccepted(b -> b.maxRateLimiters(1));
        assertRejected(b -> b.maxRateLimiters(0));
        assertAccepted(b -> b.maxPacketsPerSecond(1));
        assertRejected(b -> b.maxPacketsPerSecond(0));
        assertAccepted(b -> b.maxClientsPerSession(1));
        assertRejected(b -> b.maxClientsPerSession(0));
        assertAccepted(b -> b.maxClientsPerSession(253));
        assertRejected(b -> b.maxClientsPerSession(254));
        assertAccepted(b -> b.maxTotalConnections(1));
        assertRejected(b -> b.maxTotalConnections(0));
        assertAccepted(b -> b.hostAckTimeoutMs(0));
        assertRejected(b -> b.hostAckTimeoutMs(-1));
        assertAccepted(b -> b.hostMaxAckRetries(0));
        assertRejected(b -> b.hostMaxAckRetries(-1));
        assertAccepted(b -> b.hostSessionTokenTimeoutMs(0));
        assertRejected(b -> b.hostSessionTokenTimeoutMs(-1));
        assertAccepted(b -> b.hostGracefulShutdownTimeoutMs(0));
        assertRejected(b -> b.hostGracefulShutdownTimeoutMs(-1));
        assertAccepted(b -> b.hostProcessingLoopSleepMs(0));
        assertRejected(b -> b.hostProcessingLoopSleepMs(-1));
        assertAccepted(b -> b.hostPingIntervalMs(0));
        assertRejected(b -> b.hostPingIntervalMs(-1));
        assertAccepted(b -> b.hostSessionTickRate((short) 1));
        assertRejected(b -> b.hostSessionTickRate((short) 0));
        assertAccepted(b -> b.hostSessionTickRate((short) 32767));
        assertAccepted(b -> b.hostSessionMaxPacketSize((short) 1));
        assertRejected(b -> b.hostSessionMaxPacketSize((short) 0));
        assertAccepted(b -> b.hostSessionMaxPacketSize((short) 32767));
        assertAccepted(b -> b.clientConnectionTimeoutMs(0));
        assertRejected(b -> b.clientConnectionTimeoutMs(-1));
        assertAccepted(b -> b.clientPingIntervalMs(0));
        assertRejected(b -> b.clientPingIntervalMs(-1));
        assertAccepted(b -> b.clientInitialReconnectDelayMs(0));
        assertRejected(b -> b.clientInitialReconnectDelayMs(-1));
        assertAccepted(b -> b.clientMaxReconnectDelayMs(0));
        assertRejected(b -> b.clientMaxReconnectDelayMs(-1));
        assertAccepted(b -> b.clientMaxReconnectAttempts(0));
        assertRejected(b -> b.clientMaxReconnectAttempts(-1));
        assertAccepted(b -> b.clientProcessingLoopSleepMs(0));
        assertRejected(b -> b.clientProcessingLoopSleepMs(-1));
        assertAccepted(b -> b.reliablePacketTimeoutMs(0));
        assertRejected(b -> b.reliablePacketTimeoutMs(-1));
        assertAccepted(b -> b.reliablePacketMaxRetries(0));
        assertRejected(b -> b.reliablePacketMaxRetries(-1));
    }
}
