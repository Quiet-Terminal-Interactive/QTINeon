"""Per-source token bucket used by the relay."""

from __future__ import annotations


class _RateLimiter:
    """Holds ``max_tokens_per_second`` tokens, refilled to full once a second has passed
    since the last refill. Each accepted packet takes one token."""

    __slots__ = ("_max_tokens", "_tokens", "_last_refill_ms", "last_access_ms")

    def __init__(self, max_tokens_per_second: int, now_ms: float) -> None:
        self._max_tokens = max_tokens_per_second
        self._tokens = max_tokens_per_second
        self._last_refill_ms = now_ms
        self.last_access_ms = now_ms

    def allow_packet(self, now_ms: float) -> bool:
        """Take a token if one is available."""
        self.last_access_ms = now_ms
        if now_ms - self._last_refill_ms >= 1000:
            self._tokens = self._max_tokens
            self._last_refill_ms = now_ms
        if self._tokens > 0:
            self._tokens -= 1
            return True
        return False
