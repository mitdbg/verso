"""Which kind of question this is, and how hard the model should think about it.

Ask ran every model turn at one reasoning effort (``xhigh``). Many questions need no
such deliberation: "what is Munich 10030", "how many property cards name Haberstock".

``ATLAS_CHAT_STRATEGY`` chooses:

* ``fixed`` (the default, and the behaviour before this setting): every turn
  at ``ATLAS_CHAT_REASONING_EFFORT``.
* ``routed``: a program, not a model, sorts the question by its wording into
  ``lookup`` (one named thing), ``count`` (how many, which most, top N) or
  ``research`` (everything else), and each kind has its own effort
  (``ATLAS_CHAT_EFFORT_LOOKUP``, default ``low``; ``ATLAS_CHAT_EFFORT_COUNT``,
  default ``medium``; research keeps ``ATLAS_CHAT_REASONING_EFFORT``). A lookup
  or count question that is still reading after ``ATLAS_CHAT_ESCALATE_AFTER``
  lookups was harder than its wording: the rest of the answer runs at the full
  effort. The tools offered are the same on every route.

The sorting costs no model call and no time. It is a guess from wording, so it
errs toward ``research``: a question is a lookup or a count only when it looks
plainly like one. What the routed strategy does to accuracy is not measured
yet; the benchmark has a lane for it (``eval/benchmark/README.md``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

STRATEGIES = ("fixed", "routed")
ROUTES = ("lookup", "count", "research")

_COUNT = re.compile(
    r"\b(how many|how much|number of|count of|counts?\b|the most\b|most (?:attested|common|frequent|often)|fewest|"
    r"top \d+|top (?:three|five|ten)|rank(?:ed|ing|s)?\b|largest|biggest|smallest|distribut\w+|"
    r"per (?:place|period|source|century|site|museum|author|work)|by (?:place|period|source|century)\b|"
    r"share of|proportion|percentage|how often|dominat\w+)", re.I)
_LOOKUP = re.compile(
    r"^\s*(what is|what's|what was|what are|who is|who was|who were|where is|where was|when was|show me|show|open|find|"
    r"look up|tell me about|describe|what does .{1,60} mean|define)\b", re.I)
#: Wording that makes a question more than a lookup or a count, however it starts.
_HARD = re.compile(
    r"\b(why|compare|comparison|versus|vs\.?|relationship|relate|difference|differ|both|across|between|"
    r"change|trend|over time|explain|evidence for|suggest|imply|surpris\w+|and which|and how|and where|and what|"
    r"and when|, which|, and)\b", re.I)


@dataclass(frozen=True)
class Plan:
    """How one answer will run."""
    strategy: str
    route: str
    #: The reasoning effort of the first turns, and of the turns after ``escalate_after`` lookups.
    effort: str | None
    full_effort: str | None
    escalate_after: int

    def effort_at(self, calls: int) -> str | None:
        return self.effort if calls <= self.escalate_after else self.full_effort


def classify(question: str, view: dict[str, Any] | None = None) -> str:
    """``lookup``, ``count`` or ``research``, from the wording alone."""
    q = " ".join((question or "").split())
    words = len(q.split())
    if not q or _HARD.search(q) or q.count("?") > 1:
        return "research"
    if _COUNT.search(q) and words <= 28:
        return "count"
    if _LOOKUP.search(q) and words <= 14:
        return "lookup"
    return "research"


def plan(question: str, view: dict[str, Any] | None, cfg: Any) -> Plan:
    full = cfg.reasoning_effort
    if getattr(cfg, "strategy", "fixed") != "routed":
        return Plan("fixed", "research", full, full, 0)
    route = classify(question, view)
    effort = {"lookup": cfg.effort_lookup, "count": cfg.effort_count}.get(route, full)
    return Plan("routed", route, effort, full, cfg.escalate_after)
