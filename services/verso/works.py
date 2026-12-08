"""Works on the provenance map: the records read as one work, where the records put each work in a year,
and the picture that goes with it.

Everything here is computed from the findings folder as exported (``records.sqlite`` and ``places.sqlite``,
both opened read-only) and from the reviewed place list (``deployment/provenance/reference/places.yaml``)
for the year each museum opened or was founded, so a deploy needs no new export.

- A work is a group of records read together: the places file's joins, the records file's confirmed
  links, a shared MNR number, and two cards of different card series that write the same Munich number
  (every number on it, the sub-number included), each the only card of its series to write it, with
  subjects that agree and artists that agree or are blank. That is a reason to read them together, not
  proof that they are one object, and every page names the records a work holds and why.
- Where a work is in a year: the latest placed stop dated at or before that year. Each stop is one of
  three kinds, by how its date is known: ``dated`` (a record states the date, or the machine reading of
  a card gives it), ``museum`` (a museum that says it has held the work since it acquired it), and
  ``rule`` (a depot or collecting point with no date of its own, shown for the years the export gives it:
  from the depot's first year, or 1939, up to the card's arrival date).
- No work is placed at a museum before the year the museum opened or was founded. At the museum that holds a work now,
  a dated step never starts before that museum's own acquisition year: the export reads the first year of a sentence's
  span ("Oliver H. Payne; 1917 - 2014; sold ... for the J. Paul Getty Museum") as the museum's.
- One sentence that names several places with no order or transfer between them ("Knoedler, Paris and New York") is one stop naming
  them all, with no line among them. The work counts at the first place the sentence names, in the year map and on the map.
- A trail whose last stop is a collecting point is counted as "the records stop here" for every year
  after that stop's own last date, not as a location. Where the records go on after a collecting point, or
  after a stop with no date of its own, with a dated step that places the work nowhere ("rapatrié vers la
  France … 1946", or paperwork at a museum the work is not held at), the work is placed nowhere from then
  until its next placed stop.
- A place is where a record puts a sale, an owner, a depot or a title holder, not always where the
  work was. A notice's step that only attributes a work to a museum, or gives it into a museum's care,
  is paperwork, not a move: it places the work only when the work is held there now, and on a work's map
  it has no line in or out.
- A picture is the record's own held image. Otherwise it is a Wikidata item's image only when exactly
  one Wikidata item states the card's Munich number and that item's artist contains the card's family
  name. A number alone is never a link.
"""
from __future__ import annotations

import collections
import difflib
import json
import numpy as np
import math
import re
import sys
import threading
import unicodedata
from pathlib import Path
from typing import Any, Iterable, Optional

import yaml

from . import placemap as PM
from . import reader as RD
from . import workbench as W
from . import workfile as WF
from . import workfilter as FL

TIME_MIN = 1900
#: A year before this on a record is a misreading, not a date the index should run from.
EARLIEST_ALLOWED = 1000
KINDS = ("dated", "museum", "rule")
#: The kind of a stop, by how its date is known. Anything else ("by", "place") is placed by the depot rule.
DATED_HOW = ("stated", "machine")
#: At one year, a museum's holding outranks a stated date, which outranks the depot rule.
PRIORITY = {"museum": 2, "dated": 1, "rule": 0}
#: Places this close share one mark on a work's map, and a site counts with its town.
SAME_KM = 3.0
#: A museum whose name names a town counts with that town in a place's lists when within this distance.
TOWN_KM = 25.0
GAZETTEER = Path(__file__).resolve().parents[2] / "deployment" / "provenance" / "reference" / "places.yaml"
#: The records whose picture a work shows, in this order. A card's own image is the card, not the work.
PICTURE_ORDER = ("museum", "wikidata", "photo", "notice", "ledger")
MAIN_ORDER = ("notice", "museum", "wikidata", "ledger", "photo", "card")
#: Kinds of record that describe an object but place it nowhere. Such a record is part of a work only when it states an
#: identifier a work's record states too (the same Wikidata item, MNR number or Munich number); on its own it is listed
#: as a record of its kind. Their ids do not open with the kind, so the kind is read from the records file.
JOINING_KINDS = ("err_card", "wikidata_entry", "wikidata_registry", "museum_open")
#: The notice fields a work's page quotes as they are written.
NOTICE_FIELDS = ("Localisation", "Établissement affectataire", "Catégorie de MNR")
MATERIAL_FIELDS = ("Technique", "Matériaux et techniques")
SIZE_FIELDS = ("Dimensions", "Mesures")
PAGE = 24
MAX_PAGE = 96
#: A place's map draws a line to at most this many places on each side, each holding at least this share of that
#: side's works, and none farther than this: farther places are in the words only, so the map stays on its region.
FLOW_MOST, FLOW_SHARE, FLOW_KM = 6, 0.01, 2500
#: Line widths on a place's map, in pixels: the map's largest line, on either side, is drawn at FLOW_MAX_W, smaller ones by
#: the square root of their share of it.
FLOW_MIN_W, FLOW_MAX_W = 1.5, 7.0
#: Two cards' subjects agree when, folded, they are the same, or this alike: the machine reading drops and swaps letters.
SUBJECT_ALIKE = 0.85
SOURCE_WORDS = {"notice": "French notice", "card": "Munich card", "museum": "Museum", "wikidata": "Wikidata", "ledger": "Ledger", "photo": "Munich photo"}
#: The verbs before a place in a notice's sentence. Attribution to a museum, assignment to one, a museum given a work
#: to keep ("confié au musée", "remis au musée"), or custody given to one is paperwork; every other verb here moves
#: or holds the work.
_VERB = re.compile(r"\b(attribu|affect|confi|remi[s]|remise|d[ée]pos|transport|transf[ée]r|achet|vend|pr[ée]sent|expos|envoy|rapatri|acquis|achemin|entrepos|conserv"
                   r"|enregistr|adjug|[ée]chang|export|restitu|retrouv|l[ée]gu|donn|c[ée]d|saisi|confisqu|emport|r[ée]cup[ée]r|pass|achat|vente|acquisition|legs)\w*", re.I)
_PAPER = re.compile(r"^(attribu|affect)", re.I)
_CUSTODY = re.compile(r"^confi\w*\s+à\s+la\s+garde", re.I)
_TO_MUSEUM = re.compile(r"^(confi|remi)", re.I)
_COLLAPSE = re.compile(r"d[ée]b[âa]cle", re.I)
_ARRIVAL_WORDS = re.compile(r"^By (.+?), the arrival date", re.I)
_HELD_NOW = re.compile(r",?\s*held now\s*$", re.I)
_THEN = re.compile(r"\b(puis|ensuite|then)\b", re.I)
#: Words between two places of one sentence that state a transfer or a succession, so the places are not a list. Read from the
#: 3,212 gaps between places on the 11-08 export. "owned by" (a half-share) and a price after "for" or "pour" state neither;
#: "à" counts only with a name after it ("Hôtel Drouot à Paris" is where the sale room is). A semicolon, a new capitalised
#: sentence after a full word (not an initial, "P. & D. Colnaghi", or "Dec."), "#" (Joconde's numbered history) and " - 1947"
#: start another owner or stay. A bare "au" between two places is "d'Alt Aussee au Central Collecting Point".
_TRANSFER = re.compile(
    r"\b(?:to|from|sold|bought|purchased|acquired|sale|later|through|inherited|bequeathed|gift|given|exchanged|consigned)\b|(?<!owned )(?<!held )\bby\b|\bfor\s+(?![\d$£€]|ff\b|fl\b|francs\b)"
    r"|\bpar\b|\bpour\s+(?!\d)|\bchez\b|\bvers\b|\b(?:re)?vend|\bvente\b|\bacqui[st]|\bachet|\bc[ée]d[ée]|\bl[ée]gu|\bdonn[ée]|\bdon\b|\badjug|\btransf[ée]r|\btransport|\bd[ée]pos|\benvoy|\barriv|\bavant\b|\benregistr|\bconserv"
    r"|\bà\s+(?!l['’]|la\s|le\s)\S|;|#|\s-\s\d{4}"
    r"|^\s*(?:au|aux)\s*$"
    r"|(?:^\s*|\)|(?<!\bSept)(?<=(?-i:[a-zà-ÿ]{3})))\.\s+(?-i:[A-ZÀ-Ý][a-zà-ÿ])",
    re.I)
_NO_NAME = {"", "blank", "unknown", "unbekannt", "anonym", "anonymous", "anonyme", "inconnu", "none"}
_NO_SURNAME = _NO_NAME


#: The search table joins a record's names with spaces. A name written "Surname, Given" starts a new name, so it can be split there; a name with no comma cannot.
NAME_BREAK = re.compile(r"(?<=[\w\]\).])\s+(?=[^\s,()]+,)")


#: Only these kinds of record write a person's name as a field; a museum's ownership sentence leaves pieces of a sentence ("Chalon, 1911").
NAME_KINDS = ("card", "ledger")
NOT_A_PERSON = re.compile(r"\b(coll|collection|collections|galerie|gallery|galleries|mus[eé]e|museum|museums|museo|kloster|kirche|abbey|vente|sale|sales|soci[ée]t[ée]|staat|state|stadt|city|kunst|institute?|fondation|foundation|bank|church|[ée]glise|ch[aâ]teau|palace|schloss|library|biblioth[eè]que|university|h[oô]tel|depot|depository|art|arts|fine|ltd|inc|co|cie|fr[eè]res|brothers|heirs|estate|h[ée]ritiers|donation|legs|expert|dealer|marchand|antiquit[ée]s|chez|from|see|unknown|inconnu|anonym\w*)\b", re.I)
NOT_AN_ARTIST = re.compile(r"(^|\W)(anonym\w*|ubekendt|unidentified|unknown|unbekannt|inconnu|blank)(\W|$)|[\[]", re.I)


def clean_name(text: str) -> str:
    """One name from the joined list, or "" when it is not a person's name written "Surname, Given"."""
    name = re.sub(r"\s*\([^)]*\)", "", text).strip()
    if "," not in name or "[" in name or not name[:1].isupper() or len(name) > 40 or re.search(r"\d", name) or NOT_A_PERSON.search(name):
        return ""
    return name


class WorksError(RuntimeError):
    """The files are there and the works cannot be read from them."""


def fold_length(text: str) -> str:
    """Lower case, no accents, one character for one, so a position in the fold is a position in the text."""
    return "".join((unicodedata.normalize("NFKD", c)[:1] or c).lower()[:1] or c for c in text)


def fold_name(text: Any) -> str:
    """A name as the picture rule compares it: no case, no accents, ä as ae."""
    s = str(text or "").lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def fold_alnum(text: Any) -> str:
    """Letters and digits only, no case, no accents: how two cards' subjects are compared."""
    return re.sub(r"[^a-z0-9]", "", fold_name(text))


def surname(artist: Any) -> Optional[str]:
    """A card's family name: what it writes before the first comma, if it is a name."""
    head = fold_name(str(artist or "").split(",")[0]).strip(" []()")
    return head if len(head) >= 4 and head not in _NO_SURNAME else None


def family(artist: Any) -> str:
    """A card's family name as the two-cards rule compares it; empty when the card names no one."""
    head = fold_alnum(str(artist or "").split(",")[0])
    return "" if head in _NO_NAME else head


def number_parts(verbatim: Any) -> tuple[str, ...]:
    """Every number a card writes in its number field, in order: "17547 / Couburg 139/13" -> 17547, 139, 13. The depot's
    name may be misread ("Couburg"); the numbers, the sub-number included, are what must agree."""
    return tuple(x.lstrip("0") or "0" for x in re.findall(r"\d+", str(verbatim or "")))


