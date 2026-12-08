#!/usr/bin/env python3
"""Export the places records name as one small read-only SQLite file for the Atlas map.

    python export_places.py --folder <the findings folder>

It reads ``records.sqlite`` in that folder, read-only, and writes ``places.sqlite`` beside it. It
needs no database, no network and no model. Atlas reads the file with ``services/atlas/placemap.py``.

A row here is a statement in a source, not a fact about ownership or about where a work was. Each
keeps the place as written, the source's own words and how it was read. Coordinates come only from
``reference/places.yaml``, a reviewed list drawn from Wikidata (CC0). Nothing is geocoded here, and
nothing is guessed: a name the list does not hold, a name that fits two places with nothing to tell
them apart, and a name that contradicts what follows it ("Paris, Texas") stay unresolved and are
counted. A country is too broad to draw and is counted apart.

Structured fields come first: a card's depot, a collecting point from the card's series, a museum,
a notice's location, an ownership step's place. Reading text comes second, is marked as such and
has a measured accuracy: a place in an ownership step or a notice's history, and a card's arrival
and exit from the National Archives' machine reading.

A chain of stops stays in the order its record gives. Where two stops cannot be joined, because the
dates leave a gap or a step between them has no place, the file says so and the map draws no line.
A stop of one record joins another record's stops only on what a source states, with the numbers
and the work's own details agreeing, and the row says why. That is a reason to read them together,
not proof that they are one object.

Only ``records.sqlite`` is read. Photo links are never used to join records. POP photographs, the
Dutch portal, NEPIP and restitution decisions are not in it, and ``FIELDS_READ`` names every field
this reads, so a notice's "Restitution" field stays out.
"""
from __future__ import annotations

import argparse
import collections
import dataclasses
import functools
import json
import re
import sqlite3
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

import yaml

SCHEMA = "1"
GAZETTEER = Path(__file__).resolve().parent / "reference" / "places.yaml"
#: The notice fields read here. No other field of a notice reaches the file.
FIELDS_READ = ("Historique", "Localisation", "Établissement affectataire", "Autres numéros")
LAYERS = {"depot": "Wartime depots and collecting points", "museum": "Museums now", "owner": "Owners and dealers", "exit": "Sent from collecting points", "sale": "Auction sales, 1930 to 1945"}
#: How a row was read. The map says these words beside the row.
HOW = {"field": "A field of the record.", "machine": "Read from the National Archives' machine reading of the card, which has errors.",
       "series": "The card's series names the collecting point. Any date comes from the machine reading of the card, which has errors.",
       "text": "Read by pattern from the ownership text. Check it against the words."}
WORDS_LIMIT = 1200
NOW = datetime.now(timezone.utc).year
#: The collecting point each card series was written at.
SERIES_POINT = {"Munich accession cards": "ccp-munich", "Munich transfer cards": "ccp-munich", "Munich Linz cards": "ccp-munich", "Munich restitution cards": "ccp-munich",
                "Wiesbaden accession cards": "ccp-wiesbaden", "Marburg cards": "ccp-marburg"}
CLOSE_CM = 2.0
WAR_START = 1939
#: The first year a card's exit can be: an earlier date in that block is a machine-reading slip or another note.
FIRST_EXIT = 1945
#: A citation in square brackets, as the Art Institute and the National Gallery write them, is not a step's place.
_CITATION = re.compile(r"\[[^\]]*\]?")
#: Sentences about a restitution decision. They stay out of this file: the record page has the source in full.
#: An heir alone is no decision: "adjugé aux héritiers" is a sale.
_RESTITUTION = re.compile(r"indemnisation\s+des\s+victimes|\bCIVS\b|ayants?[- ]droits?|Tribunal\s+(?:Administratif|Judiciaire)|Cour\s+(?:de\s+Cassation|d.Appel)|radi[ée]e?s?\s+(?:par\s+arr|de\s+l.inventaire|des\s+inventaires)"
                          r"|Situation\s+r[ée]gl[ée]e|restitu\w+[^.;]{0,80}h[ée]ritiers|h[ée]ritiers[^.;]{0,80}restitu|(?:d[ée]cid[ée]|accord[ée]|recommand[ée]|demande\s+de)\s+(?:la\s+)?restitution"
                          r"|Restitutions?\s+Committee|Restitutiecommissie|restituted\s+to|restitution\s+to\s+the\s+heirs|returned\s+to\s+the\s+heirs", re.I)
#: Words before a name that make it part of a number.
_NUMBERED = re.compile(r"(?:num[ée]ros?|n°|\bno\.?)\s*$", re.I)
#: Words that show "Linz" means the museum planned there, not the town.
_PLANNED_WORDS = re.compile(r"mus[ée]e|museum|f[üu]e?hrer|hitler|sonderauftrag|posse\b|collection", re.I)
#: What may stand between two towns one step names at once: "Paris and New York", "London, New York, and Paris".
_TOGETHER = re.compile(r"\s*(?:,\s*)?(?:and(?:\s+later)?|et|&|/)?\s*,?\s*", re.I)

