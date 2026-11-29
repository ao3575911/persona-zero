"""Per-key sliding-window rate limiter."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from collections.abc import Callable


class SlidingWindowLimiter:
    def __init__(
        self, max_events: int, window_seconds: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._max = max_events
        self._window = window_seconds
        self._clock = clock
        self._events: dict[int, deque[float]] = defaultdict(deque)

    def check(self, key: int) -> tuple[bool, float]:
        """Record an event for `key`. Returns (allowed, seconds_until_retry)."""
        now = self._clock()
        events = self._events[key]
        while events and now - events[0] >= self._window:
            events.popleft()
        if len(events) >= self._max:
            return False, max(0.0, self._window - (now - events[0]))
        events.append(now)
        return True, 0.0

    def prune(self) -> None:
        now = self._clock()
        for key in [k for k, ev in self._events.items() if not ev or now - ev[-1] >= self._window]:
            del self._events[key]
