package qtineon

import "fmt"

// NeonConfig holds the configuration shared by NeonRelay, NeonHost and NeonClient.
//
// Start from DefaultConfig and change fields directly:
//
//	cfg := qtineon.DefaultConfig()
//	cfg.RelayPort = 9001
//	cfg.HostSessionTickRate = 30
//
// Every option, its default and its valid range are the same in every QTI Neon implementation (see CONFIGURATION.md). The component constructors call Validate and return its error.
//
// One instance can be shared by components in the same process, except when DTLS is enabled: the relay needs a server DtlsConfig and hosts and clients need a client one.
type NeonConfig struct {
	// BufferSize: Maximum UDP datagram size in bytes that is accepted when EnforceBufferSize is true.
	BufferSize int
	// EnforceBufferSize: If true, received datagrams longer than BufferSize are discarded. If false, datagrams of any size up to 65535 bytes are accepted.
	EnforceBufferSize bool
	// RelayPort: UDP port the relay binds to. 0 picks an ephemeral port.
	RelayPort int
	// RelayCleanupIntervalMs: How often the relay evicts stale peers, pending requests and rate limiters (ms).
	RelayCleanupIntervalMs int
	// RelayClientTimeoutMs: How long a peer, pending connection or rate limiter may be silent before the relay evicts it (ms).
	RelayClientTimeoutMs int
	// RelayMainLoopSleepMs: Sleep between relay loop iterations (ms).
	RelayMainLoopSleepMs int
	// MaxPendingConnections: Maximum connection requests, and separately reconnect requests, the relay holds while waiting for hosts.
	MaxPendingConnections int
	// MaxRateLimiters: Maximum number of source addresses the relay tracks for rate limiting. Packets from new sources are dropped when full.
	MaxRateLimiters int
	// MaxPacketsPerSecond: Maximum packets per second the relay accepts from one source address.
	MaxPacketsPerSecond int
	// MaxClientsPerSession: Maximum connected clients in one session, enforced by both the relay and the host.
	MaxClientsPerSession int
	// MaxTotalConnections: Maximum connected clients across all sessions on one relay.
	MaxTotalConnections int
	// HostAckTimeoutMs: How long the host waits for a SESSION_CONFIG acknowledgement before resending it (ms).
	HostAckTimeoutMs int
	// HostMaxAckRetries: How many times the host resends an unacknowledged SESSION_CONFIG.
	HostMaxAckRetries int
	// HostSessionTokenTimeoutMs: How long a disconnected client's reconnect token stays valid (ms).
	HostSessionTokenTimeoutMs int
	// HostGracefulShutdownTimeoutMs: How long NeonHost.stop() waits for outstanding acknowledgements (ms).
	HostGracefulShutdownTimeoutMs int
	// HostProcessingLoopSleepMs: Sleep between host loop iterations (ms).
	HostProcessingLoopSleepMs int
	// HostPingIntervalMs: How often the host pings the relay to keep its session registered (ms).
	HostPingIntervalMs int
	// HostSessionTickRate: Tick rate advertised to clients in SESSION_CONFIG.
	HostSessionTickRate int16
	// HostSessionMaxPacketSize: Maximum game packet payload size in bytes, advertised to clients and enforced on send.
	HostSessionMaxPacketSize int16
	// ClientConnectionTimeoutMs: Timeout for the DTLS handshake, relay registration, connect and each reconnect attempt (ms).
	ClientConnectionTimeoutMs int
	// ClientPingIntervalMs: How often a client pings the host (ms).
	ClientPingIntervalMs int
	// ClientInitialReconnectDelayMs: Delay before the second reconnect attempt; doubles after each failed attempt (ms).
	ClientInitialReconnectDelayMs int
	// ClientMaxReconnectDelayMs: Upper bound for the reconnect delay (ms).
	ClientMaxReconnectDelayMs int
	// ClientMaxReconnectAttempts: Default number of reconnect attempts.
	ClientMaxReconnectAttempts int
	// ClientProcessingLoopSleepMs: Sleep between client loop iterations (ms).
	ClientProcessingLoopSleepMs int
	// ReliablePacketTimeoutMs: How long to wait for an ACK before resending a reliable packet (ms).
	ReliablePacketTimeoutMs int
	// ReliablePacketMaxRetries: How many times a reliable packet is resent before delivery is reported as failed.
	ReliablePacketMaxRetries int
	// DTLS is the DTLS configuration, or nil to disable encryption.
	DTLS *DtlsConfig
}