#: A sentence ends at a full stop after a word of three letters or more, or after a footnote mark, so initials do not end one.
_SENTENCE = re.compile(r"(?<=\w\w\w[.!?])\s+(?=[A-ZÀ-Ý«\"])|(?<=\)[.!?])\s+(?=[A-ZÀ-Ý«\"])|(?<=;)\s+|\n+")
_YEAR = re.compile(r"\b(19[0-9]{2}|18[0-9]{2}|20[0-2][0-9])\b")
_NOT_A_YEAR = re.compile(r"(?:num[ée]ros?|n°|inv\.?|inventaire)\s*(?:d'inventaire\s*)?\d[\d/ ]*", re.I)
#: A person's life dates in brackets are no date of the work: "Dietrich (1892-1949)".
_LIFE = re.compile(r"[(\[]\s*(?:v\.\s*|ca?\.\s*|vers\s*|né[e]?\s*)?\d{3,4}\s*[-–—/]\s*(?:v\.\s*|ca?\.\s*)?\d{3,4}\s*[)\]]")
_DATE = re.compile(r"(?<![\d.])(\d{1,2})\s*[.\-/]\s*(\d{1,2})\s*[.\-/]\s*(?:19)?(4[0-9]|5[0-2])(?![\d])")
_ARRIVAL_BLOCK = re.compile(r"Arr\w*\s*Date(.*?)(?:History\s+and\s+Ownership|Condition\s+and\s+Repair|Location\s*:|$)", re.S | re.I)
_EXIT = re.compile(r"(?<![\d.])(\d{1,2}\s*[.\-/]\s*\d{1,2}\s*[.\-/]\s*(?:19)?(?:4[0-9]|5[0-2]))[\s,.]*\b(?i:to|nach)\s+([^\n]{2,50})")
_ERR_PARIS = re.compile(r"IN\s+PARIS\s*:?\s*\n\s*(\d{1,2}\s*[.\-/]\s*\d{1,2}\s*[.\-/]\s*(?:19)?4[0-4])\b")
_WIESBADEN_DEPOT = re.compile(r"^(?:WIE\s*)?[\d/.,-]+\s+([^\d\s][^\d]{2,40})$", re.I)
_MUNICH_TOKEN = re.compile(r"\b(?:munchen|muenchen|munich|mchn|mnch|muchen)\b")
_MUNICH_PREFIX = re.compile(r"^(?:(?:mu|mue|mun|muen)\s+[a-z]|(?:pasing|nymphenburg|neuaubing)\b)")
_ATOM_SPLIT = re.compile(r"\s*;\s*|\s+and\s+later\s+|\s+and\s+|\s*/\s*|\s+et\s+")
_TAIL = re.compile(r"[)\].,:;\s]+$")
_PARENS = re.compile(r"\([^)]*\)?")


def fold(text: Any) -> str:
    """A name as the list matches it: no case, no accents, no punctuation."""
    plain = unicodedata.normalize("NFKD", str(text).replace("ß", "ss").replace("’", "'"))
    return " ".join("".join(c if c.isalnum() else " " for c in plain if not unicodedata.combining(c)).casefold().split())


@dataclasses.dataclass(frozen=True)
class Place:
    id: str
    name: str
    lat: float
    lon: float
    country: str
    kind: str
    state: Optional[str] = None
    qid: Optional[str] = None
    #: The years a depot or collecting point worked, to date a statement with no date of its own.
    span: Optional[tuple[int, int]] = None
    note: Optional[str] = None


@dataclasses.dataclass(frozen=True)
class Hit:
    """What a written name came to. ``status`` is placed, broad or unresolved."""
    status: str
    place: Optional[Place] = None
    reason: Optional[str] = None
    country: Optional[str] = None


