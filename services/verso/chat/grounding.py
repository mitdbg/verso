"""Check a finished answer against what the conversation actually read.

Two things a program can decide without a model:

* **A cited record that no lookup returned.** Every node id the answer cites
  (in square brackets, or written bare) must occur in the reply of a lookup
  that succeeded, in this answer or an earlier one of the conversation, or in
  what the reader gave (the question, the view, the reader's earlier
  messages). An id the model wrote itself, in a tool call's arguments or in an
  earlier answer, proves nothing: it counts only when a reply holds it.
* **A number that came from no lookup.** Every number of two or more digits
  must occur in a successful reply or in what the reader gave, or follow from
  numbers that do (a sum, a difference, a share).

Neither is removed from the answer. Both are listed, and Atlas shows them as
"not checked", so the reader sees which statements rest on a record and which
on the model.

What this cannot see: a sentence that misreads a record it did retrieve (the
right number given to the wrong city), a claim of completeness ("these are all
of them"), or prose with no id and no number. The benchmark's retrieval judge
finds those with a model; this check is the part that needs none.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from itertools import combinations
from typing import Any

#: A node id: a lower-case prefix, then ``:segment`` parts (pleiades:736983, work:greekLit:tlg0012.tlg001,
#: docver:provenance:...). A segment starts with a letter or digit, so ``http://`` is not one.
ID_RE = re.compile(r"(?<![A-Za-z0-9_/:.@-])([a-z][a-z0-9_]*(?::[A-Za-z0-9][A-Za-z0-9_.\-/%@~+]*)+)")
#: A number: digits with optional thousands separators and a decimal part, not glued to a word.
NUM_RE = re.compile(r"(?<![\w.,])(\d{1,3}(?:[,\u202f\u00a0 ]\d{3})+|\d+)(\.\d+)?(?![\w])")
#: The same in an answer, where a unit may be glued on ("350km") and "No.99999" is still a number.
_STATED_RE = re.compile(r"(?<![A-Za-z0-9_,])(?<!\d\.)(\d{1,3}(?:[,\u202f\u00a0 ]\d{3})+|\d+)(\.\d+)?(?!\d)(?![,.]\d)")
_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
_ABOUT = re.compile(r"(about|roughly|approximately|around|nearly|almost|some|over|under|more than|fewer than|less than|c\.|ca\.|~)\s*$", re.I)
_CITE_ID = r"[a-z][a-z0-9_]*:[^\]\s,;]+"
CITATION = re.compile(rf"\[({_CITE_ID}(?:\s*[;,]\s*{_CITE_ID})*)\](?!\()")
_URL = re.compile(r"https?://\S+")
_LINK_TARGET = re.compile(r"\]\([^)\s]*\)")
_CODE = re.compile(r"```[\s\S]*?```|`[^`\n]*`")
#: A line of a reply that says the thing asked for is not there.
_NOTHING = re.compile(r"\b(no node|not found|no such|does not exist|could not find|no results?|no match(?:es)?|nothing (?:found|linked|matches)|0 (?:rows|results|records|matches|of 0))\b|\"(?:matched|count|total)\":\s*0\b", re.I)
_ID_CHAR = r"[A-Za-z0-9_.\-/%@~+:]"
#: Words that make a number an ordinal or a label, not a quantity ("5th century", "Book 12").
_ORDINAL = re.compile(r"^(st|nd|rd|th)\b")
#: The smallest number worth checking; smaller ones are counts of list items, ordinals and the like.
MIN_NUMBER = 10


def ids_in(text: str) -> list[str]:
    """Node-id-shaped strings in ``text``, in order, without repeats."""
    seen: dict[str, None] = {}
    for match in ID_RE.findall(text or ""):
        seen.setdefault(match.rstrip(".-/:"), None)
    return list(seen)


def cited_ids(text: str) -> list[str]:
    """Ids the answer cites in square brackets, in order (also a URL written there by mistake)."""
    seen: dict[str, None] = {}
    for group in CITATION.findall(text or ""):
        for part in re.split(r"\s*[;,]\s*", group):
            seen.setdefault(part.strip().rstrip(".)"), None)
    return list(seen)


def _canon(whole: str, frac: str) -> Decimal | None:
    try:
        return Decimal(re.sub(r"[,   ]", "", whole) + (frac or ""))
    except InvalidOperation:
        return None


def numbers_in(text: str, *, drop_ids: bool = True) -> list[Decimal]:
    """Numbers written in ``text``; signs are dropped, so "310 BCE" and "-310" are both 310."""
    if drop_ids:
        text = ID_RE.sub(" ", text or "")
    out: list[Decimal] = []
    for whole, frac in NUM_RE.findall(text or ""):
        value = _canon(whole, frac)
        if value is not None:
            out.append(value)
    return out


@dataclass(frozen=True)
class Read:
    """One tool call of the answer and what came back."""
    tool: str
    args: dict[str, Any]
    text: str
    is_error: bool = False


def _strings(value: Any) -> list[str]:
    """Every text value inside a call's arguments."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, (list, tuple)):
        return [s for v in value for s in _strings(v)]
    return []


