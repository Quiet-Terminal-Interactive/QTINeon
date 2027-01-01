package qtineon

import "testing"

func TestDefaultConfigValues(t *testing.T) {
	cfg := DefaultConfig()
	checks := []struct {
		name      string
		got, want any
	}{
		{"BufferSize", cfg.BufferSize, 65535},
		{"EnforceBufferSize", cfg.EnforceBufferSize, true},
		{"RelayPort", cfg.RelayPort, 7777},
		{"RelayCleanupIntervalMs", cfg.RelayCleanupIntervalMs, 5000},
		{"RelayClientTimeoutMs", cfg.RelayClientTimeoutMs, 15000},
		{"RelayMainLoopSleepMs", cfg.RelayMainLoopSleepMs, 1},
		{"MaxPendingConnections", cfg.MaxPendingConnections, 64},
		{"MaxRateLimiters", cfg.MaxRateLimiters, 1024},
		{"MaxPacketsPerSecond", cfg.MaxPacketsPerSecond, 100},
		{"MaxClientsPerSession", cfg.MaxClientsPerSession, 32},
		{"MaxTotalConnections", cfg.MaxTotalConnections, 1024},
		{"HostAckTimeoutMs", cfg.HostAckTimeoutMs, 2000},
		{"HostMaxAckRetries", cfg.HostMaxAckRetries, 5},
		{"HostSessionTokenTimeoutMs", cfg.HostSessionTokenTimeoutMs, 300000},
		{"HostGracefulShutdownTimeoutMs", cfg.HostGracefulShutdownTimeoutMs, 3000},
		{"HostProcessingLoopSleepMs", cfg.HostProcessingLoopSleepMs, 10},
		{"HostPingIntervalMs", cfg.HostPingIntervalMs, 5000},
		{"HostSessionTickRate", cfg.HostSessionTickRate, int16(60)},
		{"HostSessionMaxPacketSize", cfg.HostSessionMaxPacketSize, int16(1200)},
		{"ClientConnectionTimeoutMs", cfg.ClientConnectionTimeoutMs, 5000},
		{"ClientPingIntervalMs", cfg.ClientPingIntervalMs, 5000},
		{"ClientInitialReconnectDelayMs", cfg.ClientInitialReconnectDelayMs, 1000},
		{"ClientMaxReconnectDelayMs", cfg.ClientMaxReconnectDelayMs, 30000},
		{"ClientMaxReconnectAttempts", cfg.ClientMaxReconnectAttempts, 6},
		{"ClientProcessingLoopSleepMs", cfg.ClientProcessingLoopSleepMs, 10},
		{"ReliablePacketTimeoutMs", cfg.ReliablePacketTimeoutMs, 2000},
		{"ReliablePacketMaxRetries", cfg.ReliablePacketMaxRetries, 5},
	}
	for _, c := range checks {
		if c.got != c.want {
			t.Errorf("%s = %v, want %v", c.name, c.got, c.want)
		}
	}
	if cfg.DTLS != nil || cfg.IsDTLSEnabled() {
		t.Error("DTLS should be disabled by default")
	}
	if err := cfg.Validate(); err != nil {
		t.Errorf("DefaultConfig().Validate() = %v", err)
	}
}