class Gazetteer:
    """The reviewed list. An alias may belong to two places: then a qualifier has to choose."""

    def __init__(self, data: dict[str, Any]):
        self.places: dict[str, Place] = {}
        self.aliases: dict[str, list[Place]] = collections.defaultdict(list)
        self.free: dict[str, Place] = {}      # names so particular they count wherever they appear
        self.museums: dict[str, Place] = {}
        for row in data["places"]:
            place = Place(row["id"], row["name"], float(row["lat"]), float(row["lon"]), row["country"], row["kind"], row.get("state"), row.get("qid"),
                          tuple(row["span"]) if row.get("span") else None, row.get("note"))
            if place.id in self.places:
                raise SystemExit(f"a place listed twice: {place.id}")
            self.places[place.id] = place
            for alias in {fold(place.name), *(fold(a) for a in row.get("aliases", []))}:
                if place not in self.aliases[alias]:
                    self.aliases[alias].append(place)
            for alias in row.get("free", []):
                self.free[fold(alias)] = place
            for alias in row.get("museums", []):
                self.museums[fold(alias)] = place
        self.needs_qualifier = {fold(n) for n in data.get("needs_qualifier", [])}
        self.regions = {fold(a): (r["name"], r.get("country")) for r in data.get("regions", []) for a in [r["name"], *r.get("aliases", [])]}
        self.planned = data.get("planned") or {}
        self.not_places = {fold(n["name"]): n["reason"] for n in data.get("not_places", [])}
        self.qualifiers = {fold(q): v for q, v in data.get("qualifiers", {}).items()}
        self.measured = data.get("measured") or {}
        names = sorted({*self.aliases, *self.free}, key=len, reverse=True)
        # Accents and case are matched by the folded copy of the text.
        self._pattern = re.compile(r"(?<![a-z0-9])(" + "|".join(re.escape(n) for n in names) + r")(?![a-z0-9])") if names else None
        # A phrase that is not a place hides any town inside it: "musée de Linz" is no stop at Linz.
        phrases = sorted({fold(n["name"]) for n in data.get("not_places", []) if " " in fold(n["name"]) or n.get("in_text")}, key=len, reverse=True)
        self._blocked = re.compile(r"(?<![a-z0-9])(" + "|".join(re.escape(n) for n in phrases) + r")(?![a-z0-9])") if phrases else None

    def _choose(self, name: str, qualifier: Optional[str]) -> Hit:
        found = self.aliases.get(name, [])
        wanted = self.qualifiers.get(fold(qualifier)) if qualifier else None
        # A word that is itself a town ("Knoedler, London, New York") is a second place, not a qualifier.
        if wanted:
            fits = [p for p in found if fits_qualifier(p, wanted)]
            if len(fits) == 1:
                return Hit("placed", fits[0])
            if len(fits) > 1:
                return Hit("unresolved", reason="two places fit")
            if fold(qualifier or "") not in self.aliases:
                return Hit("unresolved", reason="its qualifier fits no place on the list")
        if len(found) == 1 and name not in self.needs_qualifier:
            return Hit("placed", found[0])
        return Hit("unresolved", reason="more than one place has this name")

    def town(self, written: str, context: str = "") -> Hit:
        """A place as a field writes it: "Paris", "Paris, France", "Cambridge" with "Cambridge, MA" in the step."""
        text = _TAIL.sub("", _PARENS.sub(" ", written)).strip()
        whole = fold(text)
        if whole in self.not_places:
            return Hit("unresolved", reason=self.not_places[whole])
        bits = [b.strip() for b in text.split(",") if b.strip()]
        if not bits:
            return Hit("unresolved", reason="not on the list")
        head = fold(bits[0])
        if head in self.not_places:
            return Hit("unresolved", reason=self.not_places[head])
        qualifier = bits[1] if len(bits) > 1 else None
        if head in self.regions and qualifier is None:
            return Hit("broad", reason=self.regions[head][0], country=self.regions[head][1])
        if head not in self.aliases:
            return Hit("unresolved", reason="not on the list")
        if qualifier is None and context:
            qualifier = self._qualifier_after(bits[0], context)
        return self._choose(head, qualifier)

    def _qualifier_after(self, name: str, context: str) -> Optional[str]:
        """The word after a name in its sentence, when it is a state or a country: "Cambridge, MA"."""
        found = re.search(re.escape(name) + r"\s*,\s*([A-Z][\w.]*(?:\s[A-Z][\w.]*)?)", context)
        if not found:
            return None
        words = found.group(1).rstrip(".")
        for candidate in (words, words.split(" ")[0]):
            if fold(candidate) in self.qualifiers:
                return candidate
        return None

    def depot(self, written: str) -> Hit:
        """A card's depot field. Munich streets and offices stay as written and are placed in Munich."""
        name = fold(_PARENS.sub(" ", written))
        whole = fold(written)
        for key in (whole, name, fold(written.split(",")[0])):
            if key in self.not_places:
                return Hit("unresolved", reason=self.not_places[key])
            if key in self.aliases:
                return self._choose(key, None)
        if _MUNICH_TOKEN.search(name) or _MUNICH_PREFIX.match(name):
            return Hit("placed", self.places["munich"])
        return Hit("unresolved", reason="not on the list")

    def museum(self, written: str) -> Hit:
        """A museum as its record names it: a museum on the list, or the town after the last comma."""
        whole = fold(written)
        if whole in self.museums:
            return Hit("placed", self.museums[whole])
        if "," in written:
            return self.town(written.rsplit(",", 1)[1])
        return Hit("unresolved", reason="not on the list")

    def read_together(self, text: str, lang: str) -> list[tuple[str, Hit, bool]]:
        """Places in order, each saying whether the text names it at once with the one before."""
        hits = sorted(self.read(text, lang), key=lambda h: h[0])
        out = []
        for i, (at, written, hit) in enumerate(hits):
            before = hits[i - 1] if i else None
            out.append((written, hit, bool(before) and _TOGETHER.fullmatch(text[before[0] + len(before[1]):at]) is not None))
        return out

    def read(self, text: str, lang: str) -> Iterator[tuple[int, str, Hit]]:
        """Places in ownership text, by rule. A town counts only where the sentence sets it as a place:
        after a comma, a bracket, "in", "at" or "à", and not as the start of a longer name."""
        if self._pattern is None:
            return
        folded = fold_keeping_length(text)
        blocked = [m.span(1) for m in self._blocked.finditer(folded)] if self._blocked else []
        for at, _end in blocked:
            yield at, text[at:_end], Hit("unresolved", reason=self.not_places[folded[at:_end]])
        last_end: Optional[int] = None
        for found in self._pattern.finditer(folded):
            start, end = found.span(1)
            name = found.group(1)
            written = text[start:end]
            if any(a <= start < b for a, b in blocked) or _NUMBERED.search(text[max(0, start - 12):start]):
                continue     # "(numéro Alt Aussee 295)" is a number, not a stop
            if name in self.free:
                last_end = end
                yield start, written, Hit("placed", self.free[name])
                continue
            # A town right after another, "London and New York", is set as that one was.
            follows = last_end is not None and _TOGETHER.fullmatch(text[last_end:start]) is not None
            if name not in self.aliases or not written[:1].isupper() or not sets_a_place(text, start, end, lang, follows):
                continue
            last_end = end
            # Every name the rule sets as a place is yielded, so a name it cannot resolve is counted.
            yield start, written, self.ownership(self._choose(name, self._qualifier_after(written, text)), text)

    def ownership(self, hit: Hit, context: str) -> Hit:
        """In ownership text a town can stand for a museum planned there and never built: no stop. Its own
        step decides. "il se trouve à Linz" is the town."""
        if hit.place is not None and hit.place.id in self.planned and _PLANNED_WORDS.search(context):
            return Hit("unresolved", reason=self.planned[hit.place.id])
        return hit