def _reply_text(read: Read) -> str:
    """The part of a reply that reports records, without what it only repeats from the call.

    A reply often repeats what the call asked for, and that shows nothing exists. Two rules:

    * Free text the call sent (a query, a filter value) is taken out of the reply wherever it is
      repeated word for word, so an id or a number the model put inside it is not evidence.
    * An argument that is exactly a node id (a read of one record) counts only when the reply does
      not say, near its start, that nothing was found.

    This is a judgement on text, not a proof. A tool that answers a read of a record that does not
    exist with a success and an unusual wording would still ground that id; the graph server marks
    such a read as an error, and a failed read is never evidence.
    """
    text = read.text or ""
    args = read.args if isinstance(read.args, dict) else {}
    sent = [s.strip() for s in _strings(args) if isinstance(s, str) and s.strip()]
    exact = {s for s in sent if ID_RE.fullmatch(s)}
    for phrase in sorted({s for s in sent if s not in exact and len(s) >= 3}, key=len, reverse=True):
        if ID_RE.search(phrase) or NUM_RE.search(phrase):
            text = text.replace(phrase, " ")
            text = text.replace(json.dumps(phrase, ensure_ascii=False)[1:-1], " ")
    if exact and _NOTHING.search(text[:400]):
        for node_id in exact:
            text = re.sub(rf"(?<![A-Za-z0-9_]){re.escape(node_id)}(?![A-Za-z0-9_])", " ", text)
    return text


@dataclass
class Evidence:
    """Everything an answer may rest on."""
    ids: set[str] = field(default_factory=set)
    numbers: set[Decimal] = field(default_factory=set)
    text: str = ""

    def add_text(self, text: str) -> None:
        self.text += "\n" + text
        self.ids.update(ids_in(text))
        self.numbers.update(numbers_in(text, drop_ids=False))


def evidence(reads: list[Read], given: list[str], *, earlier_ids: set[str] | None = None,
             earlier_numbers: set[str] | None = None) -> Evidence:
    """What the successful reads returned, plus what the reader gave and what earlier answers retrieved."""
    ev = Evidence()
    for read in reads:
        if not read.is_error:
            ev.add_text(_reply_text(read))
    return with_given(ev, given, earlier_ids=earlier_ids, earlier_numbers=earlier_numbers)


def retrieved(ev: Evidence) -> tuple[set[str], set[str]]:
    """The ids and numbers of an evidence made from reads alone, to remember for the conversation's next answer."""
    return set(ev.ids), {format(n, "f") for n in ev.numbers if n.is_finite()}


def with_given(read: Evidence, given: list[str], *, earlier_ids: set[str] | None = None,
               earlier_numbers: set[str] | None = None) -> Evidence:
    """``read`` (what this answer's reads returned) plus what the reader gave and what earlier answers retrieved."""
    ev = Evidence(set(read.ids), set(read.numbers), read.text)
    for text in given:
        if text:
            ev.add_text(text)
    ev.ids.update(earlier_ids or ())
    for n in earlier_numbers or ():
        try:
            value = Decimal(n)
        except InvalidOperation:
            continue
        if value.is_finite():
            ev.numbers.add(value)
    return ev


def _plain(answer: str) -> str:
    """The answer without code, link targets and URLs, whose digits are not statements."""
    text = _CODE.sub(" ", answer or "")
    text = _LINK_TARGET.sub("]", text)
    return _URL.sub(" ", text)


