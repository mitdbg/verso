"""Small readers the plugins share."""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Any, Optional


def number(text: Any) -> Optional[float]:
    """A decimal from text, or None."""
    try:
        value = float(str(text).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def fold(text: str) -> str:
    """Lower case without accents."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def words(text: str) -> list[str]:
    return re.findall(r"[a-z]+", fold(text))


def names(text: Any) -> list[str]:
    """A JSON list of names as text."""
    if not text:
        return []
    value = json.loads(text)
    return [str(v) for v in value] if isinstance(value, list) else []


def numbers(text: Any) -> list[float]:
    """A JSON list of decimals as text."""
    return [n for n in (number(v) for v in names(text)) if n]


def own_cards(subject: dict, cards: list) -> list:
    """The cards that are this item's own. A card read from a range of numbers is never one. A
    sub-number such as 909/4 owns only the cards that state 4: its siblings' cards say nothing
    about it, for or against, and a sub-number read only from a depot number is too weak."""
    exact = [c for c in cards if c.get("a_match_kind") == "exact"]
    verbatim = str(subject.get("a_number_verbatim") or "")
    if "/" not in verbatim:
        return exact
    sub = verbatim.split("/", 1)[1].strip()
    return [c for c in exact if c.get("a_sub_number") == sub and c.get("a_sub_basis") == "stated"]
