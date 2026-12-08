"""A small in-process cache for reads of the pinned generation.

Atlas reads one published generation, which never changes, so an answer
computed once stays right for the life of the process. ``FlightCache`` keeps
the most recently used answers and makes concurrent callers for the same key
share one computation ("single flight"): the search page asks for a query's
results and its type counts at the same moment, and both come from one ranked
read instead of two.

Errors are never cached; every waiting caller sees the error and the next
call computes again.
"""
from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Any, Callable, Hashable


class _Flight:
    __slots__ = ("done", "value", "error")

    def __init__(self) -> None:
        self.done = threading.Event()
        self.value: Any = None
        self.error: BaseException | None = None


class FlightCache:
    """LRU of computed values; one computation per key at a time."""

    def __init__(self, size: int) -> None:
        self.size = size
        self._lock = threading.Lock()
        self._values: OrderedDict[Hashable, Any] = OrderedDict()
        self._flights: dict[Hashable, _Flight] = {}
        self.hits = 0
        self.misses = 0

    def get(self, key: Hashable, compute: Callable[[], Any]) -> Any:
        with self._lock:
            if key in self._values:
                self._values.move_to_end(key)
                self.hits += 1
                return self._values[key]
            flight = self._flights.get(key)
            owner = flight is None
            if owner:
                flight = self._flights[key] = _Flight()
                self.misses += 1
        assert flight is not None
        if not owner:
            flight.done.wait()
            if flight.error is not None:
                raise flight.error
            return flight.value
        try:
            flight.value = compute()
        except BaseException as exc:
            flight.error = exc
            raise
        else:
            with self._lock:
                self._values[key] = flight.value
                while len(self._values) > self.size:
                    self._values.popitem(last=False)
            return flight.value
        finally:
            with self._lock:
                self._flights.pop(key, None)
            flight.done.set()

    def peek(self, key: Hashable) -> Any:
        """The cached value, or None; starts nothing."""
        with self._lock:
            return self._values.get(key)

    def clear(self) -> None:
        """Forget every kept value (runs under way finish and are kept)."""
        with self._lock:
            self._values.clear()

    def __len__(self) -> int:
        return len(self._values)