def fits_qualifier(place: Place, wanted: str) -> bool:
    """Whether a state or country written after a name fits a place on the list."""
    if wanted.startswith("US-"):
        return place.country == "US" and place.state in (None, wanted)
    return place.country == wanted


def fold_keeping_length(text: str) -> str:
    """The text lower-cased with accents off, each character for one, so positions stay the text's own."""
    out = []
    for ch in text:
        plain = "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c)).casefold()
        out.append(plain if len(plain) == 1 else ch.casefold()[:1] or " ")
    return "".join(c if c.isalnum() else " " for c in out)


_BEFORE_EN = re.compile(r"(?:^|[,(;:]\s*|\b(?:in|at|near)\s)$")
_BEFORE_FR = re.compile(r"(?:^|[,(;:]\s*|\bà\s|\bmus[ée]es?\s[^,;.]{0,50}\b(?:de|du)\s|\bmus[ée]es?\s[^,;.]{0,50}\bd'|\bgalerie\s[^,;.]{0,40}\bà\s)$", re.I)
_LONGER_NAME = re.compile(r"^\s+[A-ZÀ-Ý][a-zà-ÿ]")
_QUALIFIER_START = re.compile(r"^\s*(?:[,.;:)]|$|\b(?:sale|sold|by|to|from|until|in|and|et|chez|par|pour|en|le|la|l'|où|qui|à)\b)")


def sets_a_place(text: str, start: int, end: int, lang: str, follows: bool = False) -> bool:
    """Whether the words around a town's name set it as a place, not part of a person's or a firm's name."""
    before, after = text[max(0, start - 70):start], text[end:end + 30]
    if not follows and not (_BEFORE_FR if lang == "fr" else _BEFORE_EN).search(before):
        # "transféré de Munich à Paris" sets both towns.
        if not (lang == "fr" and before.endswith(" de ") and after.startswith(" à ")):
            return False
    if _LONGER_NAME.match(after):
        return False
    return bool(_QUALIFIER_START.match(after))


def sentences(text: str) -> list[str]:
    """A history's sentences. A semicolon inside brackets ends nothing, so a piece with an open bracket runs on."""
    out: list[str] = []
    for piece in (s.strip() for s in _SENTENCE.split(text)):
        if not piece:
            continue
        if out and out[-1].count("(") > out[-1].count(")"):
            out[-1] += " " + piece
        else:
            out.append(piece)
    return out


def years_in(sentence: str) -> list[tuple[int, int]]:
    """The years a sentence names, with their positions. A number the text calls a number is no year."""
    clean = _NOT_A_YEAR.sub(lambda m: " " * len(m.group(0)), _LIFE.sub(lambda m: " " * len(m.group(0)), sentence))
    return [(int(m.group(1)), m.start()) for m in _YEAR.finditer(clean)]


def nearest_year(years: list[tuple[int, int]], at: int) -> Optional[int]:
    """The year written nearest a place in its sentence; on a tie, the one after it."""
    if not years:
        return None
    return min(years, key=lambda y: (abs(y[1] - at), y[1] < at))[0]


def card_year(text: str) -> Optional[int]:
    found = _DATE.search(text)
    if not found or not (1 <= int(found.group(1)) <= 31 and 1 <= int(found.group(2)) <= 12):
        return None
    return 1900 + int(found.group(3))


@dataclasses.dataclass
class Stop:
    """One row: a place a record names, or a step of its chain that names none."""
    record: str
    step: int
    layer: str
    status: str
    written: Optional[str]
    words: Optional[str]
    field: str
    how: str
    place: Optional[str] = None
    reason: Optional[str] = None
    lang: Optional[str] = None
    y0: Optional[int] = None
    y1: Optional[int] = None
    date_words: Optional[str] = None
    date_how: Optional[str] = None
    stated_from: Optional[int] = None
    stated_to: Optional[int] = None
    country: Optional[str] = None
    #: Named at once with the row before it, for one holder: no line joins them.
    together: bool = False