def same_card_object(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Two cards of different series that are one object read twice: every number written agrees, the subjects agree
    after folding, and the artists agree or one is blank."""
    if a["series"] == b["series"] or not a["parts"] or a["parts"] != b["parts"]:
        return False
    sa, sb = fold_alnum(a["title"]), fold_alnum(b["title"])
    if not sa or not sb or (sa != sb and difflib.SequenceMatcher(None, sa, sb).ratio() < SUBJECT_ALIKE):
        return False
    fa, fb = family(a["artist"]), family(b["artist"])
    return not fa or not fb or fa == fb


def paperwork(written: Optional[str], words: Optional[str]) -> Optional[str]:
    """The verb that makes this step paperwork ("attribué", "confié à la garde", "remis … au musée"), or None. It reads
    the verb nearest before the place in the notice's own sentence."""
    if not written or not words:
        return None
    at = fold_length(words).find(fold_length(written))
    if at < 0:
        return None
    before = words[max(0, at - 90):at]
    verbs = list(_VERB.finditer(before))
    if not verbs:
        return None
    last = verbs[-1]
    rest = before[last.start():]
    if _PAPER.match(last.group(0)):
        return last.group(0)
    custody = _CUSTODY.match(rest)
    if custody:
        return custody.group(0)
    # "confié au musée du Louvre", "remise … au musée du Louvre": a museum given the work to keep. "confiées par un officier
    # allemand en poste à Paris" names no museum, and is no paperwork.
    if _TO_MUSEUM.match(last.group(0)) and "musee" in fold_name(written):
        return last.group(0)
    return None


def between(words: Optional[str], first: Optional[str], second: Optional[str]) -> str:
    """The words of a sentence between two of its place words, or "" where they are not found in that order."""
    if not words or not first or not second:
        return ""
    f = fold_length(words)
    a, b = f.find(fold_length(first)), f.find(fold_length(second))
    return words[a + len(first):b] if 0 <= a and a + len(first) <= b else ""


def km(a: dict[str, Any], b: dict[str, Any]) -> float:
    rad = math.pi / 180
    dlat, dlon = (b["lat"] - a["lat"]) * rad, (b["lon"] - a["lon"]) * rad
    h = math.sin(dlat / 2) ** 2 + math.cos(a["lat"] * rad) * math.cos(b["lat"] * rad) * math.sin(dlon / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def same_held_place(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Whether a stop is where the work is held now: the same place, or a town and a place a few kilometres from it. Two
    places of the list that are neither a town (the Louvre, Orsay and the Jeu de Paume, 0.7 km apart) are never one."""
    return a["id"] == b["id"] or ((a["kind"] == "town" or b["kind"] == "town") and km(a, b) < SAME_KM)


def early_year(row: dict[str, Any], opened: dict[str, int], held: Iterable[str] = ()) -> Optional[int]:
    """The year a row states at a museum before that museum opened or was founded, or None. The export read "INV 1593" as
    a year; a stated year before the museum existed cannot date a stop there. At the museum that holds the work now
    (``held``, the place ids of the work's held-now rows) the year is the museum's own, such as a bequest three years
    before it opened (the Walters, 1931 and 1934): the stop keeps it and is placed from the opening year."""
    if row.get("status") != "placed" or row.get("date_how") not in DATED_HOW or row.get("place_id") not in opened or row["place_id"] in held:
        return None
    year = row["stated_from"] if row.get("stated_from") is not None else row.get("y0")
    return year if year is not None and year < opened[row["place_id"]] else None


def opening_years(path: Path = GAZETTEER) -> dict[str, dict[str, Any]]:
    """Each museum's year from the reviewed list: when it opened, or was founded, with where it was read. A year that is
    only a building's (a palace, a house) is listed as such and places no limit."""
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise WorksError(f"the place list could not be read: {type(error).__name__}") from error
    return {p["id"]: {"year": int(p["opened"]), "how": p.get("opened_how", "founded"), "source": p.get("opened_source")}
            for p in data.get("places", []) if p.get("opened") is not None}


def kind_of(how: Optional[str]) -> str:
    return "museum" if how == "now" else "dated" if how in DATED_HOW else "rule"


def record_kind(rid: str) -> str:
    return rid.split(":", 1)[0]


def start_at_acquisition(records: list[tuple[str, list[dict[str, Any]]]], places: dict[str, dict[str, Any]]) -> None:
    """At the museum that holds the work now, a dated step never starts before that museum's own acquisition year (its
    "Acquired YYYY" row): it takes that year as its year and its start, and keeps what the record wrote for the page to say.
    Only a place of the list that is a museum: a held-now row placed at a town says nothing of a sale there years before
    ("vente, Paris, 1967" for a museum listed at Paris). A held-now row with no year changes nothing."""
    acquired: dict[str, int] = {}
    for _, rows in records:
        for r in rows:
            if r["status"] == "placed" and r["date_how"] == "now" and r["stated_from"] is not None and places[r["place_id"]]["kind"] == "museum":
                acquired[r["place_id"]] = min(acquired.get(r["place_id"], r["stated_from"]), r["stated_from"])
    if not acquired:
        return
    for _, rows in records:
        for r in rows:
            if r["status"] != "placed" or r["date_how"] not in DATED_HOW or r["place_id"] not in acquired:
                continue
            year, start = (r["stated_from"] if r["stated_from"] is not None else r["y0"]), acquired[r["place_id"]]
            if year is not None and year < start:
                r["before_acquired"] = {"written": r.get("date_words") or str(year), "year": start}
                r.update(y0=start, y1=start, stated_from=start, stated_to=start, date_words=f"Acquired {start}")


def bracket_depth(text: str, depth: int = 0) -> int:
    """How many round or square brackets are open at the end of the text."""
    for c in text:
        depth = depth + 1 if c in "([" else max(0, depth - 1) if c in ")]" else depth
    return depth


def states_order(gap: str, depth: int = 0) -> bool:
    """Whether the words between two places of a sentence put them in an order: "puis", "then", or a transfer. ``depth`` is
    how many brackets are open where the gap starts: a semicolon inside brackets separates one sale's joint dealers
    ("through (Matthiesen Gallery, Berlin; P. & D. Colnaghi & Co., London; ...)") and states no transfer."""
    kept = []
    for c in gap:
        depth = bracket_depth(c, depth)
        kept.append("," if c == ";" and depth > 0 else c)
    text = "".join(kept)
    return bool(_THEN.search(text) or _TRANSFER.search(text))


def order_between(words: Optional[str], first: Optional[str], second: Optional[str]) -> bool:
    """``states_order`` for the words between two place words of a sentence, in the order they are found."""
    gap = between(words, first, second)
    return bool(gap) and states_order(gap, bracket_depth(words[:fold_length(words).find(fold_length(first)) + len(first)]))


def mark_sentence_order(rows: list[dict[str, Any]]) -> None:
    """Whether each placed row of a sentence follows the row before it with words between them that state an order (``_after_then``)."""
    sentences: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for r in rows:
        if r["status"] == "placed" and r["words"] and r.get("written"):
            sentences[r["words"]].append(r)
    for words, group in sentences.items():
        fold = fold_length(words)
        at, last = 0, None
        for r in group:
            i = fold.find(fold_length(r["written"]), at)
            r["_after_then"] = i >= 0 and last is not None and states_order(words[last:i], bracket_depth(words[:last]))
            if i >= 0:
                at = last = i + len(r["written"])


def is_paperwork(row: dict[str, Any]) -> bool:
    return row.get("field") == "Historique" and paperwork(row.get("written"), row["words"]) is not None


def stated_year(row: dict[str, Any]) -> Optional[int]:
    """The year a dated row states, for telling whether two rows of a sentence have one date."""
    if row["date_how"] not in DATED_HOW:
        return None
    return row["stated_from"] if row["stated_from"] is not None else row["y0"]


def lists_with(group: list[dict[str, Any]], row: dict[str, Any]) -> bool:
    """Whether a placed row continues a sentence's list of places: the same record's same sentence, nothing in the sentence
    ordering it ("puis", "then", a transfer, or a date of its own), and neither of them paperwork."""
    if not group or not row["words"] or row.get("_after_then") or is_paperwork(row):
        return False
    if any(r["record_id"] != row["record_id"] or r["words"] != row["words"] or is_paperwork(r) for r in group):
        return False
    return len({y for y in (stated_year(r) for r in (*group, row)) if y is not None}) <= 1


def mark_lists(rows: list[dict[str, Any]]) -> None:
    """Over a work's rows in order, mark each that continues the list of places begun by the placed rows before it
    (``_listed``). Both the page and the year map read this, so they cannot disagree about what one stop is."""
    group: list[dict[str, Any]] = []
    for r in rows:
        if r["status"] != "placed":
            if r["stated_from"] is not None or r["y0"] is not None:
                group = []
            continue
        if r["date_how"] == "now":
            group = []
            continue
        r["_listed"] = lists_with(group, r)
        if r["_listed"]:
            group[0]["_head"] = True
        group = [*group, r] if r["_listed"] else [r]


def own_year(row: dict[str, Any], now: int) -> Optional[int]:
    """The year a row's own words or fields give it, for its place in date order. A row dated only by the years its place
    worked, and a row with no date, have none."""
    how = row["date_how"]
    if how == "now":
        return now
    if how == "by":
        return row["stated_to"]
    if how in DATED_HOW:
        return row["stated_from"] if row["stated_from"] is not None else row["y0"]
    return None


def order_work(records: list[tuple[str, list[dict[str, Any]]]], places: dict[str, dict[str, Any]], now: int) -> list[dict[str, Any]]:
    """A work's rows in date order, each with its ``_key``. A row with a date of its own sorts by it ("by 1945" first in
    1945, a held-now row last). A row with no date of its own (none, or only its place's working years):

    1. at a place another record of the work dates, it goes right after that record's row there: the notice's undated
       "transporté au Central Collecting Point" joins the card's dated arrival, not a trip of its own;
    2. one dated only by its place's working years sorts by their first year;
    3. otherwise it goes after the nearest year its own record gives before it, but never before the record's last
       placed and dated row ("lors de la débâcle … Berchtesgaden" after Berlin 1941, even where a sentence between looks
       back to 1940); within one sentence, "puis" keeps the sentence's order; first in its record, it goes just before
       its own record's next dated row: a card's undated depot comes just before the card's arrival, not before every
       other record's history.
    """
    start_at_acquisition(records, places)
    anchors: list[tuple[dict[str, Any], tuple, str]] = []
    keyed: list[dict[str, Any]] = []
    for rid, rows in records:
        mark_sentence_order(rows)
        rank = PM.record_rank(rid)[0]
        years = [own_year(r, now) for r in rows]
        for i, (r, y) in enumerate(zip(rows, years)):
            if y is None:
                continue
            key = (1 if r["date_how"] == "now" else 0, y, 0 if r["date_how"] == "by" else 1, rank, r["step"])
            r["_key"] = key
            if r["status"] == "placed" and r["date_how"] != "now" and r["place_id"] in places:
                anchors.append((places[r["place_id"]], key, rid))
        for i, (r, y) in enumerate(zip(rows, years)):
            if y is not None:
                continue
            r["_key"] = None
            r["_local"] = (rank, i, rows, years)
        keyed.extend(rows)
    anchors.sort(key=lambda a: a[1])
    for r in keyed:
        if r.get("_key") is not None:
            continue
        rank, i, rows, years = r.pop("_local")
        after = next((years[j] for j in range(i + 1, len(rows)) if years[j] is not None and rows[j]["date_how"] != "now"), None)
        # Where its own record has got to before it: the nearest year an earlier sentence gives (its own date, or the place
        # years of a row kept where its record puts it, not one moved to join a later stay as "selon la fiche du Central
        # Collecting Point" is), and never before the record's last placed and dated row. So a sentence that looks back
        # ("inscrit dès le 22 décembre 1940") between Berlin 1941 and "lors de la débâcle … Berchtesgaden" does not send the
        # work back in time. Rows of the same sentence say nothing about order ("la fiche de Marbourg … Düsseldorf").
        def own(j: int) -> Optional[int]:
            if rows[j]["words"] == r["words"] or rows[j]["date_how"] == "now":
                return None
            if years[j] is not None:
                return years[j]
            key = rows[j].get("_key")
            return key[1] if rows[j]["date_how"] == "place" and key is not None and key[4] == rows[j]["step"] else None
        nearest = next((y for j in range(i - 1, -1, -1) if (y := own(j)) is not None), None)
        last_placed = next((years[j] for j in range(i - 1, -1, -1) if years[j] is not None and rows[j]["status"] == "placed" and own(j) is not None), None)
        reached = max((y for y in (nearest, last_placed) if y is not None), default=None)
        p = places.get(r["place_id"]) if r["status"] == "placed" else None
        if p is not None and p["kind"] in ("depot", "collecting"):
            # Only a depot or a collecting point, which a work passes through once: a town named twice may be two visits.
            # And only where the other record's date falls between this record's own dates around the row.
            # The same place, or one of its kind a few kilometres off: the town of Munich is not its collecting point.
            other = next((key for q, key, rid in anchors if rid != r["record_id"] and (q["id"] == p["id"] or (q["kind"] == p["kind"] and km(p, q) < SAME_KM))
                          and (reached is None or key[1] >= reached) and (after is None or key[1] <= after)), None)
            if other is None:
                # Or its own record's later dated row at that place ("selon la fiche du Central Collecting Point" first,
                # "transporté au Central Collecting Point le 7 juin 1946" later): one stay, not two.
                later = next((rows[j] for j in range(i + 1, len(rows)) if years[j] is not None and rows[j]["status"] == "placed" and rows[j]["date_how"] != "now"
                              and rows[j]["place_id"] in places and (rows[j]["place_id"] == p["id"] or (places[rows[j]["place_id"]]["kind"] == p["kind"] and km(p, places[rows[j]["place_id"]]) < SAME_KM))), None)
                other = later["_key"] if later is not None else None
            if other is not None:
                r["_key"] = (*other[:4], other[4] + 0.5)
                continue
        # Within one sentence "puis" (then) keeps the order the sentence gives: "enregistré au Central Collecting Point de
        # Munich …, puis transféré à Wiesbaden".
        then = next((rows[j] for j in range(i - 1, -1, -1) if rows[j]["words"] == r["words"] and rows[j].get("_key") is not None and rows[j]["status"] == "placed"
                     and _THEN.search(between(r["words"], rows[j]["written"], r["written"]))), None)
        if then is not None:
            r["_key"] = (*then["_key"][:4], then["_key"][4] + 0.5)
            continue
        # A row with no date in a sentence's list of places stays beside the row of that sentence that has one.
        if r["status"] == "placed" and not r.get("_after_then") and not is_paperwork(r):
            mates = [(j, rows[j]) for j in range(len(rows)) if j != i and rows[j]["words"] == r["words"] and rows[j]["status"] == "placed" and rows[j]["date_how"] != "now"
                     and rows[j].get("_key") is not None and not is_paperwork(rows[j])]
            if mates and r["words"]:
                j, mate = min(mates, key=lambda m: abs(m[0] - i))
                r["_key"] = (*mate["_key"][:4], mate["_key"][4] + (i - j) / 1000)
                continue
        if r["date_how"] == "place" and r["y0"] is not None:
            r["_key"] = (0, max(r["y0"], reached if reached is not None else r["y0"]), 2, rank, r["step"])
            continue
        if reached is not None:
            r["_key"] = (0, reached, 2, rank, r["step"])
            continue
        ahead = next((years[j] if years[j] is not None else rows[j]["y0"] for j in range(i + 1, len(rows))
                      if (years[j] is not None or rows[j]["date_how"] == "place") and rows[j]["date_how"] != "now"), None)
        r["_key"] = (0, ahead if ahead is not None else 9999, 0 if ahead is not None else 2, rank, r["step"])
    keyed.sort(key=lambda r: (r["_key"], r["record_id"]))
    for r in keyed:
        r.pop("_local", None)
    mark_lists(keyed)
    return keyed


class Stop:
    """A placed stop on a work's trail."""
    __slots__ = ("rid", "step", "layer", "place", "y0", "y1", "how", "stated_to", "field", "paper", "kind", "holds", "ends", "listed", "group")

    def __init__(self, rid: str, step: int, layer: str, place: str, y0: Optional[int], y1: Optional[int], how: Optional[str], stated_to: Optional[int], field: str, paper: Optional[str]):
        self.rid, self.step, self.layer, self.place, self.y0, self.y1, self.how, self.stated_to, self.field, self.paper = rid, step, layer, place, y0, y1, how, stated_to, field, paper
        self.kind = kind_of(how)
        #: False for paperwork at a place the work is not held at now: it places the work in no year.
        self.holds = True
        #: For a collecting point the records go on from with a dated step that names no place: that step's year.
        self.ends: Optional[int] = None
        #: True for a later place of a sentence's list ("Knoedler, Paris and New York"): the work counts at the first.
        self.listed = False
        #: Stops of one list share a number; every other stop has its own.
        self.group = 0


class Work:
    __slots__ = ("records", "trail", "main", "picture")

    def __init__(self, records: tuple[str, ...], trail: list[Stop], main: str, held: Optional[dict[str, Any]] = None):
        self.records, self.trail, self.main = records, trail, main
        self.picture: Optional[dict[str, Any]] = {"record": records[0], **held, "via": None} if held else None


class _Union:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        parent = self.parent
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def join(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def position(trail: list[Stop], year: int, opened: dict[str, int], end: Optional[tuple[int, int]]) -> Optional[tuple[Stop, str]]:
    """Where the records put a work in a year: its latest placed stop dated at or before it, and its kind.
    ``end`` is (first index of the trail's closing run at a collecting point, that run's last year)."""
    best, best_key, at = None, None, -1
    for i, stop in enumerate(trail):
        if not stop.holds or stop.listed or stop.y0 is None or stop.y0 > year:
            continue
        if year < opened.get(stop.place, -10 ** 6):
            continue
        # At one start year, a stop whose own years still reach this year comes first: a sale dated 1943 does not
        # hold the work in 1944 against a depot the rule places it in from 1943 to 1945.
        key = (stop.y0, stop.y1 is not None and stop.y1 >= year, PRIORITY[stop.kind], i)
        if best_key is None or key > best_key:
            best, best_key, at = stop, key, i
    if best is None:
        return None
    if end is not None and at >= end[0] and year > end[1]:
        return best, "stopped"
    if best.ends is not None and year > best.ends:
        return None
    return best, best.kind


def placing(trail: list[Stop]) -> list[Stop]:
    """The steps that place the work somewhere, in order, with or without a year: not paperwork at a place the work is
    not held at, and not a later place of one sentence's list. This is the one base a place's counts stand on."""
    return [s for s in trail if s.holds and not s.listed]


def moves(trail: list[Stop]) -> list[tuple[Stop, Stop]]:
    """A work's moves: each pair of different places that two placing steps in a row name, once per work. A place's
    "went to" and another place's "came from" both read this list, so the two counts for one pair are the same number."""
    steps = placing(trail)
    seen: set[tuple[str, str]] = set()
    out = []
    for a, b in zip(steps, steps[1:]):
        if a.place != b.place and (a.place, b.place) not in seen:
            seen.add((a.place, b.place))
            out.append((a, b))
    return out


def closing_run(trail: list[Stop], collecting: set[str]) -> Optional[tuple[int, int]]:
    """If the trail ends at a collecting point: where that closing run starts, and the last year its own dates give."""
    last = next((i for i in range(len(trail) - 1, -1, -1) if not trail[i].listed), None)
    if last is None or trail[last].place not in collecting:
        return None
    start = last
    while start > 0 and trail[start - 1].place == trail[last].place:
        start -= 1
    years = [s.stated_to if s.stated_to is not None else s.y0 for s in trail[start:] if s.y0 is not None]
    return (start, max(years)) if years else None


ROW_COLUMNS = ("record_id", "step", "layer", "status", "place_id", "y0", "y1", "date_how", "stated_from", "stated_to", "field", "written", "words")


class WorkIndex:
    """The works, their trails and where each is in every year from 1900 to now. Built once, on first use; a build that
    fails is remembered, so a request does not read the files again only to fail again."""

    def __init__(self, places: PM.PlaceStore, records: W.RecordStore, opened: Optional[dict[str, dict[str, Any]]] = None, reader: Optional[RD.Reader] = None):
        self.places = places
        self.records = records
        self.reader = reader or RD.Reader(Path(records.path).parent)
        self._listing: Optional[list[dict[str, Any]]] = None
        self._listing_lock = threading.Lock()
        self._catalog: Optional[dict[str, Any]] = None
        self._catalog_lock = threading.Lock()
        self._opened = opened
        self._lock = threading.Lock()
        self._data: Optional[dict[str, Any]] = None
        self._failed: Optional[BaseException] = None
        self._findings_lock = threading.Lock()
        self._findings: Optional[dict[str, Any]] = None
        self._file_english: Optional[WF.English] = None

    def available(self) -> bool:
        return self.places.available() and self.records.available()

    def built(self) -> bool:
        return self._data is not None

    def data(self) -> dict[str, Any]:
        with self._lock:
            if self._failed is not None:
                raise WorksError(f"the works could not be read when this service started: {self._failed}") from self._failed
            if self._data is None:
                try:
                    self._data = self._build()
                except Exception as error:
                    self._failed = error
                    raise
            return self._data

    # ---------- building ----------

    def _build(self) -> dict[str, Any]:
        self.reader.english  # a missing translations file is the service's error, before any page is served
        pdb, rdb = self.places.db(), self.records.db()
        now = self.places.meta()["now"]
        opened_info = self._opened if self._opened is not None else opening_years()
        places = {r["id"]: {"id": r["id"], "name": r["name"], "lat": r["lat"], "lon": r["lon"], "kind": r["kind"], "country": r["country"]} for r in pdb.execute("select id, name, lat, lon, kind, country from places")}
        opened = {pid: v["year"] for pid, v in opened_info.items() if pid in places and places[pid]["kind"] == "museum" and v.get("how") != "building"}
        collecting = {pid for pid, p in places.items() if p["kind"] == "collecting"}
        union = _Union()
        twins: list[tuple[str, str]] = []
        for a, b, kind in pdb.execute("select a, b, kind from joins"):
            union.join(a, b)
            if kind == "twin":
                twins.append((a, b))
        for a, b in rdb.execute("select a, b from confirmed"):
            union.join(a, b)
        by_mnr: dict[str, list[str]] = collections.defaultdict(list)
        for rid, norm in rdb.execute("select record_id, norm from numbers where kind = 'mnr' and how != 'link'"):
            by_mnr[norm].append(rid)
        for rids in by_mnr.values():
            for other in rids[1:]:
                union.join(rids[0], other)
        joiners: dict[str, str] = {sys.intern(rid): kind for rid, kind in rdb.execute(f"select id, kind from records where kind in ({','.join('?' * len(JOINING_KINDS))})", JOINING_KINDS)}
        cur = pdb.cursor()
        cur.row_factory = None
        by_record: dict[str, list[tuple]] = collections.defaultdict(list)
        # The words are kept only where a row needs them: a notice's paperwork, and a sentence that names several places.
        lists = {(r[0], r[1]) for r in pdb.execute("select record_id, words from stops where status = 'placed' and words is not null group by 1, 2 having count(distinct place_id) > 1")}
        for row in cur.execute("""select record_id, step, layer, status, place_id, y0, y1, date_how, stated_from, stated_to, field, written, words
                                  from stops order by record_id, step"""):
            if row[3] == "placed" and row[4] not in places:
                raise WorksError(f"a stop names a place the places file does not hold: {row[4]}")
            if row[10] != "Historique" and (row[0], row[12]) not in lists:
                row = (*row[:11], None, None)
            by_record[sys.intern(row[0])].append(row)
        series_joins = self._series_joins(rdb, union, set(by_record))
        for rid in by_record:
            union.find(rid)
        # After every join between the records that place a work: a record of a joining kind is added to the work whose
        # records state its identifier. It never joins two works to each other.
        identifier_joins, added = self._identifier_joins(rdb, union, joiners, set(by_record))
        series_joins.update(identifier_joins)
        #: ``added``: the records a stated identifier added to a work. The picture rule below is older and has its own
        #: test, so a record added here never lends the work its picture (a Munich photograph apart) and is never its main record.
        members: dict[str, list[str]] = collections.defaultdict(list)
        for rid in union.parent:
            members[union.find(rid)].append(rid)
        placed_n = collections.Counter(r[0] for rows in by_record.values() for r in rows if r[3] == "placed")
        # Of two cards with one number, a work's page draws one, as a record's route does (placemap._repeats): their dates can
        # disagree. Where the work is in a year still reads both, because each is a record that places it.
        repeats = {max((a, b), key=lambda r: (-placed_n[r], r)) for a, b in twins if union.find(a) == union.find(b)}
        works: list[Work] = []
        of_record: dict[str, int] = {}
        for root, rids_all in members.items():
            # Only a record that describes an object is part of a work; a sale or a lot is listed as a record of its kind.
            rids = tuple(sorted((r for r in rids_all if r not in joiners and record_kind(r) in FL.WORK_KINDS), key=PM.record_rank))
            if not rids:
                continue
            joined = tuple(sorted(r for r in rids_all if r in joiners))
            records = [(rid, [dict(zip(ROW_COLUMNS, row)) for row in by_record[rid]]) for rid in rids if rid in by_record]
            if not any(r["status"] == "placed" for _, rows in records for r in rows):
                continue
            trail = self._trail(records, places, collecting, now, opened)
            # A record a stated identifier added never becomes the work's main record: the work keeps its name and its address.
            main = min((r for r in rids if r not in added), key=lambda r: (MAIN_ORDER.index(record_kind(r)) if record_kind(r) in MAIN_ORDER else 9, r))
            for r in (*rids, *joined):
                of_record[r] = len(works)
            works.append(Work((*rids, *joined), trail, main))
        del by_record
        # A Munich photograph is a picture of the object by the archive's own filing, so it does lend the work its picture.
        held = self._pictures(works, rdb, {r for r in added if not r.startswith("photo:")})
        span = now - TIME_MIN + 1
        diff: dict[tuple[str, int], list[int]] = collections.defaultdict(lambda: [0] * (span + 1))
        named: dict[str, list[int]] = collections.defaultdict(list)
        placed: dict[str, list[int]] = collections.defaultdict(list)
        spans = FL.Spans()
        # The filter runs from the earliest year a work is placed; the year-by-year table (and every year answer) stays from TIME_MIN.
        earliest = min((s.y0 for work in works for s in work.trail if s.y0 is not None and EARLIEST_ALLOWED <= s.y0 < TIME_MIN), default=TIME_MIN)
        for w, work in enumerate(works):
            for place in dict.fromkeys(s.place for s in work.trail):
                named[place].append(w)
            for place in dict.fromkeys(s.place for s in placing(work.trail)):
                placed[place].append(w)
            end = closing_run(work.trail, collecting)
            marks = {earliest, TIME_MIN}
            for s in work.trail:
                for y in (s.y0, None if s.y1 is None else s.y1 + 1, opened.get(s.place), None if s.ends is None else s.ends + 1):
                    if y is not None and earliest < y <= now:
                        marks.add(y)
            if end is not None and earliest < end[1] + 1 <= now:
                marks.add(end[1] + 1)
            points = sorted(marks)
            in_a_year: set[str] = set()
            for i, start in enumerate(points):
                found = position(work.trail, start, opened, end)
                if found is None:
                    continue
                stop, kind = found
                if kind != "stopped":
                    in_a_year.add(stop.place)
                stop_at = points[i + 1] if i + 1 < len(points) else now + 1
                spans.add(w, stop.place, start, stop_at, (*KINDS, "stopped").index(kind), kind == "rule" and stop.how == "by")
                for k in ((*KINDS, "stopped").index(kind), *((4,) if kind == "rule" and stop.how == "by" else ())):
                    if stop_at <= TIME_MIN:
                        continue
                    cell = diff[(stop.place, k)]
                    cell[max(start, TIME_MIN) - TIME_MIN] += 1
                    cell[stop_at - TIME_MIN] -= 1
            # A step that places the work where the year rule never does still counts at that place: once, in no year.
            # Either no step there has a year (a depot on a card with no arrival date), or one has and the year rule
            # counts those years at another place of the work, or at none; the tool does not say why.
            steps = placing(work.trail)
            for place in dict.fromkeys(s.place for s in steps):
                if place not in in_a_year:
                    spans.add(w, place, 0, 0, FL.NO_YEAR if all(s.y0 is None for s in steps if s.place == place) else FL.OVERTAKEN, False)
        years: list[dict[str, list[int]]] = [dict() for _ in range(span)]
        for (place, k), cell in diff.items():
            running = 0
            for i in range(span):
                running += cell[i]
                if running:
                    years[i].setdefault(place, [0, 0, 0, 0, 0])[k] = running
        dated = {y: n for y, n in pdb.execute("""select stated_from, count(distinct record_id) from stops where status = 'placed' and date_how in ('stated', 'machine')
                                                  and stated_from between ? and ? group by 1""", (TIME_MIN, now))}
        # A depot's first year, as the export applied it to the cards that name it with no date: the depot rule's start.
        first_years = [{"id": pid, "name": places[pid]["name"], "year": y} for pid, y in pdb.execute(
            "select place_id, min(y0) from stops where date_how = 'by' and status = 'placed' group by 1 having min(y0) > 1939 order by 2, 1") if pid in places]
        towns = {pid: self._town(pid, places) for pid in places}
        place_words = frozenset(w.lower() for p in places.values() for w in re.findall(r"\w+", p["name"].split(",")[0]) if len(w) > 2 and w[0].isupper() and p["kind"] == "town")
        finder = self._finder(spans, works, of_record, places, now, held, earliest)
        return {"now": now, "places": places, "opened": opened, "opened_info": opened_info, "collecting": collecting, "works": works, "of_record": of_record,
                "years": years, "named": named, "placed": placed, "dated": dated, "towns": towns, "repeats": repeats, "held": held, "series_joins": series_joins, "joiners": joiners,
                "first_years": first_years, "place_words": place_words, "finder": finder}

    def _finder(self, spans: FL.Spans, works: list[Work], of_record: dict[str, int], places: dict[str, dict[str, Any]], now: int, held: dict[str, dict[str, Any]], first_year: int = TIME_MIN) -> FL.FilterIndex:
        """The filter over every work, and one row for each record that is on no work: it names no place."""
        words: dict[str, tuple[str, Optional[str]]] = {}
        extras: list[tuple[str, str]] = []
        mains = {w.main for w in works}
        present: set[str] = set()
        kinds: dict[str, str] = {}
        for rid, kind, title, artist in self.records.db().execute("select id, kind, title, artist from records"):
            present.add(kind)
            if kind in JOINING_KINDS and rid in of_record:
                kinds[rid] = kind
            if rid in mains:
                words[rid] = (title, artist)
            elif rid not in of_record:
                words[rid] = (title, artist)
                extras.append((rid, kind))
        finder = FL.FilterIndex(spans, works, extras, places, now, first_year, self.records, held, words, fold_name, RD.display_artist,
                                sources=FL.source_list(present, self._kind_labels(present - set(FL.SOURCES))), kinds=kinds)
        finder.of_record = of_record
        finder.step_words = self.places.step_words
        return finder

    def _kind_labels(self, kinds: set[str]) -> dict[str, str]:
        """The export's own words for kinds of record the site was not written for: the records file's count of kinds,
        else the label one record of the kind carries ("Auction lot, 1930 to 1945")."""
        labels = {k["kind"]: k["label"] for k in self.records.meta()["kinds"] if isinstance(k, dict) and k.get("kind") in kinds and k.get("label")}
        for kind in sorted(kinds - set(labels)):
            row = self.records.db().execute("select json_extract(body, '$.kind_label') from records where kind = ? limit 1", (kind,)).fetchone()
            if row and row[0]:
                labels[kind] = row[0]
        return labels

    def finder(self) -> FL.FilterIndex:
        return self.data()["finder"]

    @staticmethod
    def _trail(records: list[tuple[str, list[dict[str, Any]]]], places: dict[str, dict[str, Any]], collecting: set[str], now: int,
               opened: Optional[dict[str, int]] = None) -> list[Stop]:
        """A work's placed stops in date order, with which of them place the work in a year and until when."""
        rows = order_work(records, places, now)
        held = {r["place_id"] for r in rows if r["status"] == "placed" and r["date_how"] == "now"}
        trail: list[Stop] = []
        by_step: dict[tuple[str, int], Stop] = {}
        for r in rows:
            if r["status"] != "placed":
                continue
            paper = paperwork(r["written"], r["words"]) if r["field"] == "Historique" else None
            y0 = r["y0"]
            if r["date_how"] == "place" and r["y1"] is not None and _COLLAPSE.search(r["words"] or ""):
                # "mis à l'abri à Alt Aussee lors de la débâcle allemande": the notice's own words put the step at the collapse,
                # so it starts at the last of the years the depot worked, not the first.
                y0 = r["y1"]
            if early_year(r, opened or {}, held) is not None:
                # A stated year before the museum opened ("Musée du Louvre … INV 1593", the work held now at Nîmes) is not a
                # dated stop there: it places the work in no year.
                y0 = None
            stop = Stop(r["record_id"], r["step"], sys.intern(r["layer"]), sys.intern(r["place_id"]), y0, r["y1"], r["date_how"] and sys.intern(r["date_how"]),
                        r["stated_to"], sys.intern(r["field"]), paper)
            head = next((s for s in reversed(trail) if not s.listed), None) if r.get("_listed") else None
            # A first place whose date the opening-year guard took places the work in no year: the next place counts instead.
            if head is not None and not (head.y0 is None and head.how in DATED_HOW):
                stop.listed, stop.group = True, head.group
                if head.y0 is None and head.how not in DATED_HOW and stop.y0 is not None:
                    # The first place of the list has no date of its own: the sentence's date is its date.
                    head.y0, head.y1, head.how, head.stated_to, head.kind = stop.y0, stop.y1, stop.how, stop.stated_to, stop.kind
            else:
                stop.group = len(trail)
            trail.append(stop)
            by_step[(r["record_id"], r["step"])] = stop
        now_places = [places[s.place] for s in trail if s.how == "now"]
        for s in trail:
            if s.paper and not any(same_held_place(places[s.place], q) for q in now_places):
                s.holds = False
        # A stop at a collecting point, and a stop with no date of its own, end where its record goes on with a dated step
        # that places the work nowhere: a step that names no place ("rapatrié vers la France … 1946"), or paperwork at a
        # place the work is not held at. From then until its next placed stop the work is placed nowhere.
        ending = lambda s: s.place in collecting or s.kind == "rule"
        for rid, rs in records:
            nxt: Optional[int] = None
            for r in reversed(rs):
                s = by_step.get((rid, r["step"]))
                if s is not None and ending(s) and nxt is not None and (s.y0 is None or nxt >= s.y0):
                    s.ends = nxt
                y = own_year(r, now)
                if y is not None and r["date_how"] != "now" and (r["status"] in ("none", "broad") or (s is not None and not s.holds)):
                    nxt = y
        # One place, one end: any record that names the place and goes on ends the work's stay there.
        ends: dict[str, int] = {}
        for s in trail:
            if s.ends is not None:
                ends[s.place] = min(ends.get(s.place, s.ends), s.ends)
        for s in trail:
            if s.place in ends and ending(s) and (s.y0 is None or ends[s.place] >= s.y0):
                s.ends = ends[s.place]
        return trail

    @staticmethod
    def _identifier_joins(rdb: Any, union: _Union, joiners: dict[str, str], with_stops: set[str]) -> tuple[dict[frozenset, str], set[str]]:
        """Add each record that places nothing to the one work whose records state its identifier. Returns why each
        pair is read together, and the records that were added.

        The identifier is the record's own statement: the Munich number an ERR card, a Wikidata item or a Munich
        photograph gives, or a Wikidata item. (A shared MNR number already joins any two records.) A join is made only
        where it is not a guess:

        - the number is written as a number ("5795", "1616/1"), not a range or a note, and the property cards that
          open with it are all one work already; for an item, the records that state it are one work already;
        - of the Wikidata items (wherever they are), of the ERR cards, or of the open museum records, only one states
          it: a number or an item that several state is a set or an edition, and joins nothing. Photographs are
          pictures of the object, so any number of them filed under its number belong to it;
        - a Wikidata item joins a card by number unless a check has found that the two differ (the item is then a
          finding to read in Review, not a record of the work): a number mistyped in Wikidata must not put an item on
          another work. A card often names the presumed owner and not the artist, so agreement of the names cannot be
          asked of every card; where the card does name the item's artist, the join stands whatever a check found;
        - the record is on no work yet: a join adds a record to a work and never reads two works as one."""
        why: dict[frozenset, str] = {}
        added: set[str] = set()
        placed: dict[str, bool] = collections.defaultdict(bool)
        for rid in with_stops:
            placed[union.find(rid)] = True

        def add(record: str, anchors: list[str], sentence: str) -> None:
            if not anchors or len({union.find(a) for a in anchors}) != 1:
                return
            ours, theirs = union.find(record), union.find(anchors[0])
            if ours == theirs or (placed[ours] and placed[theirs]):
                return
            union.join(anchors[0], record)
            placed[union.find(record)] = placed[ours] or placed[theirs]
            why[frozenset((anchors[0], record))] = sentence
            added.add(record)

        # A card's key is the number its field opens with ("5795/Berchtesgaden 747" -> 5795, "1758/2" -> 1758/2). A record
        # that states a Munich number must state just that: digits, and a sub-number at most.
        cards: dict[str, list[str]] = collections.defaultdict(list)
        stating: dict[str, dict[str, list[tuple[str, str]]]] = collections.defaultdict(lambda: collections.defaultdict(list))
        items_stating: collections.Counter = collections.Counter()
        photographs: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
        for rid, verbatim in rdb.execute("select record_id, verbatim from numbers where kind = 'munich' and how = 'stated'"):
            text = str(verbatim or "").strip()
            if rid.startswith("card:"):
                if rid in with_stops and re.match(r"\d", text):
                    cards[W.leading_number(text)].append(rid)
                continue
            if not re.fullmatch(r"\d+(?:/\d+)?", text):
                continue
            key = W.leading_number(text)
            if rid.startswith("wikidata:"):
                items_stating[key] += 1
                if rid not in with_stops:
                    stating[key]["Wikidata item"].append((rid, text))
            elif joiners.get(rid) == "err_card":
                stating[key]["ERR card"].append((rid, text))
            elif rid.startswith("photo:") and rid not in with_stops:
                photographs[key].append((rid, text))
        wanted = {r for key, by_source in stating.items() if key in cards and "Wikidata item" in by_source for r in (*cards[key], *(x[0] for x in by_source["Wikidata item"]))}
        artists = {rid: artist for rid, artist in rdb.execute("select id, artist from records where kind in ('card', 'wikidata')") if rid in wanted}

        #: Every record a check's finding is about: two records that a check found to differ.
        in_finding = {rid for (rid,) in rdb.execute("select distinct record_id from finding_records")}

        def same_artist(item: str, those: list[str]) -> bool:
            names = {name for name in (surname(artists.get(card)) for card in those) if name}
            return any(name in fold_name(artists.get(item) or "") for name in names)

        for key, by_source in stating.items():
            if key not in cards:
                continue
            for source, those in by_source.items():
                if len(those) != 1 or (source == "Wikidata item" and (items_stating[key] != 1 or (those[0][0] in in_finding and not same_artist(those[0][0], cards[key])))):
                    continue
                add(those[0][0], cards[key], f"The {source} states Munich number {those[0][1]}, which the property card carries.")
        for key, those in photographs.items():
            for rid, text in those:
                if key in cards:
                    add(rid, cards[key], f"The photograph is filed under reference number 260-MP-{text}, the Munich number the property card carries.")
        by_item: dict[str, list[tuple[str, str]]] = collections.defaultdict(list)
        for rid, norm, verbatim in rdb.execute("select record_id, norm, verbatim from numbers where kind = 'wikidata' and how = 'stated'"):
            by_item[norm].append((rid, verbatim))
        for those in by_item.values():
            # Any record of a work kind that states the item: a Wikidata record places nothing itself and is on its work by a join.
            anchors = [r for r, _ in those if r not in joiners and record_kind(r) in FL.WORK_KINDS]
            new = [(r, verbatim) for r, verbatim in those if r in joiners]
            per_kind = collections.Counter(joiners[r] for r, _ in new)
            for r, verbatim in new:
                # Wikidata's own records of one item are that item; open museum records are one object only where one of them names the item.
                if joiners[r] == "museum_open" and per_kind["museum_open"] > 1:
                    continue
                add(r, anchors, f"Both state Wikidata item {verbatim}.")
        return why, added

    def _series_joins(self, rdb: Any, union: _Union, with_stops: set[str]) -> dict[frozenset, str]:
        """Join two cards of different series that are one object read twice (``same_card_object``), and say why."""
        cards: dict[str, dict[str, Any]] = {}
        for rid, title, artist, source in rdb.execute("select id, title, artist, source from records where kind = 'card'"):
            if rid in with_stops:
                cards[rid] = {"title": title, "artist": artist, "series": json.loads(source).get("series")}
        by_number: dict[str, list[str]] = collections.defaultdict(list)
        for rid, norm, verbatim in rdb.execute("select record_id, norm, verbatim from numbers where kind = 'munich' and how != 'link' and record_id like 'card:%'"):
            if rid in cards and "parts" not in cards[rid]:
                cards[rid]["parts"], cards[rid]["number"] = number_parts(verbatim), verbatim
                by_number[norm].append(rid)
        why: dict[frozenset, str] = {}
        for rids in by_number.values():
            if len(rids) < 2:
                continue
            # As the export's own rule says, numbers that one series writes on more than one card are a range or a set, and
            # join nothing: each card of a pair must be the only card of its series to write those numbers.
            per_series = collections.Counter((cards[r]["series"], cards[r]["parts"]) for r in rids)
            for i, a in enumerate(rids):
                for b in rids[i + 1:]:
                    if per_series[(cards[a]["series"], cards[a]["parts"])] > 1 or per_series[(cards[b]["series"], cards[b]["parts"])] > 1:
                        continue
                    # Only a join that reads two works as one is this rule's: the export may already have joined the two.
                    if union.find(a) != union.find(b) and same_card_object(cards[a], cards[b]):
                        union.join(a, b)
                        why[frozenset((a, b))] = (f"Two cards from different series ({cards[a]['series']}, {cards[b]['series']}) write the same numbers, "
                                                  f"{cards[a]['number']} and {cards[b]['number']}, their subjects agree and their artists agree or one is blank.")
        return why

    @staticmethod
    def _town(pid: str, places: dict[str, dict[str, Any]]) -> str:
        """The town a site or a museum lies in: one on the list within a few kilometres, or, for a museum that names its town
        ("Cleveland Museum of Art", 6 km from Cleveland's point), that town within TOWN_KM. A depot or a collecting point
        stays itself: the Munich collecting point is not the town of Munich."""
        p = places[pid]
        if p["kind"] not in ("site", "museum"):
            return pid
        near = [(km(p, q), q["id"]) for q in places.values() if q["kind"] == "town" and abs(q["lat"] - p["lat"]) < .1 and km(p, q) < SAME_KM]
        if near:
            return min(near)[1]
        if p["kind"] == "museum":
            words = set(re.findall(r"[a-z]+", fold_name(p["name"])))
            named = [(km(p, q), q["id"]) for q in places.values() if q["kind"] == "town" and abs(q["lat"] - p["lat"]) < .5 and km(p, q) < TOWN_KM
                     and set(re.findall(r"[a-z]+", fold_name(q["name"]))) <= words]
            if named:
                return min(named)[1]
        return pid

    def _pictures(self, works: list[Work], rdb: Any, added: frozenset[str] | set[str] = frozenset()) -> dict[str, dict[str, Any]]:
        held: dict[str, dict[str, Any]] = {}
        for rid, kind, title, artist, source, thumb in rdb.execute("select id, kind, title, artist, source, thumb from records where kind != 'card' and thumb like '%\"file\"%'"):
            image = json.loads(thumb)
            if image.get("file"):
                held[rid] = {"kind": kind, "title": title, "artist": artist, "source": json.loads(source), "image": image}
        by_number: dict[str, set[str]] = collections.defaultdict(set)
        for rid, norm in rdb.execute("select record_id, norm from numbers where kind = 'munich' and how != 'link' and record_id like 'wikidata:%'"):
            by_number[norm].add(rid)
        cards: dict[str, tuple[str, str]] = {}
        for rid, norm, verbatim in rdb.execute("select record_id, norm, verbatim from numbers where kind = 'munich' and how != 'link' and record_id like 'card:%'"):
            cards.setdefault(rid, (norm, verbatim))
        wanted = {r for work in works for r in work.records if r.startswith("card:") and r in cards}
        artists: dict[str, tuple[str, str]] = {}
        for rid, title, artist in rdb.execute("select id, title, artist from records where kind = 'card'"):
            if rid in wanted:
                artists[rid] = (title, artist)
        items: dict[str, tuple[str, str]] = {}
        for rid, artist, title in rdb.execute("select id, artist, title from records where kind = 'wikidata'"):
            items[rid] = (artist or "", title)
        for work in works:
            own = sorted((r for r in work.records if r in held and r not in added), key=lambda r: (PICTURE_ORDER.index(held[r]["kind"]) if held[r]["kind"] in PICTURE_ORDER else 9, r))
            # A Munich photograph the archive files under the work's number is its picture only where nothing else is:
            # a museum's or a Wikidata image of the work, its own or borrowed by the card rule below, comes first.
            filed = [r for r in own if r.startswith("photo:naid-")]
            own = [r for r in own if r not in filed]
            if own:
                r = own[0]
                work.picture = {"record": r, **held[r], "via": None}
                continue
            for card in (r for r in work.records if r.startswith("card:")):
                if card not in cards or card not in artists:
                    continue
                norm, verbatim = cards[card]
                stating = by_number.get(norm, set())
                name = surname(artists[card][1])
                if len(stating) != 1 or name is None:
                    continue
                item = next(iter(stating))
                if item not in held or name not in fold_name(items.get(item, ("", ""))[0]):
                    continue
                work.picture = {"record": item, **held[item], "via": {"card": card, "number": verbatim, "card_title": artists[card][0], "card_artist": artists[card][1]}}
                break
            if work.picture is None and filed:
                work.picture = {"record": filed[0], **held[filed[0]], "via": None}
        return held

    # ---------- reading ----------

    def work_of(self, rid: str) -> Optional[Work]:
        d = self.data()
        at = d["of_record"].get(rid)
        return d["works"][at] if at is not None else None

    def file_english(self) -> WF.English:
        """The stored English of the notices, indexed once so a notice's paragraphs can be put back together from it."""
        if self._file_english is None:
            self._file_english = WF.English(self.reader.english)
        return self._file_english

    def picture(self, work: Work) -> Optional[dict[str, Any]]:
        p = work.picture
        if p is None:
            return None
        image, source = p["image"], p["source"]
        label = f"Wikidata item {source.get('ref')}" if p["kind"] == "wikidata" else " ".join(x for x in (source.get("name"), source.get("ref")) if x)
        out = {"file": image["file"], "record": p["record"], "title": p["title"], "artist": p["artist"], "rights": image.get("rights"), "source": image.get("source"), "label": label,
               "caption": f"Picture from {label} · {', '.join(x for x in (image.get('source'), image.get('rights')) if x)}"}
        if p["via"]:
            via = p["via"]
            out["via"] = via
            out["caption"] = (f"Picture from {label}, which states Munich number {via['number']} and names the same artist as the card. "
                              f"A shared number is a reason to read them together, not proof they are one object. {', '.join(x for x in (image.get('source'), image.get('rights')) if x)}")
        return out

    def summary(self, work: Work) -> dict[str, Any]:
        """A work as a list row shows it."""
        d = self.data()
        head = self.records.titles([work.main]).get(work.main) or {"id": work.main, "title": work.main, "artist": None}
        cards = [r for r in work.records if r.startswith("card:")]
        card = self.records.titles(cards[:1]).get(cards[0]) if cards and not work.main.startswith("card:") else None
        marks = self._marks(work)
        years = [s.y0 for s in work.trail if s.y0 is not None and s.how != "now"]
        now_at = next((s.place for s in reversed(work.trail) if s.how == "now"), None)
        depot = next((s.place for s in work.trail if d["places"][s.place]["kind"] == "depot"), None)
        return {"id": work.main, "title": head["title"], "artist": head.get("artist"), "records": list(work.records), "card_title": card["title"] if card else None,
                "card_artist": card.get("artist") if card else None, "picture": self.picture(work), "places": len(marks),
                "first": min(years) if years else None, "last": None if now_at else (max(years) if years else None), "now": d["places"][now_at]["name"] if now_at else None,
                "through": d["places"][depot]["name"] if depot else None}

    def _marks(self, work: Work) -> list[str]:
        d = self.data()
        seen: list[dict[str, Any]] = []
        for s in work.trail:
            p = d["places"][s.place]
            if not any(km(p, q) < SAME_KM for q in seen):
                seen.append(p)
        return [p["id"] for p in seen]

    def year(self, year: int) -> dict[str, Any]:
        d = self.data()
        now = d["now"]
        if not TIME_MIN <= year <= now:
            raise ValueError(f"The year is between {TIME_MIN} and {now}.")
        cells = d["years"][year - TIME_MIN]
        rows = []
        totals = dict.fromkeys((*KINDS, "stopped", "rule_card"), 0)
        for pid, counts in cells.items():
            p = d["places"][pid]
            row = {**p, **dict(zip((*KINDS, "stopped", "rule_card"), counts))}
            for k, n in zip((*KINDS, "stopped", "rule_card"), counts):
                totals[k] += n
            rows.append(row)
        rows.sort(key=lambda r: (-(r["dated"] + r["museum"] + r["rule"]), -r["stopped"], r["name"]))
        return {"year": year, "now": now, "works": len(d["works"]), "placed": {k: totals[k] for k in KINDS}, "stopped": totals["stopped"], "rule_card": totals["rule_card"],
                "places": rows, "first_years": d["first_years"], "meta": self.places.meta()}

    def years(self) -> dict[str, Any]:
        """Records with a date of their own, per year, for the time bar; and the works placed in each year."""
        d = self.data()
        placed = [sum(c[0] + c[1] + c[2] for c in cells.values()) for cells in d["years"]]
        return {"from": TIME_MIN, "now": d["now"], "dated": [{"year": y, "records": n} for y, n in sorted(d["dated"].items())],
                "placed": [{"year": TIME_MIN + i, "works": n} for i, n in enumerate(placed)], "works": len(d["works"])}

    def opening(self) -> list[dict[str, Any]]:
        d = self.data()
        return [{"id": pid, "name": d["places"][pid]["name"], "year": v["year"], "how": v.get("how"), "source": v["source"]} for pid, v in sorted(d["opened_info"].items()) if pid in d["places"]]

    def place(self, place_id: str, year: int, offset: int, limit: int) -> Optional[dict[str, Any]]:
        d = self.data()
        place = d["places"].get(place_id)
        if place is None:
            return None
        if not TIME_MIN <= year <= d["now"]:
            raise ValueError(f"The year is between {TIME_MIN} and {d['now']}.")
        # One base for the page: the works a record places here, with or without a year (see placing()).
        works = [d["works"][w] for w in d["placed"].get(place_id, [])]
        named_only = len(d["named"].get(place_id, [])) - len(works)
        cell = d["years"][year - TIME_MIN].get(place_id, [0, 0, 0, 0])
        before: collections.Counter = collections.Counter()
        after: collections.Counter = collections.Counter()
        before_from: collections.Counter = collections.Counter()
        card_depot_works = 0
        cards: set[str] = set()
        undated = True
        for work in works:
            trail = work.trail
            at = [i for i, s in enumerate(trail) if s.place == place_id]
            # Both sides read the work's one list of moves, so this place's "went to X" is X's "came from" this place.
            for a, b in moves(trail):
                if b.place == place_id:
                    before[a.place] += 1
                    before_from[record_kind(a.rid)] += 1
                if a.place == place_id:
                    after[b.place] += 1
            depot_rows = [trail[i] for i in at if trail[i].rid.startswith("card:") and trail[i].field == "Depot"]
            if depot_rows:
                card_depot_works += 1
                cards.update(s.rid for s in depot_rows)
                undated = undated and all(s.how in ("by", None) for s in depot_rows)
        depot = None
        if cards:
            series = {self.records.titles([rid]).get(rid, {}).get("source", {}).get("series", "") for rid in sorted(cards)[:200]}
            # The cards' sentence opens the page only for a depot, or where most of the place's works come from cards naming
            # it as their depot; a city a few cards name keeps its own opening.
            depot = {"cards": len(cards), "works": card_depot_works, "undated": undated, "munich": all(str(x).startswith("Munich") for x in series),
                     "frame": place["kind"] == "depot" or card_depot_works * 2 > len(works)}
        ranked = sorted(works, key=lambda w: (w.picture is None, PM.record_rank(w.main)))
        files: set[str] = set()
        unique: list[Work] = []
        for w in ranked:
            # One picture once: two works that hold the same image file are shown by the first of them.
            if w.picture is not None:
                if w.picture["image"]["file"] in files:
                    continue
                files.add(w.picture["image"]["file"])
            unique.append(w)

        def named_counts(counter: collections.Counter, inc: Optional[dict[str, set[str]]] = None) -> list[dict[str, Any]]:
            rows = [{"id": pid, "name": d["places"][pid]["name"], "kind": d["places"][pid]["kind"], "lat": d["places"][pid]["lat"], "lon": d["places"][pid]["lon"], "n": n,
                     "included": sorted(d["places"][x]["name"] for x in (inc or {}).get(pid, ()))} for pid, n in counter.most_common()]
            total = sum(counter.values())
            drawn = [r for r in rows if r["id"] != place_id and r["n"] >= total * FLOW_SHARE and SAME_KM <= km(r, place) <= FLOW_KM][:FLOW_MOST]
            for r in rows:
                r["drawn"] = r in drawn
                r["far"] = km(r, place) > FLOW_KM
            return rows
        # Each row is one exact place, never a museum folded into its town: only then does a pair read the same from both ends.
        sides = (named_counts(before), named_counts(after))
        # One scale for both sides: a line's width follows the square root of its works against the largest line on the map, so
        # 2 works before Coburg are not drawn as wide as the 672 after it. Never wider than the cap.
        top = max((r["n"] for rows in sides for r in rows if r["drawn"]), default=1)
        for rows in sides:
            for r in rows:
                r["w"] = round(FLOW_MIN_W + (FLOW_MAX_W - FLOW_MIN_W) * math.sqrt(r["n"] / top), 2) if r["drawn"] else 0
        return {"place": {**place, "opened": d["opened_info"].get(place_id)}, "note": RD.note_for_place(place["name"]), "year": year, "here": dict(zip((*KINDS, "stopped"), cell)), "named": len(works), "named_only": named_only, "depot": depot,
                "before": {"n": sum(before.values()), "from": dict(before_from), "places": sides[0]},
                "next": {"n": sum(after.values()), "places": sides[1]}, "pictured": len(files),
                "works": [self.summary(w) for w in unique[offset:offset + limit]], "total": len(unique), "offset": offset, "limit": limit, "meta": self.places.meta()}

    def last_place(self, rid: str) -> Optional[str]:
        """The last place a record's own trail names, in the record's order."""
        rows = [dict(r) for r in self.places.db().execute("select * from stops where record_id = ? order by step", (rid,))]
        placed = [r for r in order_work([(rid, rows)], self.data()["places"], self.data()["now"]) if r["status"] == "placed"]
        return placed[-1]["place_id"] if placed else None

    def findings(self, findings: list[dict[str, Any]]) -> dict[str, Any]:
        """One mark per finding, at the last place the first of its records that names a place names. A trail that ends at a
        collecting point is a mark of its own kind: the records stop there. Worked out once: the files never change."""
        with self._findings_lock:
            if self._findings is None:
                self._findings = self._find(findings)
            return self._findings

    def _find(self, findings: list[dict[str, Any]]) -> dict[str, Any]:
        d = self.data()
        db = self.records.db()
        out: dict[str, dict[str, Any]] = {}
        unplaced = 0
        for f in findings:
            rids = [r["record_id"] for r in db.execute("select record_id from finding_records where finding = ? order by position", (f["id"],))]
            place = None
            for rid in rids:
                place = self.last_place(rid)
                if place:
                    break
            first = self.work_of(rids[0]) if rids else None
            # A record that is on no work of the map (a Wikidata item names no place) is its own work: its own held image.
            picture = self.picture(first) if first else self.picture(Work((rids[0],), [], rids[0], held=d["held"].get(rids[0]))) if rids else None
            out[f["id"]] = {"check": f.get("check"), "place": place, "stopped": place in d["collecting"] if place else False, "picture": picture, "work": first.main if first else None}
            unplaced += place is None
        used = {v["place"] for v in out.values() if v["place"]}
        return {"marks": out, "places": {pid: d["places"][pid] for pid in used}, "unplaced": unplaced}

    def _reasons(self, work: Work) -> list[dict[str, str]]:
        """Why each pair of the work's records is read together, in the export's words where it gives them."""
        d = self.data()
        rids = work.records
        marks = ",".join("?" * len(rids))
        db, rdb = self.places.db(), self.records.db()
        out = [{"a": r["a"], "b": r["b"], "kind": r["kind"], "why": r["why"]} for r in db.execute(f"select a, b, kind, why from joins where a in ({marks}) or b in ({marks})", (*rids, *rids))]
        for a, b, kind, label in rdb.execute(f"select a, b, kind, label from confirmed where a in ({marks}) or b in ({marks})", (*rids, *rids)):
            out.append({"a": a, "b": b, "kind": kind, "why": f"A {'photo' if kind == 'photo' else 'ledger'} link: {label}."})
        mnr: dict[str, list[str]] = collections.defaultdict(list)
        for rid, verbatim in rdb.execute(f"select record_id, verbatim from numbers where kind = 'mnr' and how != 'link' and record_id in ({marks})", rids):
            mnr[W.leading_number(verbatim)].append(rid)
        for number, those in mnr.items():
            for other in those[1:]:
                out.append({"a": those[0], "b": other, "kind": "mnr", "why": f"Both state MNR {number}."})
        for i, a in enumerate(rids):
            for b in rids[i + 1:]:
                why = d["series_joins"].get(frozenset((a, b)))
                if why:
                    out.append({"a": a, "b": b, "kind": "series", "why": why})
        return out

    def catalog(self) -> dict[str, Any]:
        """The sources and the names, read once from the whole records file: what the Sources page and the People list show."""
        with self._catalog_lock:
            if self._catalog is None:
                self._catalog = self._build_catalog()
            return self._catalog

    def _build_catalog(self) -> dict[str, Any]:
        finder = self.finder()
        db = self.records.db()
        kinds: dict[str, dict[str, Any]] = {}
        names: collections.Counter = collections.Counter()
        by_artist: dict[str, set[int]] = collections.defaultdict(set)
        of_record = self.data()["of_record"]
        for rid, kind, source, thumb, artist in db.execute("select id, kind, source, thumb, artist from records"):
            k = kinds.setdefault(kind, {"records": 0, "institutions": collections.Counter(), "rights": collections.Counter(), "licences": collections.Counter(), "credits": collections.Counter(), "link": None})
            k["records"] += 1
            s = json.loads(source)
            # What the records say of their own licence and credit, where they say it (an auction lot: the Getty's CC0).
            if s.get("licence"):
                k["licences"][s["licence"]] += 1
            if s.get("credit"):
                k["credits"][s["credit"]] += 1
            k["institutions"][s.get("name") or "Not recorded"] += 1
            if k["link"] is None and s.get("url"):
                k["link"] = re.sub(r"^(https?://[^/]+).*", lambda m: m.group(1), s["url"])
            if thumb:
                rights = json.loads(thumb).get("rights")
                k["rights"][rights or "Not recorded"] += 1
            shown = RD.display_artist(artist)
            if kind in ("museum", "notice") and shown and rid in of_record and not NOT_AN_ARTIST.search(shown):
                by_artist[shown].add(of_record[rid])
        for rid, joined in db.execute("select record_id, people from search where people != ''"):
            if record_kind(rid) not in NAME_KINDS:
                continue
            for name in {clean_name(p) for p in NAME_BREAK.split(joined)}:
                if name:
                    names[name] += 1
        ordered = sorted(names.items(), key=lambda x: (-x[1], fold_name(x[0])))
        sources = []
        notes = self.records.meta().get("kind_notes") or {}
        for kind, label in finder.sources.items():
            k = kinds.get(kind)
            if k is None:
                continue
            # A kind that is not an object forms no work: its records are counted as records, never as works.
            work = kind in FL.WORK_KINDS or kind in JOINING_KINDS
            bit = ((finder.bits & np.uint32(finder.source_bits[kind])) != 0) if work else np.zeros(finder.n, dtype=bool)
            # Works only: a record of the kind that is on no work has the kind's bit too, and is no work.
            bit[finder.base:] = False
            placed = bit & finder.located
            missing = np.iinfo(np.int16).min
            first, last = finder.first[bit], finder.last[bit]
            first, last = first[first != missing], last[last != missing]
            sources.append({"kind": kind, "label": label, "work": work, "records": k["records"], "works": int(np.count_nonzero(bit)), "works_placed": int(np.count_nonzero(placed)),
                            "first": int(first.min()) if first.size else None, "last": int(last.max()) if last.size else None,
                            "institutions": [{"name": n, "records": c} for n, c in k["institutions"].most_common()],
                            "rights": [{"name": n, "records": c} for n, c in k["rights"].most_common()], "link": k["link"],
                            # The records' own licence and credit, counted like the pictures' rights, and the export's note on the kind.
                            "licences": [{"name": n, "records": c} for n, c in k["licences"].most_common()],
                            "credits": [{"name": n, "records": c} for n, c in k["credits"].most_common()],
                            "note": notes.get(kind) or notes.get(kind.split("_")[0])})
        return {"sources": sources, "people": ordered, "artists": sorted(by_artist, key=lambda a: (-len(by_artist[a]), a))[:3]}

    def people(self, q: str, offset: int, limit: int) -> dict[str, Any]:
        rows = self.catalog()["people"]
        words = fold_name(q).split()
        if words:
            rows = [r for r in rows if all(w in fold_name(r[0]) for w in words)]
        return {"total": len(rows), "offset": offset, "limit": limit, "items": [{"name": n, "records": c} for n, c in rows[offset:offset + limit]]}

    def lookup(self, q: str) -> dict[str, Any]:
        finder = self.finder()
        words = fold_name(q).split()
        catalog = self.catalog()
        places = [p for p in finder.all_places if all(w in fold_name(p["name"]) for w in words)][:5]
        people = [{"name": n, "records": c} for n, c in catalog["people"] if all(w in fold_name(n) for w in words)][:5]
        return {"query": q, "places": [{"id": p["id"], "name": p["name"], "kind": p["kind"], "country": p["country"]} for p in places], "people": people, "works": finder.find_works(q, 5)}

    def config(self) -> dict[str, Any]:
        """What the start page and the Sources page need."""
        finder = self.finder()
        catalog = self.catalog()
        counts = finder.answer(FL.Filter(), "title", False, 0, 1)
        meta = self.places.meta()
        return {"generation": meta.get("generation"), "exported_at": meta.get("exported_at"), "now": finder.now, "first_year": finder.first_year, "works": finder.base, "located": counts["located"], "no_place": counts["no_place"],
                # The records of a kind that describes an object that no work joins: the Works list leaves them out and says how many.
                "unjoined": int(np.count_nonzero(finder.unjoined)),
                "kinds": finder.kinds, "sources": catalog["sources"], "top_places": [{"id": p["id"], "name": p["name"], "works": p["works"]} for p in counts["places"][:3]],
                "top_artists": catalog["artists"], "top_people": [n for n, _ in catalog["people"][:3]]}

    def work(self, rid: str) -> Optional[dict[str, Any]]:
        """One work: its records, its picture, the notice's own fields, and its stops in order, numbered, with the lines between them."""
        d = self.data()
        work = self.work_of(rid)
        is_work = work is not None
        if work is None:
            if self.records.titles([rid]).get(rid) is None:
                return None
            work = Work((rid,), [], rid, held=d["held"].get(rid))
        db = self.places.db()
        now = d["now"]
        drawn = [r for r in work.records if r not in d["repeats"]]
        rows = order_work([(record, [dict(r) for r in db.execute("select * from stops where record_id = ? order by step", (record,))]) for record in drawn], d["places"], now)
        heads = self.records.titles(work.records)
        marks_in = ",".join("?" * len(work.records))
        numbers: dict[str, str] = {}
        for card, verbatim in self.records.db().execute(f"select record_id, verbatim from numbers where kind = 'munich' and how != 'link' and record_id in ({marks_in})", work.records):
            numbers.setdefault(card, W.leading_number(verbatim))
        stops = number_stops(rows, d["places"], heads, numbers, d["opened"])
        lines = join_lines(stops)
        notice = next((r for r in work.records if r.startswith("notice:")), None)
        fields: list[dict[str, str]] = []
        material = size = None
        if notice:
            body = self.records.body(notice) or {}
            values = {f["label"]: f["value"] for f in body.get("fields", [])}
            fields = [{"label": k, "value": values[k]} for k in NOTICE_FIELDS if values.get(k)]
            material = next((values[k] for k in MATERIAL_FIELDS if values.get(k)), None)
            size = next((values[k] for k in SIZE_FIELDS if values.get(k)), None)
        munich = list(dict.fromkeys(numbers[r] for r in work.records if r.startswith("card:") and r in numbers))
        mnr = [heads[r]["source"].get("ref") for r in work.records if r.startswith("notice:") and r in heads]
        summary = self.summary(work) if work.trail else None
        reasons = self._reasons(work)
        bodies = [body for r in work.records if (body := self.records.body(r)) is not None]
        # The map's part of the old reader pages: one mark per place and the lines between them. The sentences those pages
        # wrote for each stop ("Held at the ... depot.") are not sent: the page shows the records' own words (workfile.py).
        told = self.reader.story(stops, lines, fields, km, d["place_words"])
        finder = d["finder"]
        kind = record_kind(work.main)
        # A record on no work (a sale, a lot, a card no other record joins) is a page of that one record, called by its kind.
        # A sale says how many lots the export holds for it: "Lots of this sale" opens the list filtered to them (sale=).
        lots = finder.lots_of.get(work.main.split(":", 1)[1]) if kind == "sale" else None
        return {"id": work.main, "asked": rid, "summary": summary, "is_work": is_work, "kind": kind, "kind_label": finder.kind_label(kind),
                "lots": None if kind != "sale" else {"sale": work.main, "count": 0 if lots is None else int(lots.size)},
                "records": [{**heads[r], "drawn": r not in d["repeats"]} for r in work.records if r in heads],
                "joins": reasons, "picture": self.picture(work), "notice": notice, "fields": fields, "material": material, "size": size, "mnr": mnr, "munich": munich,
                # The research file: each record as itself (workfile.py). The stops and the story below are the map's.
                "file": WF.build(work.main, bodies, reasons, self.records, self.file_english(), (summary or {}).get("title") or (heads.get(work.main) or {}).get("title") or work.main),
                "stops": stops, "lines": lines, "now": now, "meta": self.places.meta(),
                "story": {"marks": told["marks"], "routes": told["routes"], "today": told["today"], "artist": RD.display_artist((summary or {}).get("artist") or (heads.get(work.main) or {}).get("artist")),
                          "notice_url": heads[notice]["source"].get("url") if notice and notice in heads else None}}

    def _row(self, work: Work) -> dict[str, Any]:
        """A work as the Works list shows it."""
        s = self.summary(work)
        via = s["picture"] and s["picture"].get("via")      # a card's words are its label; the item with the picture names the work
        return {"id": s["id"], "title": (s["picture"]["title"] if via else s["title"]).strip('"“” '), "artist": RD.display_artist(s["picture"]["artist"] if via else s["artist"]), "picture": s["picture"], "now": s["now"]}

    def listing(self, q: str, person: str, offset: int, limit: int) -> dict[str, Any]:
        """The works with a picture: France's recovered paintings first, then by title. ``person`` narrows to the French
        notices that name a dealer, the same list "More with" counts."""
        d = self.data()
        with self._listing_lock:
            if self._listing is None:
                mains = {w.main: w for w in d["works"] if w.picture is not None}
                heads: dict[str, tuple[str, Optional[str]]] = {}
                for rid, title, artist in self.records.db().execute("select id, title, artist from records"):
                    if rid in mains:
                        heads[rid] = (title, artist)
                owners = self._owner_words(mains)
                rows = []
                for rid, w in mains.items():
                    title, artist = heads.get(rid, (rid, None))
                    if w.picture.get("via"):
                        title, artist = w.picture["title"], w.picture["artist"]
                    rows.append({"work": w, "title": title, "artist": artist, "fold": fold_name(f"{title} {RD.display_artist(artist)} {owners.get(rid, '')}")})
                rows.sort(key=lambda r: (not r["work"].main.startswith("notice:"), fold_name(r["title"]).strip('"“” ')))
                self._listing = rows
        found = self._listing
        who = next((x for x in RD.DEALERS if x["slug"] == person), None)
        if person and who is None:
            raise ValueError("No such person on this list.")
        if who is not None:
            named = {d["of_record"].get(r) for r in self.reader.named(self.records)[who["slug"]]}
            found = [r for r in found if d["of_record"].get(r["work"].main) in named]
        words = fold_name(q).split()
        if words:
            found = [r for r in found if all(w in r["fold"] for w in words)]
        return {"total": len(found), "offset": offset, "limit": limit, "items": [self._row(r["work"]) for r in found[offset:offset + limit]],
                "person": {"slug": who["slug"], "name": who["name"], "them": who["them"], "count": len(self.reader.named(self.records)[who["slug"]])} if who else None}

    def _owner_words(self, mains: dict[str, Work]) -> dict[str, str]:
        """The words of each listed work's history, so a search for an owner or dealer finds the paintings."""
        out: dict[str, list[str]] = collections.defaultdict(list)
        rids = {r: main for main, w in mains.items() for r in w.records}
        for rid, words in self.places.db().execute("select record_id, words from stops where words is not null and (field = 'Historique' or field like 'Ownership step%')"):
            if rid in rids:
                out[rids[rid]].append(words)
        return {k: " ".join(dict.fromkeys(v)) for k, v in out.items()}

def number_stops(rows: list[dict[str, Any]], places: dict[str, dict[str, Any]], heads: dict[str, dict[str, Any]], numbers: Optional[dict[str, str]] = None,
                 opened: Optional[dict[str, int]] = None) -> list[dict[str, Any]]:
    """A work's rows as the stops its page lists. Placed rows in a row at one place, or one record's sentence naming
    places a few kilometres apart, are one numbered stop. A step that names no place keeps its own row, unnumbered,
    unless a numbered stop already quotes its sentence. A "held now" row marks the last numbered stop as where the work
    is now, when it is at that place; otherwise it is a stop of its own."""
    out: list[dict[str, Any]] = []
    quoted = {(r["record_id"], r["words"]) for r in rows if r["status"] == "placed"}
    held = {r["place_id"] for r in rows if r["status"] == "placed" and r["date_how"] == "now"}
    n = 0
    for row in rows:
        listed, head = bool(row.get("_listed")), bool(row.get("_head"))
        row = {k: v for k, v in row.items() if not k.startswith("_")}
        if row["status"] != "placed":
            if (row["record_id"], row["words"]) in quoted or not (row["words"] or row["date_words"]):
                continue
            out.append({"n": None, "rows": [row], "place": None, "status": row["status"], "written": row["written"], "reason": row["reason"]})
            continue
        place = places[row["place_id"]]
        row["place"] = place
        row["paper"] = paperwork(row["written"], row["words"]) if row["field"] == "Historique" else None
        if row["date_how"] == "now":
            # Only the last numbered stop, and only at the same place: a "now" never sits before stops elsewhere.
            last = next((s for s in reversed(out) if s["n"] is not None), None)
            if last is not None and same_held_place(last["place"], place):
                last["now"] = True
                last["rows"].append(row)
                continue
            n += 1
            out.append({"n": n, "rows": [row], "place": place, "status": "placed"})
            continue
        prev = out[-1] if out else None
        # A step that names no place and gives no date between two rows at one place does not split the stop.
        back = len(out) - 1
        while prev is not None and prev["n"] is None and all(x["stated_from"] is None and x["y0"] is None for x in prev["rows"]):
            back -= 1
            prev = out[back] if back >= 0 else None
        one_sentence = prev is not None and any(r["record_id"] == row["record_id"] and r["words"] == row["words"] for r in prev["rows"])
        near = prev is not None and prev["n"] is not None and km(place, prev["place"]) < SAME_KM
        joined = prev is not None and prev["n"] is not None and not prev.get("now") and (
            (row["place_id"] == prev["place"]["id"] and (one_sentence or not (prev.get("also") or head))) or (one_sentence and (near or listed)))
        if joined:
            prev["rows"].append(row)
            # The stop takes the name of its most particular place: a sale room before its town.
            if near and place["kind"] != "town" and prev["place"]["kind"] == "town":
                prev["place"] = place
            elif not near and all(km(place, q) >= SAME_KM for q in prev.setdefault("also", [])):
                prev["also"].append(place)
            continue
        n += 1
        out.append({"n": n, "rows": [row], "place": place, "status": "placed"})
    sentences: dict[tuple[str, Optional[str]], set[tuple[int, Optional[int]]]] = collections.defaultdict(set)
    for stop in out:
        if stop["n"] is not None:
            for r in stop["rows"]:
                if r["words"] and r["date_how"] in DATED_HOW:
                    sentences[(r["record_id"], r["words"])].add((stop["n"], r["stated_from"]))
    for stop in out:
        stop.setdefault("also", [])
        stop["now"] = bool(stop.get("now") or any(r["date_how"] == "now" for r in stop["rows"]))
        stop.update(describe(stop, heads, numbers or {}, opened or {}, held))
        # One sentence, one date, two numbered stops: the date may belong to either, so the page says the sentence gives one.
        stop["shared_date"] = False
        if stop["n"] is not None and stop["year"] is not None:
            for r in stop["rows"]:
                seen = sentences.get((r["record_id"], r["words"]), set())
                if r["date_how"] in DATED_HOW and len({n for n, _ in seen}) > 1 and len({y for _, y in seen}) == 1:
                    stop["shared_date"] = True
    since_held(out)
    return out


def since_held(stops: list[dict[str, Any]]) -> None:
    """The year "to today" runs from, on the stop where the work is held now (``since``, and ``since_n``, the stop whose
    year it is). That stop's own year; or, when it has none, the year of the last stop before it that is not paperwork,
    when that stop is at the same place and the records date nothing between the two (a step that names no place, such
    as a 1941 sale or a 1969 deposit, breaks it). Otherwise none: the map says "now"."""
    for s in stops:
        s["since"] = s["since_n"] = None
    held_at = next((i for i in range(len(stops) - 1, -1, -1) if stops[i]["n"] is not None and stops[i]["now"]), None)
    if held_at is None:
        return
    held = stops[held_at]
    # The held-now row is the page's last word; a step the records date after the stop it marks (a deposit in 1969) breaks it.
    if any(s["n"] is None and (s["year"] is not None or s["span"]) for s in stops[held_at + 1:]):
        return
    if held["year"] is not None:
        # Never before the row that says when the holder acquired it: a town's earlier sale is not the holding.
        acquired = next((r["stated_from"] for r in held["rows"] if r["date_how"] == "now" and r["stated_from"] is not None), None)
        held["since"] = max(held["year"], acquired) if acquired is not None else held["year"]
        return
    for i in range(held_at - 1, -1, -1):
        s = stops[i]
        if s["n"] is None:
            if s["year"] is not None or s["span"]:
                return
            continue
        if s["paper"]:
            continue
        if s["year"] is not None and s["place"] is not None and same_held_place(s["place"], held["place"]):
            held["since"], held["since_n"] = s["year"], s["n"]
        return


def describe(stop: dict[str, Any], heads: dict[str, dict[str, Any]], numbers: dict[str, str], opened: Optional[dict[str, int]] = None,
             held: Iterable[str] = ()) -> dict[str, Any]:
    """What a stop's row shows: its year as the records give it, where the strip puts it, and its sources. A year a record
    states at a museum before the museum opened, where the work is not held now, is not the stop's year: the row says the
    record writes it."""
    rows = stop["rows"]
    early = next(({"year": y, "opened": (opened or {})[r["place_id"]]} for r in rows if (y := early_year(r, opened or {}, held)) is not None), None)
    dated = [r for r in rows if r["date_how"] in DATED_HOW and r["stated_from"] is not None and early_year(r, opened or {}, held) is None]
    by = next((r for r in rows if r["date_how"] == "by"), None)
    upto = next((r for r in rows if r["date_how"] in DATED_HOW and r["stated_from"] is None and r["stated_to"] is not None and early_year(r, opened or {}, held) is None), None)
    words = None
    year = span = None
    if dated:
        first = min(dated, key=lambda r: r["stated_from"])
        words = first["date_words"]
        year = first["stated_from"]
    elif by is not None:
        found = _ARRIVAL_WORDS.match(by["date_words"] or "")
        words = f"by {found.group(1)}" if found else None
        span = [None, by["stated_to"]]
    elif upto is not None:
        # "sold by 1922": the export gives the last year and no first.
        words = f"by {upto['stated_to']}"
        span = [None, upto["stated_to"]]
    elif stop["now"]:
        held = next((r for r in rows if r["date_how"] == "now" and r["stated_from"] is not None), None)
        # "Acquired 1937, held now": the year column says "Acquired 1937"; the row's badge says "now".
        words, year = (_HELD_NOW.sub("", held["date_words"] or "") or None, held["stated_from"]) if held else ("today", None)
    elif any(r["date_how"] == "place" for r in rows):
        # No date of its own: the strip shows the years the place worked, as a span.
        place = next(r for r in rows if r["date_how"] == "place")
        span = [place["y0"], place["y1"]]
    sources = []
    for r in rows:
        kind = record_kind(r["record_id"])
        word = SOURCE_WORDS.get(kind, kind)
        if kind == "card" and numbers.get(r["record_id"]):
            word = f"{word} {numbers[r['record_id']]}"
        elif kind in ("museum", "ledger") and heads.get(r["record_id"]):
            word = heads[r["record_id"]]["source"].get("name") or word
        if word not in sources:
            sources.append(word)
    if words and words.startswith("Arrival "):
        words = words[len("Arrival "):]
    paper = next((r["paper"] for r in rows if r.get("paper")), None)
    acquired = next((r["before_acquired"] for r in rows if r.get("before_acquired")), None)
    return {"year": year, "year_words": words, "span": span, "sources": sources, "paper": paper, "early": early, "acquired": acquired,
            "quotes": [{"record_id": r["record_id"], "words": r["words"], "written": r["written"], "lang": r["lang"], "field": r["field"], "how": r["how"], "date_words": r["date_words"]} for r in rows]}


def join_lines(stops: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What joins each numbered stop to the next that is not paperwork. A paperwork stop is a mark with no line in or
    out: the stop before it is joined to the stop after it. Solid only where the records leave nothing between two dated
    stops under two years apart (``placemap.segment``'s "line"), or where one card states both ends: its depot, then its
    arrival at the collecting point. Otherwise dotted."""
    groups = []
    unplaced: list[dict[str, Any]] = []
    for stop in stops:
        if stop["n"] is None:
            unplaced += stop["rows"]
            continue
        if stop.get("paper"):
            continue
        rows = [r for r in stop["rows"] if r["date_how"] != "now"] or stop["rows"]
        groups.append({"stop": stop, "rows": [{**r, "n": stop["n"]} for r in rows], "before": unplaced})
        unplaced = []
    out = []
    for a, b in zip(groups, groups[1:]):
        if km(a["stop"]["place"], b["stop"]["place"]) < SAME_KM:
            continue                                    # one place again, after paperwork elsewhere: no line to draw
        kind = PM.segment(a, b)["kind"]
        last, first = a["rows"][-1], b["rows"][0]
        card = (last["record_id"] == first["record_id"] and last["record_id"].startswith("card:") and last["field"] == "Depot" and first["how"] == "series" and first["step"] == last["step"] + 1)
        # Two places of one sentence with nothing between them that states an order: the records do not follow it from one to the other.
        one_sentence = last["record_id"] == first["record_id"] and last["words"] and last["words"] == first["words"]
        solid = (kind == "line" or card) and not (one_sentence and not order_between(last["words"], last["written"], first["written"]))
        out.append({"from": a["stop"]["n"], "to": b["stop"]["n"], "solid": solid, "why": "card" if card else kind})
    return out
