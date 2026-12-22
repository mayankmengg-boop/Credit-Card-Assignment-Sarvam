import time
from collections import defaultdict, deque
from threading import Lock


class SlidingWindowLimiter:
    """In-process sliding-window counter. Enough for one backend instance (docs/architecture.md)."""

    def __init__(self, limit: int, window_seconds: float) -> None:
        self.limit = limit
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        q = self._hits[key]
        while q and now - q[0] > self.window:
            q.popleft()
        return q

    def is_limited(self, key: str) -> bool:
        with self._lock:
            return len(self._prune(key, time.monotonic())) >= self.limit

    def hit(self, key: str) -> None:
        with self._lock:
            now = time.monotonic()
            self._prune(key, now).append(now)

    def retry_after(self, key: str) -> int:
        with self._lock:
            q = self._prune(key, time.monotonic())
            if not q:
                return 0
            return max(1, int(self.window - (time.monotonic() - q[0])) + 1)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


# FR-AUTH-6: 5 failed logins per minute per (ip, email); registration 10/min per IP.
failed_login_limiter = SlidingWindowLimiter(limit=5, window_seconds=60)
register_limiter = SlidingWindowLimiter(limit=10, window_seconds=60)