class Reader:
    """Turns one record into its stops."""

    def __init__(self, gazetteer: Gazetteer):
        self.g = gazetteer
        self.tally: collections.Counter = collections.Counter()
        self.unresolved: collections.Counter = collections.Counter()

    def stop(self, record: str, step: int, layer: str, hit: Hit, written: str, words: Optional[str], field: str, how: str, together: bool = False, **dates: Any) -> Stop:
        words = " ".join(words.split())[:WORDS_LIMIT] if words else None
        made = Stop(record, step, layer, hit.status, written, words, field, how, place=hit.place.id if hit.place else None, reason=hit.reason, country=hit.country, together=together, **dates)
        self.tally[f"{layer}:{hit.status}"] += 1
        if hit.status != "placed":
            self.unresolved[(written, layer, hit.status, hit.reason or "")] += 1
        return made

    def card(self, r: dict[str, Any]) -> list[Stop]:
        fields = fields_of(r)
        rid, series = r["id"], r["source"].get("series")
        text = "\n".join(x["text"] for x in r.get("reading", []))
        out: list[Stop] = []
        block = _ARRIVAL_BLOCK.search(text)
        body = block.group(1) if block else ""
        exits = [(card_year(m.group(1)), m.group(1), m.group(2)) for m in _EXIT.finditer(body)]
        exits = [e for e in exits if e[0] and e[0] >= FIRST_EXIT]
        marked = {e[1] for e in exits}
        plain = [(y, m.group(0)) for m in _DATE.finditer(body) if m.group(0) not in marked and (y := card_year(m.group(0)))]
        plain = [p for p in plain if 1945 <= p[0] <= 1952]
        arrival = min(plain, key=lambda p: p[0]) if plain else None
        ends = [e[0] for e in exits] + [p[0] for p in plain]
        arrived = arrival[0] if arrival else None
        left = max(ends) if ends else None
        depot = (fields.get("Depot") or [None])[0]
        if depot is None and series == "Wiesbaden accession cards":
            found = _WIESBADEN_DEPOT.match((fields.get("Card number") or [""])[0].strip())
            depot = found.group(1).strip() if found else None
        step = 0
        if depot:
            hit = self.g.depot(depot)
            # The card gives a depot no date of its own. It can have held the work at any time up to the arrival date,
            # so the time control shows it from the depot's first year, or the start of the war, up to that date.
            opened = hit.place.span[0] if hit.place is not None and hit.place.span else WAR_START
            dates = {"y0": min(opened, arrived), "y1": arrived, "stated_to": arrived, "date_how": "by",
                     "date_words": f"By {arrival[1].strip()}, the arrival date in the machine reading"} if arrived else {}
            out.append(self.stop(rid, step, "depot", hit, depot, f"Depot: {depot}", "Depot", "field", **dates))
            step += 1
        point = SERIES_POINT.get(series)
        if point:
            place = self.g.places[point]
            span = place.span or (None, None)
            if arrival:
                dates = {"y0": arrived, "y1": left or arrived, "stated_from": arrived, "stated_to": left or arrived, "date_how": "machine",
                         "date_words": f"Arrival {arrival[1].strip()}" + (f", exit {left}" if left and left != arrived else "")}
            else:
                dates = {"y0": span[0], "y1": span[1], "date_how": "place", "date_words": f"No date on this card. The collecting point worked {span[0]} to {span[1]}"}
            out.append(self.stop(rid, step, "depot", Hit("placed", place), series, f"Series: {series}", "Series", "series", **dates))
            step += 1
        for year, date, where in sorted(exits, key=lambda e: e[0]):
            written, hit = self.destination(where)
            out.append(self.stop(rid, step, "exit", hit, written, f"Exit {' '.join(date.split())} to {where.strip()}", "Exit", "machine",
                                 y0=year, y1=year, stated_from=year, stated_to=year, date_how="machine", date_words=" ".join(date.split())))
            step += 1
        if series == "ERR card file":
            found = _ERR_PARIS.search(text)
            year = card_year(found.group(1)) if found else None
            if year:
                out.append(self.stop(rid, step, "depot", Hit("placed", self.g.places["paris"]), "Paris", f"In Paris: {found.group(1)}", "In Paris", "machine",
                                     y0=year, y1=year, stated_from=year, stated_to=year, date_how="machine", date_words=" ".join(found.group(1).split())))
        return out

    def destination(self, where: str) -> tuple[str, Hit]:
        """Where a card's exit line sends a work. Words after the name are the machine's or a note's."""
        words = where.strip().split(" ")
        for n in range(min(3, len(words)), 0, -1):
            attempt = " ".join(words[:n])
            key = fold(attempt)
            if key in self.g.aliases or key in self.g.regions:
                return attempt, self.g.town(attempt)
        return words[0].rstrip(".,"), self.g.town(words[0])

    def museum(self, r: dict[str, Any]) -> list[Stop]:
        rid = r["id"]
        out: list[Stop] = []
        step = 0
        chain = r.get("chain") or {}
        rests = None
        for entry in chain.get("entries", []):
            s = entry.get("step")
            if not s:
                continue
            rests = s.get("rests_on") or rests
            dates = step_dates(s)
            text = s.get("text") or ""
            if _RESTITUTION.search(text):
                self.tally["left_out:restitution"] += 1
                out.append(Stop(rid, step, "owner", "none", None, None, "Ownership step", "field", reason="left out", **dates))
                step += 1
                continue
            found: list[tuple[str, Hit, str, str, bool]] = []
            if s.get("place"):
                # Places in one field are held at once: "Paris and New York" says nothing of a move between them.
                for i, atom in enumerate(atoms(s["place"])):
                    found.append((atom, self.g.ownership(self.g.town(atom, text), text), "Ownership step: place", "field", i > 0))
            if not any(h.status == "placed" for _, h, _, _, _ in found):
                read = [(written, hit, "Ownership step: text", "text", with_last) for written, hit, with_last in self.g.read_together(_CITATION.sub(lambda m: " " * len(m.group(0)), text), "en")]
                found = read or found
            if not found:
                out.append(Stop(rid, step, "owner", "none", None, " ".join(text.split())[:WORDS_LIMIT], "Ownership step", "field", **dates))
                step += 1
                continue
            for written, hit, field, how, with_last in found:
                out.append(self.stop(rid, step, "owner", hit, written, text, field, how, together=with_last, **dates))
                step += 1
        institution = r["source"]["name"]
        acquired = year_of((fields_of(r).get("Acquired") or [None])[0])
        dates = {"y0": acquired or NOW, "y1": NOW, "date_how": "now", "date_words": f"Acquired {acquired}, held now" if acquired else "Held now", "stated_from": acquired, "stated_to": acquired}
        out.append(self.stop(rid, step, "museum", self.g.museum(institution), institution, f"Museum: {institution}", "Museum", "field", **dates))
        return out

    def notice(self, r: dict[str, Any]) -> list[Stop]:
        rid = r["id"]
        fields = {k: v for k, v in fields_of(r).items() if k in FIELDS_READ}
        out: list[Stop] = []
        step = 0
        history = "\n".join(fields.get("Historique", []))
        names_point = False
        for sentence in sentences(history):
            if _RESTITUTION.search(sentence):
                # The words stay out of this file. The row stands so that no line crosses the step.
                self.tally["left_out:restitution"] += 1
                out.append(Stop(rid, step, "owner", "none", None, None, "Historique", "field", lang="fr", reason="left out"))
                step += 1
                continue
            years = years_in(sentence)
            hits = sorted(self.g.read(sentence, "fr"), key=lambda h: h[0])
            with_last = {written_at[0]: flag for written_at, flag in zip(hits, (t for _, _, t in self.g.read_together(sentence, "fr")))}
            if not hits:
                y = [v for v, _ in years]
                dates = dict(y0=min(y), y1=max(y), date_words=str(min(y)) if min(y) == max(y) else f"{min(y)} to {max(y)}", date_how="stated", stated_from=min(y), stated_to=max(y)) if y else {}
                out.append(Stop(rid, step, "owner", "none", None, " ".join(sentence.split())[:WORDS_LIMIT], "Historique", "field", lang="fr", **dates))
                step += 1
                continue
            for at, written, hit in hits:
                year = nearest_year(years, at)
                names_point = names_point or (hit.place is not None and hit.place.id == "ccp-munich")
                dates = dated_hit(year, hit)
                out.append(self.stop(rid, step, layer_of(hit), hit, written, sentence, "Historique", "text", lang="fr", together=with_last[at], **dates))
                step += 1
        numbers = "\n".join(fields.get("Autres numéros", []))
        if not names_point and re.search(r"Collecting Point de Munich", numbers):
            place = self.g.places["ccp-munich"]
            line = next(line for line in numbers.split("\n") if "Collecting Point" in line)
            out.append(self.stop(rid, step, "depot", Hit("placed", place), place.name, line, "Autres numéros", "field", lang="fr", **dated_hit(None, Hit("placed", place))))
            step += 1
        where = next(iter(fields.get("Localisation", [])), None)
        kept = None
        if where and ";" in where:
            kept = (where.rsplit(";", 1)[1].strip(), where, "Localisation")
        elif fields.get("Établissement affectataire"):
            text = fields["Établissement affectataire"][0]
            if ";" in text:
                kept = (text.split(";", 1)[0].strip(), text, "Établissement affectataire")
        if kept:
            written, words, field = kept
            hit = self.g.museum(f"{words.split(';')[0].strip()}, {written}")
            out.append(self.stop(rid, step, "museum", hit, written, words, field, "field", lang="fr", y0=NOW, y1=NOW, date_how="now", date_words="Held now"))
        elif where:
            out.append(self.stop(rid, step, "museum", Hit("unresolved", reason="no place in this field"), where, where, "Localisation", "field", lang="fr"))
        return out


