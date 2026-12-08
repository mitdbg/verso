"""What one conversation has already read, kept in this process for a while.

The server keeps no conversation text: the browser sends the earlier turns.
This holds only what the agent's tools returned, per conversation, for two
uses:

* a read repeated with the same arguments is answered from here, so a
  follow-up question does not pay for the same lookups again (the generation
  is pinned, so a reply cannot go stale);
* the grounding check (``grounding.py``) knows which record ids and numbers
  an earlier answer of the conversation retrieved, so a follow-up that cites
  them again is not marked "not checked".

Entries leave after ``ttl_s`` without use, and the oldest conversations and
replies leave first when a limit is reached. A conversation is keyed by the
client and its id, so one reader cannot be handed another's cache by guessing
an id (the replies are graph reads either way, never personal data).
"""
from __future__ import annotations

import json
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from typing import Any

#: Arguments that continue an earlier read in one server session: never answered from here.
_SESSION_ARGS = ("next", "continuation_token")


def call_key(name: str, args: dict[str, Any]) -> str | None:
    if any(k in args for k in _SESSION_ARGS):
        return None
    try:
        return name + " " + json.dumps(args, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return None


@dataclass
class Conversation:
    replies: OrderedDict[str, str] = field(default_factory=OrderedDict)
    size: int = 0
    #: Record ids and numbers that replies of earlier answers held.
    ids: set[str] = field(default_factory=set)
    numbers: set[str] = field(default_factory=set)
    used: float = 0.0
    hits: int = 0


class Memory:
    def __init__(self, *, ttl_s: float = 3600.0, max_conversations: int = 200, max_bytes: int = 2_000_000,
                 max_replies: int = 400, clock=time.monotonic):
        self._ttl, self._max, self._bytes, self._replies, self._clock = ttl_s, max_conversations, max_bytes, max_replies, clock
        self._all: OrderedDict[str, Conversation] = OrderedDict()

    def conversation(self, key: str, generation: str = "") -> Conversation:
        """The conversation's memory, made when new. A new generation is a new memory."""
        now = self._clock()
        for old in [k for k, c in self._all.items() if now - c.used > self._ttl]:
            del self._all[old]
        key = f"{generation}|{key}"
        conv = self._all.get(key)
        if conv is None:
            conv = self._all[key] = Conversation()
            while len(self._all) > self._max:
                self._all.popitem(last=False)
        self._all.move_to_end(key)
        conv.used = now
        return conv

    def get(self, conv: Conversation, name: str, args: dict[str, Any]) -> str | None:
        key = call_key(name, args)
        found = conv.replies.get(key) if key else None
        if found is not None:
            conv.replies.move_to_end(key)   # type: ignore[arg-type]
            conv.hits += 1
        return found

    def put(self, conv: Conversation, name: str, args: dict[str, Any], text: str) -> None:
        """Keep a successful reply. Failed reads are never kept: they may succeed next time."""
        key = call_key(name, args)
        if key is None or len(text) > self._bytes // 4:
            return
        if key in conv.replies:
            conv.size -= len(conv.replies[key])
        conv.replies[key] = text
        conv.size += len(text)
        while conv.replies and (conv.size > self._bytes or len(conv.replies) > self._replies):
            _, dropped = conv.replies.popitem(last=False)
            conv.size -= len(dropped)

    def __len__(self) -> int:
        return len(self._all)
