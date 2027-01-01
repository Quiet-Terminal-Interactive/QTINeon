/**
 * Per-source token bucket. Holds `maxTokensPerSecond` tokens, refilled to full once a second has
 * passed since the last refill; each accepted packet takes one token.
 */
export class RateLimiter {
  private tokens: number;
  private lastRefillMs: number;
  lastAccessMs: number;

  constructor(private readonly maxTokens: number, nowMs: number) {
    this.tokens = maxTokens;
    this.lastRefillMs = nowMs;
    this.lastAccessMs = nowMs;
  }

  /** Takes a token if one is available. */
  allowPacket(nowMs: number): boolean {
    this.lastAccessMs = nowMs;
    if (nowMs - this.lastRefillMs >= 1000) {
      this.tokens = this.maxTokens;
      this.lastRefillMs = nowMs;
    }
    if (this.tokens > 0) {
      this.tokens--;
      return true;
    }
    return false;
  }
}