func TestConfigBounds(t *testing.T) {
	cases := []struct {
		name     string
		set      func(*NeonConfig, int)
		min, max int
	}{
		{"BufferSize", func(c *NeonConfig, v int) { c.BufferSize = v }, 8, 65535},
		{"RelayPort", func(c *NeonConfig, v int) { c.RelayPort = v }, 0, 65535},
		{"RelayCleanupIntervalMs", func(c *NeonConfig, v int) { c.RelayCleanupIntervalMs = v }, 0, intMax},
		{"RelayClientTimeoutMs", func(c *NeonConfig, v int) { c.RelayClientTimeoutMs = v }, 0, intMax},
		{"RelayMainLoopSleepMs", func(c *NeonConfig, v int) { c.RelayMainLoopSleepMs = v }, 0, intMax},
		{"MaxPendingConnections", func(c *NeonConfig, v int) { c.MaxPendingConnections = v }, 1, intMax},
		{"MaxRateLimiters", func(c *NeonConfig, v int) { c.MaxRateLimiters = v }, 1, intMax},
		{"MaxPacketsPerSecond", func(c *NeonConfig, v int) { c.MaxPacketsPerSecond = v }, 1, intMax},
		{"MaxClientsPerSession", func(c *NeonConfig, v int) { c.MaxClientsPerSession = v }, 1, 253},
		{"MaxTotalConnections", func(c *NeonConfig, v int) { c.MaxTotalConnections = v }, 1, intMax},
		{"HostAckTimeoutMs", func(c *NeonConfig, v int) { c.HostAckTimeoutMs = v }, 0, intMax},
		{"HostMaxAckRetries", func(c *NeonConfig, v int) { c.HostMaxAckRetries = v }, 0, intMax},
		{"HostSessionTokenTimeoutMs", func(c *NeonConfig, v int) { c.HostSessionTokenTimeoutMs = v }, 0, intMax},
		{"HostGracefulShutdownTimeoutMs", func(c *NeonConfig, v int) { c.HostGracefulShutdownTimeoutMs = v }, 0, intMax},
		{"HostProcessingLoopSleepMs", func(c *NeonConfig, v int) { c.HostProcessingLoopSleepMs = v }, 0, intMax},
		{"HostPingIntervalMs", func(c *NeonConfig, v int) { c.HostPingIntervalMs = v }, 0, intMax},
		{"HostSessionTickRate", func(c *NeonConfig, v int) { c.HostSessionTickRate = int16(v) }, 1, 32767},
		{"HostSessionMaxPacketSize", func(c *NeonConfig, v int) { c.HostSessionMaxPacketSize = int16(v) }, 1, 32767},
		{"ClientConnectionTimeoutMs", func(c *NeonConfig, v int) { c.ClientConnectionTimeoutMs = v }, 0, intMax},
		{"ClientPingIntervalMs", func(c *NeonConfig, v int) { c.ClientPingIntervalMs = v }, 0, intMax},
		{"ClientInitialReconnectDelayMs", func(c *NeonConfig, v int) { c.ClientInitialReconnectDelayMs = v }, 0, intMax},
		{"ClientMaxReconnectDelayMs", func(c *NeonConfig, v int) { c.ClientMaxReconnectDelayMs = v }, 0, intMax},
		{"ClientMaxReconnectAttempts", func(c *NeonConfig, v int) { c.ClientMaxReconnectAttempts = v }, 0, intMax},
		{"ClientProcessingLoopSleepMs", func(c *NeonConfig, v int) { c.ClientProcessingLoopSleepMs = v }, 0, intMax},
		{"ReliablePacketTimeoutMs", func(c *NeonConfig, v int) { c.ReliablePacketTimeoutMs = v }, 0, intMax},
		{"ReliablePacketMaxRetries", func(c *NeonConfig, v int) { c.ReliablePacketMaxRetries = v }, 0, intMax},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			for _, v := range []int{c.min, c.max} {
				cfg := DefaultConfig()
				c.set(cfg, v)
				if err := cfg.Validate(); err != nil {
					t.Errorf("value %d rejected: %v", v, err)
				}
			}
			cfg := DefaultConfig()
			c.set(cfg, c.min-1)
			if cfg.Validate() == nil {
				t.Errorf("value %d accepted", c.min-1)
			}
			if c.max < 32767 {
				cfg = DefaultConfig()
				c.set(cfg, c.max+1)
				if cfg.Validate() == nil {
					t.Errorf("value %d accepted", c.max+1)
				}
			}
		})
	}
}

func TestConfigIntMaxBound(t *testing.T) {
	cfg := DefaultConfig()
	cfg.RelayClientTimeoutMs = intMax + 1
	if cfg.Validate() == nil {
		t.Error("value above 2147483647 accepted")
	}
}

func TestConstructorsValidateConfig(t *testing.T) {
	cfg := DefaultConfig()
	cfg.BufferSize = 7
	if _, err := NewRelay("127.0.0.1", cfg); err == nil {
		t.Error("NewRelay accepted an invalid config")
	}
	if _, err := NewHost(1, "127.0.0.1:1", cfg); err == nil {
		t.Error("NewHost accepted an invalid config")
	}
	if _, err := NewClient("a", cfg); err == nil {
		t.Error("NewClient accepted an invalid config")
	}
}
