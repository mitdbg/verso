"""A persistent spend ledger with a per-day and a per-answer cap that hold under concurrency.

Before every model call the agent *reserves* the most the call can cost: the
price of its prompt plus the price of the output tokens it is allowed. The
reservation is taken under an exclusive file lock, so two answers, two threads
or two server processes sharing the ledger file cannot both take the last of
the budget. The number of output tokens is cut to what the remaining budget
covers; when that is fewer than a useful minimum the call is refused. After
the call the reservation is replaced by the cost OpenRouter reports
(``usage.cost``). A call that ends without a reported cost (the reader left,
the connection dropped, the response carried no cost) is charged its full
reservation, because spend that cannot be counted must not free budget.

A reader who came through the front end (``edge.py``, one per address) also has a cap of
their own per day (``reader_cap_usd``), kept beside the total: every hold and
call row then names the reader, and a reservation must fit both. Answers for
clients without a reader identity (the SSH tunnel) count against the total only.

The file is append-only JSON lines:

- ``{"kind": "hold", "id", "day", "amount", "reader"?, ...}``: a reservation;
- ``{"kind": "call", "hold", "day", "cost", ...}``: the cost of a finished call
  (``estimated: true`` when it is the reservation, not a reported cost);
- ``{"kind": "release", "hold"}``: a call that was never sent.

A hold with no later ``call`` or ``release`` row (the process died mid-call)
keeps counting in full for its day. Rows without ``kind`` are costs written by
the first version of this ledger.
"""
from __future__ import annotations

import fcntl
import json
import math
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

#: Slack for float rounding when comparing dollar amounts.
EPS = 1e-9


class BudgetExceeded(RuntimeError):
    """A cap would be passed. ``scope`` is ``"day"``, ``"reader"`` (one reader's day) or ``"answer"``."""

    def __init__(self, scope: str, message: str):
        super().__init__(message)
        self.scope = scope


class SpendUnknown(RuntimeError):
    """A response carried no cost."""


class LedgerCorrupt(RuntimeError):
    """The ledger file has a line that cannot be read; spend cannot be counted, so nothing is reserved."""


@dataclass(frozen=True)
class Hold:
    """Budget reserved for one model call: at most ``amount`` dollars and ``max_tokens`` output tokens."""
    id: str
    day: str
    amount: float
    max_tokens: int
    reader: str | None = None


def _today() -> str:
    return time.strftime("%Y-%m-%d", time.gmtime())


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def call_line(row: dict[str, Any]) -> dict[str, Any]:
    """One model call as the reader is shown it: the model, the tokens in and out, and the cost.

    ``estimated`` marks a call whose cost is its whole reservation (it ended without a reported cost).
    """
    line = {"model": row.get("model"), "tokens_in": row.get("prompt_tokens"), "tokens_out": row.get("completion_tokens"),
            "cached_tokens": row.get("cached_tokens"), "reasoning_tokens": row.get("reasoning_tokens"),
            "cost": round(float(row.get("cost") or 0.0), 6)}
    if row.get("estimated"):
        line["estimated"] = True
    return line


