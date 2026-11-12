import math
import time
from dataclasses import dataclass
from threading import Lock


@dataclass
class RateLimitResult:
    allowed: bool
    remaining: int
    reset_after_seconds: int


class FixedWindowLimiter:
    def __init__(self, now_fn=time.monotonic):
        self._now_fn = now_fn
        self._windows: dict[str, tuple[float, int]] = {}
        self._lock = Lock()

    def _current(self, key: str, window_seconds: int) -> tuple[float, int]:
        now = self._now_fn()
        start, count = self._windows.get(key, (now, 0))
        if now - start >= window_seconds:
            start, count = now, 0
        self._windows[key] = (start, count)
        return start, count

    def _result(
        self,
        start: float,
        count: int,
        limit: int,
        window_seconds: int,
        *,
        allowed: bool,
    ) -> RateLimitResult:
        now = self._now_fn()
        return RateLimitResult(
            allowed=allowed,
            remaining=max(0, limit - count),
            reset_after_seconds=max(
                1, math.ceil(window_seconds - (now - start))
            ),
        )

    def check(
        self, key: str, limit: int, window_seconds: int
    ) -> RateLimitResult:
        with self._lock:
            start, count = self._current(key, window_seconds)
            return self._result(
                start,
                count,
                limit,
                window_seconds,
                allowed=count < limit,
            )

    def consume(
        self, key: str, amount: int, limit: int, window_seconds: int
    ) -> RateLimitResult:
        with self._lock:
            start, count = self._current(key, window_seconds)
            count += amount
            self._windows[key] = (start, count)
            return self._result(
                start,
                count,
                limit,
                window_seconds,
                allowed=count <= limit,
            )

    def reset(self) -> None:
        with self._lock:
            self._windows.clear()


limiter = FixedWindowLimiter()
