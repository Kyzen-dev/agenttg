"""Small in-memory sliding-window rate limiter for the public bot."""
from __future__ import annotations

import time
from collections import defaultdict, deque


class RateLimiter:
    def __init__(self, per_minute: int = 8, per_hour: int = 60, per_day: int = 0) -> None:
        self.per_minute = per_minute
        self.per_hour = per_hour
        self.per_day = per_day
        self._hits: dict[int, deque[float]] = defaultdict(deque)

    def _evaluate(self, user_id: int, now: float) -> tuple[bool, int]:
        hits = self._hits[user_id]
        window = 86400 if self.per_day else 3600
        while hits and now - hits[0] > window:
            hits.popleft()
        minute_hits = [t for t in hits if now - t <= 60]
        hour_hits = [t for t in hits if now - t <= 3600]
        if len(minute_hits) >= self.per_minute:
            return False, max(1, int(60 - (now - minute_hits[0])))
        if len(hour_hits) >= self.per_hour:
            return False, max(1, int(3600 - (now - hour_hits[0])))
        if self.per_day and len(hits) >= self.per_day:
            return False, max(1, int(86400 - (now - hits[0])))
        return True, 0

    def check(self, user_id: int, now: float | None = None) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds) and record the hit if allowed."""
        now = now or time.monotonic()
        allowed, retry_after = self._evaluate(user_id, now)
        if allowed:
            self._hits[user_id].append(now)
        return allowed, retry_after

    def peek(self, user_id: int, now: float | None = None) -> tuple[bool, int]:
        """Check the limit without consuming a hit (for high-frequency inline queries)."""
        now = now or time.monotonic()
        return self._evaluate(user_id, now)