class Ledger:
    def __init__(self, path: str | Path, *, day_cap_usd: float, answer_cap_usd: float,
                 reader_cap_usd: float | None = None):
        self.path = Path(path)
        self.day_cap = day_cap_usd
        self.answer_cap = answer_cap_usd
        #: Each front-end reader's cap per UTC day; ``None`` or 0: no cap per reader.
        self.reader_cap = reader_cap_usd or None
        self._lock = threading.Lock()
        # What has been read of the file so far; other processes may have appended since.
        self._offset = 0
        self._spent: dict[str, float] = {}
        self._reader_spent: dict[tuple[str, str], float] = {}
        self._holds: dict[str, tuple[str, float, str | None]] = {}

    @contextmanager
    def _locked(self, *, create: bool = True):
        """The ledger file, exclusively locked across threads and processes, with our totals brought up to date.

        A read (``create=False``) of a ledger that does not exist yet finds nothing spent and leaves no file.
        """
        with self._lock:
            if not create and not self.path.exists():
                self._offset, self._spent, self._reader_spent, self._holds = 0, {}, {}, {}
                yield None
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a+b") as f:
                fcntl.flock(f, fcntl.LOCK_EX)
                try:
                    self._catch_up(f)
                    yield f
                finally:
                    fcntl.flock(f, fcntl.LOCK_UN)

    def _catch_up(self, f) -> None:
        f.seek(0, 2)
        if f.tell() < self._offset:  # the file was replaced or cut: read it again from the start
            self._offset, self._spent, self._reader_spent, self._holds = 0, {}, {}, {}
        f.seek(self._offset)
        for raw in f.read().splitlines():
            if raw.strip():
                try:
                    self._apply(json.loads(raw))
                except (ValueError, KeyError, TypeError) as e:
                    raise LedgerCorrupt(f"the spend ledger {self.path.name} has an unreadable line") from e
        self._offset = f.tell()

    def _apply(self, row: dict[str, Any]) -> None:
        kind = row.get("kind", "call")
        if kind == "hold":
            self._holds[row["id"]] = (row["day"], float(row["amount"]), row.get("reader"))
        elif kind == "release":
            self._holds.pop(row["hold"], None)
        elif kind == "call":
            self._holds.pop(row.get("hold"), None)
            cost = float(row["cost"])
            self._spent[row["day"]] = self._spent.get(row["day"], 0.0) + cost
            if row.get("reader"):
                key = (row["day"], row["reader"])
                self._reader_spent[key] = self._reader_spent.get(key, 0.0) + cost
        else:
            raise ValueError(kind)

    def _append(self, f, row: dict[str, Any]) -> None:
        f.seek(0, 2)
        f.write((json.dumps(row) + "\n").encode())
        f.flush()
        self._apply(row)
        self._offset = f.tell()

    def _committed(self, day: str) -> float:
        return self._spent.get(day, 0.0) + sum(amount for d, amount, _ in self._holds.values() if d == day)

    def _reader_committed(self, day: str, reader: str) -> float:
        return self._reader_spent.get((day, reader), 0.0) + sum(
            amount for d, amount, who in self._holds.values() if d == day and who == reader)

    def reader_total(self, reader: str, day: str | None = None) -> float:
        """One reader's spend on ``day`` (UTC; today by default), counting their open reservations in full."""
        with self._locked(create=False):
            return self._reader_committed(day or _today(), reader)

    def for_reader(self, reader: str | None) -> Ledger | ReaderLedger:
        """This ledger as one answer for ``reader`` sees it: the reader's cap applies beside the total."""
        return ReaderLedger(self, reader) if reader else self

    def day_total(self, day: str | None = None) -> float:
        """Spend on ``day`` (UTC; today by default), counting open reservations in full."""
        with self._locked(create=False):
            return self._committed(day or _today())

    def check_day(self, reader: str | None = None) -> None:
        """Refuse an answer when today's cap, or the reader's own cap for today, is already used up."""
        with self._locked(create=False):
            day = _today()
            used = self._committed(day)
            mine = self._reader_committed(day, reader) if reader else 0.0
        if used + EPS >= self.day_cap:
            raise BudgetExceeded("day", f"today's ${self.day_cap:.2f} limit is reached (${used:.2f} used)")
        if reader and self.reader_cap and mine + EPS >= self.reader_cap:
            raise BudgetExceeded("reader", f"this reader's ${self.reader_cap:.2f} limit for today is reached "
                                           f"(${mine:.2f} used)")

    def reserve(self, *, answer_spent: float, input_usd: float, output_usd_per_token: float, max_tokens: int,
                min_tokens: int, conversation: str, reader: str | None = None) -> Hold:
        """Reserve the worst-case cost of one model call, or raise ``BudgetExceeded``.

        ``input_usd`` is the most the prompt can cost. The call gets as many
        output tokens as the tighter of the two caps still covers, at most
        ``max_tokens``; fewer than ``min_tokens`` is a refusal. With a ``reader`` the
        reader's own cap for the day is a third limit.
        """
        with self._locked() as f:
            day = _today()
            used = self._committed(day)
            limits = [(self.answer_cap - answer_spent, "answer"), (self.day_cap - used, "day")]
            mine = 0.0
            if reader and self.reader_cap:
                mine = self._reader_committed(day, reader)
                limits.append((self.reader_cap - mine, "reader"))
            left, scope = min(limits)
            room = left - input_usd
            if output_usd_per_token > 0:
                tokens = min(max_tokens, math.floor(room / output_usd_per_token + EPS)) if room >= 0 else -1
            else:
                tokens = max_tokens if room >= -EPS else -1
            if tokens < max(min_tokens, 1):
                if scope == "answer":
                    raise BudgetExceeded("answer", f"this answer has used ${answer_spent:.3f} of its ${self.answer_cap:.2f} "
                                                   "limit; the rest does not cover another model call")
                if scope == "reader":
                    raise BudgetExceeded("reader", f"this reader's ${self.reader_cap:.2f} limit for today is reached "
                                                   f"(${mine:.2f} used)")
                raise BudgetExceeded("day", f"today's ${self.day_cap:.2f} limit is reached (${used:.2f} used)")
            hold = Hold(id=uuid.uuid4().hex[:16], day=day, amount=input_usd + tokens * output_usd_per_token,
                        max_tokens=tokens, reader=reader or None)
            row = {"kind": "hold", "id": hold.id, "at": _now(), "day": day, "amount": hold.amount,
                   "conversation": conversation}
            if hold.reader:
                row["reader"] = hold.reader
            self._append(f, row)
            return hold

    def settle(self, hold: Hold, cost: float, *, conversation: str, model: str, usage: dict | None = None,
               estimated: bool = False, answer: str | None = None) -> dict[str, Any]:
        """Replace a reservation with the call's cost. The cost counts on the day the reservation was made.

        ``answer`` names the answer the call belongs to, so its spend can be read back call by call
        (``calls_of``). The row written is returned.
        """
        usage = usage or {}
        row = {"kind": "call", "hold": hold.id, "at": _now(), "day": hold.day, "conversation": conversation,
               "model": model, "cost": cost, "reserved": hold.amount,
               "prompt_tokens": usage.get("prompt_tokens"), "completion_tokens": usage.get("completion_tokens"),
               "reasoning_tokens": (usage.get("completion_tokens_details") or {}).get("reasoning_tokens"),
               "cached_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens")}
        if estimated:
            row["estimated"] = True
        if answer:
            row["answer"] = answer
        if usage.get("cost_basis"):
            row["cost_basis"] = usage["cost_basis"]
        if hold.reader:
            row["reader"] = hold.reader
        with self._locked() as f:
            self._append(f, row)
        return row

    def calls_of(self, answer: str) -> list[dict[str, Any]]:
        """The model calls of one answer, in order, as the ledger holds them (``call_line`` of each row)."""
        if not self.path.exists():
            return []
        out = []
        # A read of its own: it does not hold the lock that reservations wait on.
        with self.path.open("rb") as f:
            fcntl.flock(f, fcntl.LOCK_SH)
            try:
                for raw in f.read().splitlines():
                    # A cheap test first: the file holds every call of every day.
                    if answer.encode() not in raw:
                        continue
                    try:
                        row = json.loads(raw)
                    except ValueError:
                        continue
                    if row.get("kind", "call") == "call" and row.get("answer") == answer:
                        out.append(call_line(row))
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)
        return out

    def release(self, hold: Hold) -> None:
        """Give back a reservation whose call was never sent, so cost nothing."""
        with self._locked() as f:
            self._append(f, {"kind": "release", "hold": hold.id, "at": _now()})

    def status(self, reader: str | None = None) -> dict:
        used = self.day_total()
        out = {"day_spent_usd": round(used, 4), "day_cap_usd": self.day_cap, "answer_cap_usd": self.answer_cap,
               "available": used + EPS < self.day_cap}
        if reader and self.reader_cap:
            mine = self.reader_total(reader)
            out.update(reader_spent_usd=round(mine, 4), reader_cap_usd=self.reader_cap)
            out["available"] = out["available"] and mine + EPS < self.reader_cap
        return out


class ReaderLedger:
    """A ledger bound to one front-end reader, with the interface the agent uses (``agent.answer``)."""

    def __init__(self, ledger: Ledger, reader: str):
        self.ledger, self.reader = ledger, reader

    def check_day(self) -> None:
        self.ledger.check_day(self.reader)

    def reserve(self, **kw: Any) -> Hold:
        return self.ledger.reserve(**kw, reader=self.reader)

    def settle(self, hold: Hold, cost: float, **kw: Any) -> dict[str, Any]:
        return self.ledger.settle(hold, cost, **kw)

    def release(self, hold: Hold) -> None:
        self.ledger.release(hold)

    def status(self) -> dict:
        return self.ledger.status(self.reader)