def sale_stop(reader: Reader, r: dict[str, Any]) -> list[Stop]:
    """One stop per auction sale, at the city its catalogue names. A lot has none."""
    fields = fields_of(r)
    city = (fields.get("City") or [None])[0]
    first = (fields.get("First day") or [None])[0]
    last = (fields.get("Last day") or [None])[0]
    years = [y for y in (year_of(first), year_of(last)) if y is not None]
    dates: dict[str, Any] = {"y0": min(years), "y1": max(years), "stated_from": min(years), "stated_to": max(years), "date_how": "stated",
                             "date_words": " to ".join(dict.fromkeys(d for d in (first, last) if d))} if years else {}
    hit = reader.g.town(city) if city else Hit("unresolved", reason="no place in this field")
    return [reader.stop(r["id"], 0, "sale", hit, city or "", city, "City", "field", **dates)]


def layer_of(hit: Hit) -> str:
    return "depot" if hit.place is not None and hit.place.kind in ("depot", "collecting") else "owner"


def dated_hit(year: Optional[int], hit: Hit) -> dict[str, Any]:
    if year is not None:
        return {"y0": year, "y1": year, "stated_from": year, "stated_to": year, "date_how": "stated", "date_words": str(year)}
    span = hit.place.span if hit.place is not None else None
    if span:
        return {"y0": span[0], "y1": span[1], "date_how": "place", "date_words": f"No date in this sentence. The place worked {span[0]} to {span[1]}"}
    return {}


def atoms(place_text: str) -> list[str]:
    """A step's place as single names: "Paris and New York", "Malibu, California; Sutton Place, Surrey, England"."""
    out = []
    for part in _ATOM_SPLIT.split(place_text):
        part = _TAIL.sub("", part.strip())
        part = re.split(r"\.\s", part)[0]
        if part:
            out.append(part)
    return out


def year_of(value: Any) -> Optional[int]:
    found = _YEAR.search(str(value)) if value is not None else None
    return int(found.group(1)) if found else None


