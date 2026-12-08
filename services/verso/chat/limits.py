"""Per-client rate limits and the limit on answers running at once.

Both live in this process's memory: they reset on a restart and are not shared
between worker processes, so run Atlas with one worker (the spend caps, kept
in the ledger file, hold either way).
"""
from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from collections.abc import Callable
from contextlib import asynccontextmanager


class RateLimiter:
    """Sliding windows: at most ``limit`` events in any ``window_s`` seconds, for each of several windows."""

    def __init__(self, windows: list[tuple[int, float]], clock: Callable[[], float] = time.monotonic):
        self.windows = [(limit, window) for limit, window in windows if limit > 0 and window > 0]
        self._longest = max((w for _, w in self.windows), default=0.0)
        self._clock = clock
        self._seen: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def hit(self, key: str) -> tuple[int, float, float] | None:
        """Count one event for ``key``. ``None`` when allowed, else ``(limit, window_s, wait_s)`` of the
        window that refuses it for longest; a refused event is not counted."""
        now = self._clock()
        with self._lock:
            stamps = self._seen.setdefault(key, deque())
            while stamps and stamps[0] <= now - self._longest:
                stamps.popleft()
            worst: tuple[int, float, float] | None = None
            for limit, window in self.windows:
                inside = [t for t in stamps if t > now - window]
                if len(inside) >= limit:
                    wait = inside[-limit] + window - now
                    if worst is None or wait > worst[2]:
                        worst = (limit, window, wait)
            if worst is None:
                stamps.append(now)
            if len(self._seen) > 10000:  # forget clients with nothing left in any window
                for k in [k for k, v in self._seen.items() if not v or v[-1] <= now - self._longest]:
                    del self._seen[k]
            return worst


class QueueFull(Exception):
    pass


class Gate:
    """At most ``slots`` holders at once; up to ``queued`` more wait in order; the rest are turned away."""

    def __init__(self, slots: int, queued: int):
        self.slots, self.queued = max(1, slots), max(0, queued)
        self.active = 0
        self._waiters: deque[asyncio.Future[None]] = deque()

    @property
    def full(self) -> bool:
        return self.active + len(self._waiters) >= self.slots + self.queued

    def _release(self) -> None:
        while self._waiters:
            waiter = self._waiters.popleft()
            if not waiter.done():
                waiter.set_result(None)  # the slot passes straight to the next in line
                return
        self.active -= 1

    @asynccontextmanager
    async def slot(self, on_wait: Callable[[int], None] | None = None):
        """Hold a slot. Raises ``QueueFull`` at once when no place is left; ``on_wait`` gets the number ahead."""
        if self.full:
            raise QueueFull
        if self.active < self.slots:
            self.active += 1
        else:
            waiter: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            self._waiters.append(waiter)
            if on_wait:
                on_wait(len(self._waiters))
            try:
                await waiter
            except asyncio.CancelledError:
                if waiter.done() and not waiter.cancelled():
                    self._release()  # the slot arrived as we were leaving: hand it on
                else:
                    try:
                        self._waiters.remove(waiter)
                    except ValueError:
                        pass
                raise
        try:
            yield
        finally:
            self._release()