// DefaultConfig returns a NeonConfig holding the defaults shared by every QTI Neon implementation.
func DefaultConfig() *NeonConfig {
	return &NeonConfig{
		BufferSize:                    65535,
		EnforceBufferSize:             true,
		RelayPort:                     7777,
		RelayCleanupIntervalMs:        5000,
		RelayClientTimeoutMs:          15000,
		RelayMainLoopSleepMs:          1,
		MaxPendingConnections:         64,
		MaxRateLimiters:               1024,
		MaxPacketsPerSecond:           100,
		MaxClientsPerSession:          32,
		MaxTotalConnections:           1024,
		HostAckTimeoutMs:              2000,
		HostMaxAckRetries:             5,
		HostSessionTokenTimeoutMs:     300000,
		HostGracefulShutdownTimeoutMs: 3000,
		HostProcessingLoopSleepMs:     10,
		HostPingIntervalMs:            5000,
		HostSessionTickRate:           60,
		HostSessionMaxPacketSize:      1200,
		ClientConnectionTimeoutMs:     5000,
		ClientPingIntervalMs:          5000,
		ClientInitialReconnectDelayMs: 1000,
		ClientMaxReconnectDelayMs:     30000,
		ClientMaxReconnectAttempts:    6,
		ClientProcessingLoopSleepMs:   10,
		ReliablePacketTimeoutMs:       2000,
		ReliablePacketMaxRetries:      5,
	}
}

// IsDTLSEnabled reports whether a DtlsConfig has been set.
func (c *NeonConfig) IsDTLSEnabled() bool {
	return c.DTLS != nil
}

const intMax = 2147483647

// Validate returns an error naming the first option that is out of range.
func (c *NeonConfig) Validate() error {
	if c == nil {
		return fmt.Errorf("config must not be nil")
	}
	ranges := []struct {
		name     string
		value    int
		min, max int
	}{
		{"BufferSize", int(c.BufferSize), 8, 65535},
		{"RelayPort", int(c.RelayPort), 0, 65535},
		{"RelayCleanupIntervalMs", int(c.RelayCleanupIntervalMs), 0, intMax},
		{"RelayClientTimeoutMs", int(c.RelayClientTimeoutMs), 0, intMax},
		{"RelayMainLoopSleepMs", int(c.RelayMainLoopSleepMs), 0, intMax},
		{"MaxPendingConnections", int(c.MaxPendingConnections), 1, intMax},
		{"MaxRateLimiters", int(c.MaxRateLimiters), 1, intMax},
		{"MaxPacketsPerSecond", int(c.MaxPacketsPerSecond), 1, intMax},
		{"MaxClientsPerSession", int(c.MaxClientsPerSession), 1, 253},
		{"MaxTotalConnections", int(c.MaxTotalConnections), 1, intMax},
		{"HostAckTimeoutMs", int(c.HostAckTimeoutMs), 0, intMax},
		{"HostMaxAckRetries", int(c.HostMaxAckRetries), 0, intMax},
		{"HostSessionTokenTimeoutMs", int(c.HostSessionTokenTimeoutMs), 0, intMax},
		{"HostGracefulShutdownTimeoutMs", int(c.HostGracefulShutdownTimeoutMs), 0, intMax},
		{"HostProcessingLoopSleepMs", int(c.HostProcessingLoopSleepMs), 0, intMax},
		{"HostPingIntervalMs", int(c.HostPingIntervalMs), 0, intMax},
		{"HostSessionTickRate", int(c.HostSessionTickRate), 1, 32767},
		{"HostSessionMaxPacketSize", int(c.HostSessionMaxPacketSize), 1, 32767},
		{"ClientConnectionTimeoutMs", int(c.ClientConnectionTimeoutMs), 0, intMax},
		{"ClientPingIntervalMs", int(c.ClientPingIntervalMs), 0, intMax},
		{"ClientInitialReconnectDelayMs", int(c.ClientInitialReconnectDelayMs), 0, intMax},
		{"ClientMaxReconnectDelayMs", int(c.ClientMaxReconnectDelayMs), 0, intMax},
		{"ClientMaxReconnectAttempts", int(c.ClientMaxReconnectAttempts), 0, intMax},
		{"ClientProcessingLoopSleepMs", int(c.ClientProcessingLoopSleepMs), 0, intMax},
		{"ReliablePacketTimeoutMs", int(c.ReliablePacketTimeoutMs), 0, intMax},
		{"ReliablePacketMaxRetries", int(c.ReliablePacketMaxRetries), 0, intMax},
	}
	for _, r := range ranges {
		if r.value < r.min || r.value > r.max {
			return fmt.Errorf("%s must be %d-%d, got %d", r.name, r.min, r.max, r.value)
		}
	}
	return nil
}