def _stated_numbers(answer: str, prefixes: set[str]) -> list[tuple[Decimal, str, bool]]:
    """Numbers the answer states as quantities: (value, as written, said to be approximate).

    Digits inside a node id are not a number, but only for kinds of id the conversation has seen:
    "total:99999" is a number with a label, not a record.
    """
    def blank(m: re.Match) -> str:
        token = m.group(0)
        known = token.split(":", 1)[0] in prefixes or "/" in token or token.count(":") > 1
        return " " * len(token) if known else token

    text = _DATE.sub(lambda m: " " * len(m.group(0)), ID_RE.sub(blank, _plain(answer)))
    out: list[tuple[Decimal, str, bool]] = []
    seen: set[Decimal] = set()
    for m in _STATED_RE.finditer(text):
        value = _canon(m.group(1), m.group(2) or "")
        if value is None or value in seen or value < MIN_NUMBER:
            continue
        after = text[m.end():m.end() + 3]
        if _ORDINAL.match(after) or (value == 100 and after.lstrip().startswith("%")):
            continue
        line_start = text.rfind("\n", 0, m.start()) + 1
        if value <= 99 and re.fullmatch(r"\s*", text[line_start:m.start()]) and after[:1] in (".", ")"):
            continue   # "12." at the start of a line numbers a list item
        seen.add(value)
        out.append((value, m.group(0), bool(_ABOUT.search(text[max(0, m.start() - 16):m.start()]))))
    return out


def _rounded_from(value: Decimal, numbers: set[Decimal]) -> bool:
    """Whether ``value`` ("roughly 82,000") is a number that was read, rounded to the precision it is written at."""
    if value != value.to_integral_value():
        return False
    if value.adjusted() > 15:
        return False
    digits = str(int(value))
    zeros = len(digits) - len(digits.rstrip("0"))
    if zeros < 1:
        return False
    unit = Decimal(10) ** zeros
    return any(n != value and abs(n - value) <= unit / 2 for n in numbers)


def _close(a: Decimal, b: Decimal, places: int) -> bool:
    return abs(a - b) <= Decimal(1).scaleb(-places) / 2 + Decimal("1e-9")


def _derived(value: Decimal, text: str, pool: list[Decimal]) -> bool:
    """Whether ``value`` follows from checked numbers: a sum or difference of two or three, or a share in per cent."""
    places = max(0, -value.as_tuple().exponent) if isinstance(value.as_tuple().exponent, int) else 0
    pool = [p for p in dict.fromkeys(pool) if p != value][:60]
    for a, b in combinations(pool, 2):
        if a + b == value or abs(a - b) == value:
            return True
        for x, y in ((a, b), (b, a)):
            if y and (_close(x / y * 100, value, places) or (places and _close(x / y, value, places))):
                return True
    if len(pool) <= 24:
        for a, b, c in combinations(pool, 3):
            if a + b + c == value:
                return True
    return False


def _occurs(node_id: str, text: str) -> bool:
    """Whether ``text`` holds exactly this id: not as the start or the end of a longer one."""
    core = node_id.rstrip(".-/:")
    return bool(core) and re.search(rf"(?<!{_ID_CHAR}){re.escape(core)}(?!{_ID_CHAR})", text) is not None \
        or bool(core) and re.search(rf"(?<!{_ID_CHAR}){re.escape(core)}[.\-/:]*(?!{_ID_CHAR})", text) is not None


def check(answer: str, ev: Evidence) -> dict[str, Any]:
    """Which cited ids and stated numbers of ``answer`` have nothing behind them.

    Returns ``{"ids": {"cited", "not_checked"}, "numbers": {"stated", "not_checked", "derived"}, "ok"}``.
    """
    cited = cited_ids(answer)
    prefixes = {i.split(":", 1)[0] for i in ev.ids}
    # A bare id is checked when its kind is known, or when its shape leaves no doubt (a path or a second colon).
    bare = [i for i in ids_in(_URL.sub(" ", answer)) if i.split(":", 1)[0] in prefixes or "/" in i or i.count(":") > 1]
    ids = list(dict.fromkeys([*cited, *bare]))
    missing = [i for i in ids if i not in ev.ids and not _occurs(i, ev.text)]
    stated = _stated_numbers(answer, prefixes | {i.split(":", 1)[0] for i in cited})
    grounded = [v for v, _, _ in stated if v in ev.numbers]
    unchecked: list[str] = []
    derived: list[str] = []
    for value, text, about in stated:
        if value in ev.numbers:
            continue
        # A share, a sum or a rounding the answer works out from checked numbers is arithmetic, not a record.
        if _derived(value, text, grounded) or (about and _rounded_from(value, ev.numbers)):
            derived.append(text)
        else:
            unchecked.append(text)
    return {"ids": {"cited": len(ids), "not_checked": missing},
            "numbers": {"stated": len(stated), "not_checked": unchecked, "derived": derived},
            "ok": not missing and not unchecked}