def step_dates(s: dict[str, Any]) -> dict[str, Any]:
    """A chain step's years. "By 1973" says only that the step had begun by then."""
    words = s.get("date")
    years = [int(y) for y in _YEAR.findall(words or "")] or ([s["year"]] if s.get("year") is not None else [])
    if not years:
        return {}
    low = (words or "").strip().lower()
    by = low.startswith(("by ", "before ", "until ", "to "))
    return {"y0": min(years), "y1": max(years), "stated_from": None if by else min(years), "stated_to": max(years), "date_how": "stated", "date_words": words or str(years[0])}


def fields_of(r: dict[str, Any]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = collections.defaultdict(list)
    for f in r["fields"]:
        out[f["label"]].append(f["value"])
    return out


#: Words in an artist's field that name no family.
NOT_A_FAMILY = {"anonyme", "anonymous", "unknown", "inconnu", "maitre", "master", "ecole", "school", "atelier", "suiveur", "copie", "attribue", "attributed", "after", "dapres"}


def family(text: Optional[str]) -> Optional[str]:
    """The family name an artist's field writes: "Winterhalter, F X", "KRUGER Franz (dit Pferde)", "Franz Xaver Winterhalter"."""
    plain = _PARENS.sub(" ", text or "").strip()
    if not plain:
        return None
    if "," in plain:
        words = plain.split(",")[0].split()
    else:
        words = plain.split()
        caps = [w for w in words if len(w) > 1 and w.upper() == w]
        words = caps or words[-1:]
    name = fold(" ".join(words))
    return name if len(name) >= 4 and name not in NOT_A_FAMILY else None


def families(r: dict[str, Any]) -> set[str]:
    """The family names a record gives, its former attributions too: those are written family name first."""
    compare = r.get("compare") or {}
    names = {family(r.get("artist")), *(family(v) for v in compare.get("artist", []))}
    names |= {fold(v.split(",")[0].split()[0]) for v in compare.get("former", []) if v.split()}
    return {n for n in names if n and len(n) >= 4 and n not in NOT_A_FAMILY}


def near(a: list[float], b: list[float]) -> bool:
    return (abs(a[0] - b[0]) <= CLOSE_CM and abs(a[1] - b[1]) <= CLOSE_CM) or (abs(a[0] - b[1]) <= CLOSE_CM and abs(a[1] - b[0]) <= CLOSE_CM)


def agrees(one: dict[str, Any], other: dict[str, Any]) -> Optional[str]:
    """What two records agree on beyond a number: the size, or else an artist's family name. Sizes that differ refuse."""
    if one["size"] and other["size"]:
        if any(near(a, b) for a in one["size"] for b in other["size"]):
            return f"the size agrees within {CLOSE_CM:g} cm"
        return None
    if families(one) & families(other):
        return "the artist's family name agrees"
    return None


def card_number(verbatim: str) -> str:
    """The number a Munich card writes, with any sub-number: "769 Aussee 678" -> 769, "1758/2 Aussee" -> 1758/2."""
    found = re.match(r"\D*?(\d+(?:/\d+)?)", verbatim)
    return found.group(1).lstrip("0") if found else ""


def find_joins(db: sqlite3.Connection, bodies: Any) -> list[tuple[str, str, str, str]]:
    """Records whose stops may be read together: (a, b, kind, why). ``kind`` is ``link`` or ``twin``. The rule is
    stated in each row. Never a photo link. A card two notices both claim joins neither."""
    joins: dict[tuple[str, str], str] = {}
    cards: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
    for norm, verbatim, rid in db.execute("select norm, verbatim, record_id from numbers where kind='munich' and how='stated' and record_id like 'card:%'"):
        cards[norm].append((rid, verbatim))
    notices: dict[str, str] = {}
    for rid, norm in db.execute("select record_id, norm from numbers where kind='mnr' and record_id like 'notice:%'"):
        notices[norm] = rid
    for wid, norm, verbatim in db.execute("select record_id, norm, verbatim from numbers where kind='munich' and how='stated' and record_id like 'wikidata:%'").fetchall():
        for mnr, in db.execute("select norm from numbers where kind='mnr' and record_id=?", (wid,)).fetchall():
            notice = notices.get(mnr)
            if notice is None:
                continue
            item = bodies(wid)
            for rid, written in cards.get(norm, []):
                if card_number(written) != card_number(verbatim):
                    continue
                why = agrees(item, bodies(rid))
                if why:
                    label = wid.split(":", 1)[1]
                    joins[(notice, rid)] = f"Wikidata item {label} states MNR {mnr} and Munich number {verbatim}, and {why}."
    for notice, norm, verbatim in db.execute("select record_id, norm, verbatim from numbers where kind='munich' and how='extracted' and record_id like 'notice:%'").fetchall():
        item = bodies(notice)
        for rid, written in cards.get(norm, []):
            if (notice, rid) in joins or card_number(written) != card_number(verbatim):
                continue
            why = agrees(item, bodies(rid))
            if why:
                joins[(notice, rid)] = f"The notice and the card share Munich number {verbatim}, and {why}."
    claimed = collections.Counter(card for _, card in joins)
    rows = [(a, b, "link", why) for (a, b), why in sorted(joins.items()) if claimed[b] == 1]
    # Two cards that write one number and one depot number, with one subject, are one object's accession
    # and transfer cards. A number written on more cards than that is a range or a set, and joins nothing.
    titles = dict(db.execute("select id, title from records where kind='card'"))
    twins: dict[tuple[str, str], list[tuple[str, str]]] = collections.defaultdict(list)
    for found in cards.values():
        for rid, verbatim in found:
            if re.search(r"[A-Za-z]", verbatim):
                twins[(fold(verbatim), fold(titles.get(rid)))].append((rid, verbatim))
    for found in twins.values():
        if len(found) == 2:
            (one, written), (other, _) = sorted(found)
            rows.append((one, other, "twin", f"These two cards write the same number and subject: {written}."))
    return sorted(rows)


def write(path: Path, stops: list[Stop], gazetteer: Gazetteer, joins: list[tuple[str, str, str, str]], reader: Reader, *, generation: str) -> dict[str, Any]:
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    db.executescript("""
        pragma journal_mode=off; pragma synchronous=off;
        create table meta(key text primary key, value text not null);
        create table places(id text primary key, name text not null, lat real not null, lon real not null, country text not null, kind text not null, qid text, note text);
        create table stops(id integer primary key, record_id text not null, step integer not null, layer text not null, status text not null, place_id text references places(id),
            written text, words text, field text not null, how text not null, reason text, lang text, y0 integer, y1 integer, date_words text, date_how text, stated_from integer, stated_to integer, country text, together integer not null);
        create table joins(a text not null, b text not null, kind text not null, why text not null);
        create table unresolved(written text not null, layer text not null, status text not null, reason text not null, n integer not null);
    """)
    used = {s.place for s in stops if s.place}
    db.executemany("insert into places values(?,?,?,?,?,?,?,?)", [(p.id, p.name, p.lat, p.lon, p.country, p.kind, p.qid, p.note) for p in gazetteer.places.values() if p.id in used])
    db.executemany("insert into stops(record_id,step,layer,status,place_id,written,words,field,how,reason,lang,y0,y1,date_words,date_how,stated_from,stated_to,country,together) values(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   [(s.record, s.step, s.layer, s.status, s.place, s.written, s.words, s.field, s.how, s.reason, s.lang, s.y0, s.y1, s.date_words, s.date_how, s.stated_from, s.stated_to, s.country, int(s.together)) for s in stops])
    db.executemany("insert into joins values(?,?,?,?)", joins)
    db.executemany("insert into unresolved values(?,?,?,?,?)", [(*k, n) for k, n in reader.unresolved.items()])
    db.executescript("""
        create index stops_place on stops(place_id, layer, y0, y1);
        create index stops_record on stops(record_id, step);
        create index joins_a on joins(a);
        create index joins_b on joins(b);
    """)
    counts = {
        "places": len(used),
        "statements": {
            "placed": sum(1 for s in stops if s.status == "placed"),
            "broad": sum(1 for s in stops if s.status == "broad"),
            "unresolved": sum(1 for s in stops if s.status == "unresolved"),
        },
        "written_forms": {
            "placed": len({fold(s.written) for s in stops if s.status == "placed" and s.written}),
            "unresolved": len({fold(s.written) for s in stops if s.status == "unresolved" and s.written}),
        },
        "by_layer": {f"{k}": v for k, v in sorted(reader.tally.items())},
        "by_how": dict(collections.Counter(s.how for s in stops if s.status == "placed")),
        "joins": len(joins),
        "left_out": {k.split(":", 1)[1]: v for k, v in sorted(reader.tally.items()) if k.startswith("left_out:")},
    }
    for key, value in (("schema", SCHEMA), ("generation", generation), ("exported_at", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")), ("now", str(NOW)),
                       ("counts", json.dumps(counts, ensure_ascii=False)), ("layers", json.dumps(LAYERS, ensure_ascii=False)), ("how", json.dumps(HOW, ensure_ascii=False)),
                       ("measured", json.dumps(gazetteer.measured, ensure_ascii=False))):
        db.execute("insert into meta values(?,?)", (key, str(value)))
    db.commit()
    db.close()
    return counts


def build(records: Iterable[dict[str, Any]], gazetteer: Gazetteer) -> tuple[list[Stop], Reader]:
    reader = Reader(gazetteer)
    stops: list[Stop] = []
    for r in records:
        made = {"card": reader.card, "museum": reader.museum, "notice": reader.notice, "sale": lambda one: sale_stop(reader, one)}.get(r["kind"], lambda _r: [])(r)
        if any(s.status == "placed" for s in made):
            stops += made
        else:
            stops += [s for s in made if s.status != "none"]
    return stops, reader


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--folder", required=True, type=Path)
    parser.add_argument("--gazetteer", type=Path, default=GAZETTEER)
    args = parser.parse_args(argv)
    gazetteer = Gazetteer(yaml.safe_load(args.gazetteer.read_text(encoding="utf-8")))
    source = sqlite3.connect(f"file:{args.folder / 'records.sqlite'}?mode=ro&immutable=1", uri=True)
    generation = source.execute("select value from meta where key='generation'").fetchone()[0]
    stops, reader = build((json.loads(body) for body, in source.execute("select body from records where kind in ('card','museum','notice','sale') order by id")), gazetteer)

    @functools.lru_cache(maxsize=4096)
    def bodies(rid: str) -> dict[str, Any]:
        return json.loads(source.execute("select body from records where id=?", (rid,)).fetchone()[0])

    joins = find_joins(source, bodies)
    counts = write(args.folder / "places.sqlite", stops, gazetteer, joins, reader, generation=generation)
    print(json.dumps(counts, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
