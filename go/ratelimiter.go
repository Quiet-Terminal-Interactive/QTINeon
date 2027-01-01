package qtineon

import "time"

// rateLimiter is a per-source token bucket. It holds maxTokens tokens, refilled to full once a second has passed since the last refill; each accepted packet takes one token.
type rateLimiter struct {
	maxTokens  int
	tokens     int
	lastRefill time.Time
	lastAccess time.Time
}

func newRateLimiter(maxTokensPerSecond int, now time.Time) *rateLimiter {
	return &rateLimiter{maxTokens: maxTokensPerSecond, tokens: maxTokensPerSecond, lastRefill: now, lastAccess: now}
}

// allowPacket takes a token if one is available.
func (r *rateLimiter) allowPacket(now time.Time) bool {
	r.lastAccess = now
	if now.Sub(r.lastRefill) >= time.Second {
		r.tokens = r.maxTokens
		r.lastRefill = now
	}
	if r.tokens > 0 {
		r.tokens--
		return true
	}
	return false
}
