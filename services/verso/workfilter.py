"""The provenance map as a search tool: filter every work by words, years, how its place is known, source and kind of place.

Built once from the same year-by-year ``position()`` result as ``WorkIndex.year``: for each work, runs of years
at one place with one way of being known. A one-year range therefore gives the year answer exactly, and a range counts a
work at a place if it was there in any year of the range.

Numbers live in typed arrays. Titles and artists stay in SQLite, read a page at a time; only each work's rank in title and
artist order is kept.
"""
from __future__ import annotations

import array
import collections
import csv
import io
import re
import threading
import urllib.parse
from dataclasses import dataclass, replace
from typing import Any, Callable, Iterable, Iterator, Optional

import numpy as np

from . import workbench as W
from .workfile import NUMBER_ORDER

#: The ways a place is known, in the order of ``works.KINDS``. Code 3 is "the records stop here", which is not a location.
HOW = ("dated", "museum", "rule")
STOPPED = 3
#: A step that places the work at a place but gives the year rule no year to put it there in (a card's Depot field on a
#: card with no arrival date). It counts at the place while no years are chosen, and in no year.
NO_YEAR = 4
#: A step with a year of its own whose years the year rule counts at another place of the same work, or at none. The
#: tool does not say why. It counts at the place while no years are chosen. It is not "no date".
OVERTAKEN = 5
#: The filter's word for it, beside HOW: "undated" lists the works a record places somewhere with no year.
HOW_CODE = {"dated": 0, "museum": 1, "rule": 2, "undated": NO_YEAR, "overtaken": OVERTAKEN}
#: A record's kind and the words the page uses for it. The bit is the kind's position.
#: These six come first, in this order, with these words; any other kind the export holds follows with the export's own words.
SOURCES = {"card": "National Archives card", "museum": "Museum", "notice": "French notice", "wikidata": "Wikidata", "ledger": "Dealer ledger", "photo": "Photo"}
BITS = {k: 1 << i for i, k in enumerate(SOURCES)}
#: The kinds of record that describe an object, and so can form a work (a painting, a drawing). A record of any other
#: kind (an auction sale, an auction lot, a panel's ruling...) is never a work, even where it names a place: it is listed
#: as a record of its kind. This is the one place that says which kinds are objects.
WORK_KINDS = frozenset(SOURCES)
#: A kind of record is one bit of ``FilterIndex.bits``.
MOST_SOURCES = 32


def source_list(present: Iterable[str], labels: dict[str, str]) -> dict[str, str]:
    """The kinds of record the filter offers, kind -> words: the six above in their order (always, as before), then every
    other kind present in the export, by its id, with the export's own label (its id where the export gives none)."""
    present = set(present)
    out = dict(SOURCES)
    for kind in sorted(present - set(SOURCES)):
        out[kind] = labels.get(kind) or kind
    if len(out) > MOST_SOURCES:
        raise ValueError(f"The export holds {len(out)} kinds of record; the filter holds at most {MOST_SOURCES}.")
    return out


#: ``stops``: most documented, by how many stops the records give. ``rank``: best match for the words searched.
#: ``lot``: an auction lot's number, read from its id ("sale_lot:D-51:0288" is lot 288); anything else comes after.
SORTS = ("featured", "title", "artist", "first", "last", "place", "source", "stops", "rank", "lot")
#: How the year rule places a step that has no year of its own in the chosen years: "by" a later date the record gives
#: (a card's arrival date), or the years its place worked ("place"). Such a step is counted in those years by rule.
RULE_HOW = ("by", "place")
#: A stray tag in a record's text ("<em>"), which a snippet must not print.
_MARKUP = re.compile(r"</?[A-Za-z][^<>]*>|<[^<>]*$")


def plain_words(snippet: str) -> str:
    """A snippet as plain text: no marks around the matched words, no markup."""
    return _MARKUP.sub("", snippet).replace("\x02", "").replace("\x03", "")
#: A number stated on a record matches better than any words can.
EXACT = -1e9
SEARCHES_KEPT = 16
#: The strip's bars, in years: the narrowest that leaves no more than this many across the data's span.
BIN_WIDTHS = (10, 20, 25, 50, 100)
MOST_BINS = 26
CSV_BATCH = 500
#: A record id is safe in a page; a cell a spreadsheet would run as a formula is not.
_FORMULA = ("=", "+", "-", "@", "\t", "\r")


def csv_safe(value: Any) -> Any:
    """A cell as a spreadsheet may read it: text that starts like a formula is kept as text."""
    return "'" + value if isinstance(value, str) and value.startswith(_FORMULA) else value


def title_key(folded: str) -> str:
    """A title as the list files it: by its first letter or digit, whatever marks a record opens it with ("#Light#",
    '("Humpen") Tankard'), and titles that open with a letter before those that open with a number, as an index does.
    A title of marks alone is filed last."""
    text = re.sub(r"^[\W_]+", "", folded)
    return ("0" if text[:1].isalpha() else "1" if text else "2") + text


class Spans:
    """Collects, while the works are read, each work's runs of years at a place. Years run from ``start`` up to, not including, ``stop``."""

    def __init__(self) -> None:
        self.work, self.place, self.start, self.stop, self.code = array.array("i"), array.array("h"), array.array("h"), array.array("h"), array.array("b")
        self.places: dict[str, int] = {}

    def add(self, work: int, place: str, start: int, stop: int, code: int, card: bool) -> None:
        at = self.places.setdefault(place, len(self.places))
        coded = code + (8 if card else 0)
        if self.work and self.work[-1] == work and self.place[-1] == at and self.code[-1] == coded and self.stop[-1] == start:
            self.stop[-1] = stop
            return
        self.work.append(work)
        self.place.append(at)
        self.start.append(start)
        self.stop.append(stop)
        self.code.append(coded)


@dataclass(frozen=True)
class Filter:
    q: str = ""
    y0: Optional[int] = None
    y1: Optional[int] = None
    how: tuple[str, ...] = ()
    source: tuple[str, ...] = ()
    kind: tuple[str, ...] = ()
    place: str = ""
    #: Only works a record says this place (its id) holds now: the work's trail ends in a step whose how is "now", there.
    held: str = ""
    #: Only works on whose page a checked finding says two records differ.
    differ: bool = False
    #: Only works where one check (its key) found two records differ. Set, it implies ``differ``.
    differs: str = ""
    #: Only the lots of one auction sale: the sale's record id ("sale:D-51"). Its lots are "sale_lot:D-51:<lot>".
    sale: str = ""
    #: Only the records of a kind that describes an object (``WORK_KINDS``) that no work joins: the default list leaves them out.
    loose: bool = False
    #: Only the works and records with an image held here: the picture a list row shows.
    pic: bool = False

    @property
    def placed_only(self) -> bool:
        """A filter about where a work was: a work with no location cannot match it."""
        return self.y0 is not None or self.y1 is not None or bool(self.how or self.kind or self.place)


class FilterIndex:
    def __init__(self, spans: Spans, works: list[Any], extras: list[tuple[str, str]], places: dict[str, dict[str, Any]], now: int, first_year: int, records: W.RecordStore,
                 held: dict[str, dict[str, Any]], order_words: dict[str, tuple[str, str]], fold: Callable[[Any], str], display_artist: Callable[[Any], str],
                 sources: Optional[dict[str, str]] = None, kinds: Optional[dict[str, str]] = None):
        #: The kind of each record of a work whose id does not open with its kind (a record of a joining kind).
        kinds = kinds or {}
        self.now, self.first_year, self.records, self.display_artist = now, first_year, records, display_artist
        #: kind -> words, in the order the page lists them, and each kind's bit; read from the export (``source_list``).
        self.sources = dict(SOURCES if sources is None else sources)
        if len(self.sources) > MOST_SOURCES:
            raise ValueError(f"The filter holds at most {MOST_SOURCES} kinds of record.")
        self.source_bits = {k: 1 << i for i, k in enumerate(self.sources)}
        self.place_ids = list(spans.places)
        self.place_at = spans.places
        self.place_info = [places[p] for p in self.place_ids]
        self.place_kind = np.array([p["kind"] for p in self.place_info], dtype=object)
        self.place_lon = np.array([p["lon"] for p in self.place_info], dtype=np.float64)
        self.place_lat = np.array([p["lat"] for p in self.place_info], dtype=np.float64)
        self.kinds = sorted({p["kind"] for p in places.values()})
        place = np.array(spans.place, dtype=np.int16)
        work = np.array(spans.work, dtype=np.int32)
        coded = np.array(spans.code, dtype=np.int8)
        code = coded & 7
        order = np.lexsort((code, work, place))
        self.s_work, self.s_place = work[order], place[order]
        self.s_start, self.s_stop = np.array(spans.start, dtype=np.int16)[order], np.array(spans.stop, dtype=np.int16)[order]
        self.s_code, self.s_card = code[order].astype(np.int8), (coded[order] & 8) != 0

        self.works = works
        self.extras = extras
        #: Set by the works index: the record's own words for (record, step) pairs, read from the places file.
        self.step_words: Optional[Callable[[list[tuple[str, int]]], dict[tuple[str, int], dict[str, Any]]]] = None
        self.place_kinds = {pid: p["kind"] for pid, p in places.items()}
        self.place_names = {pid: p["name"] for pid, p in places.items()}
        self.differ_mask: Optional[np.ndarray] = None
        #: The works each check found a difference on, by the check's key; every kind of difference has one.
        self.differ_masks: dict[str, np.ndarray] = {}
        #: Set by the service: a work's checked differences, each {"check", "text"} in the finding's own sentence.
        self.differences_of: Optional[Callable[[list[str]], list[dict[str, str]]]] = None
        self.base = len(works)
        n = self.base + len(extras)
        self.n = n
        #: Which entries are works: a list with no search, no kind of record and no sale chosen lists these alone.
        self.is_work = np.arange(n) < self.base
        self.extra_at = {rid: self.base + i for i, (rid, _) in enumerate(extras)}
        self.located = np.zeros(n, dtype=bool)
        self.located[self.s_work[(self.s_code < STOPPED) | (self.s_code >= NO_YEAR)]] = True
        self.bits = np.zeros(n, dtype=np.uint32)
        self.first = np.full(n, np.iinfo(np.int16).min, dtype=np.int16)
        self.last = np.full(n, np.iinfo(np.int16).min, dtype=np.int16)
        self.held_now = np.zeros(n, dtype=bool)
        self.last_place = np.full(n, -1, dtype=np.int16)
        self.stops = np.zeros(n, dtype=np.int32)
        names = list(places)
        name_at = {p: i for i, p in enumerate(names)}
        self.all_places = [places[p] for p in names]
        self.all_place_at = name_at
        for w, work_row in enumerate(works):
            bits = self.source_bits
            self.bits[w] = sum({bits[k] for k in (kinds.get(r) or r.split(":", 1)[0] for r in work_row.records) if k in bits})
            self.stops[w] = len(work_row.trail)
            years = [s.y0 for s in work_row.trail if s.y0 is not None and s.how != "now"]
            if years:
                self.first[w], self.last[w] = min(years), max(years)
            now_stop = next((s for s in reversed(work_row.trail) if s.how == "now"), None)
            end = now_stop or (work_row.trail[-1] if work_row.trail else None)
            self.held_now[w] = now_stop is not None
            if end is not None:
                self.last_place[w] = name_at[end.place]
        self.held = held
        #: Which entries have an image held here: a work's picture, or the image of a record on no work.
        self.has_picture = np.zeros(n, dtype=bool)
        for w, work_row in enumerate(works):
            self.has_picture[w] = bool(work_row.picture)
        for i, (rid, _) in enumerate(extras):
            self.has_picture[self.base + i] = bool(held.get(rid))
        #: Each entry's kind of record, as a position in ``kind_names``; -1 for a work. Only a record on no work has one.
        self.kind_names = list(self.sources) + sorted({k for _, k in extras} - set(self.sources))
        kind_at = {k: i for i, k in enumerate(self.kind_names)}
        self.entry_kind = np.full(n, -1, dtype=np.int16)
        #: The records of a kind that describes an object that no work joins (``Filter.loose``); set below.
        self.unjoined = np.zeros(n, dtype=bool)
        #: The lots of each auction sale, by the sale's catalogue ("D-51"): a lot's id is "sale_lot:<catalogue>:<lot>".
        lots: dict[str, list[int]] = collections.defaultdict(list)
        #: Each auction lot's number, from the digits that open the last part of its id ("0288", "0002[a]"); -1 for anything else.
        self.lot_no = np.full(n, -1, dtype=np.int64)
        for i, (rid, kind) in enumerate(extras):
            self.bits[self.base + i] = self.source_bits.get(kind, 0)
            self.entry_kind[self.base + i] = kind_at[kind]
            self.unjoined[self.base + i] = kind in WORK_KINDS
            if kind == "sale_lot":
                parts = rid.split(":", 2)
                if len(parts) == 3:
                    lots[parts[1]].append(self.base + i)
                    digits = re.match(r"\d+", parts[2])
                    if digits:
                        self.lot_no[self.base + i] = int(digits.group())
        self.lots_of = {k: np.array(v, dtype=np.int64) for k, v in lots.items()}
        #: A holder named in the address by its name, in any case: the name of each place a record says holds a work now.
        #: A name two holders share names neither.
        holder_names: dict[str, list[int]] = collections.defaultdict(list)
        for at in np.unique(self.last_place[self.held_now & (self.last_place >= 0)]):
            holder_names[self.all_places[int(at)]["name"].casefold()].append(int(at))
        self.holder_by_name = {name: ats[0] for name, ats in holder_names.items() if len(ats) == 1}
        self._rank(works, extras, order_words, fold, names, places)
        self._searches: collections.OrderedDict[str, tuple[np.ndarray, np.ndarray]] = collections.OrderedDict()
        self._lock = threading.Lock()

    def _rank(self, works: list[Any], extras: list[tuple[str, str]], words: dict[str, tuple[str, str]], fold: Callable[[Any], str], names: list[str], places: dict[str, dict[str, Any]]) -> None:
        titles, artists = [], []
        for w in works:
            title, artist = self._head(w, words.get(w.main, (w.main, None)))
            titles.append(title_key(fold(title)))
            artists.append(fold(self.display_artist(artist)))
        for rid, _ in extras:
            title, artist = words.get(rid, (rid, None))
            titles.append(title_key(fold(title)))
            artists.append(fold(self.display_artist(artist)))
        n = self.n
        by_title = sorted(range(n), key=titles.__getitem__)
        title_rank = np.empty(n, dtype=np.int32)
        title_rank[by_title] = np.arange(n, dtype=np.int32)
        by_artist = sorted(range(n), key=artists.__getitem__)
        artist_rank = np.empty(n, dtype=np.int32)
        artist_rank[by_artist] = np.arange(n, dtype=np.int32)
        no_artist = np.fromiter((not a for a in artists), dtype=bool, count=n)
        name_rank = {p: i for i, p in enumerate(sorted(names, key=lambda p: fold(places[p]["name"])))}
        place_rank = np.array([name_rank[p] for p in names], dtype=np.int32)
        at_place = np.where(self.last_place >= 0, place_rank[np.maximum(self.last_place, 0)], 0)
        missing = np.iinfo(np.int16).min
        last = np.where(self.held_now, np.iinfo(np.int16).max, self.last)
        # A title of marks alone, or none, is blank: last from A to Z and last from Z to A, like every other column's blanks.
        no_title = np.fromiter((t.startswith("2") for t in titles), dtype=bool, count=n)
        # Curatorial default sort: illustrated works first, then multi-source works, then named artists, then title.
        multi_src = (self.bits & (self.bits - 1)) != 0
        featured_tier = (
            (~self.has_picture).astype(np.int64) * 4
            + (~multi_src).astype(np.int64) * 2
            + no_artist.astype(np.int64)
        )
        columns = {"featured": (featured_tier, np.zeros(n, dtype=bool)), "title": (title_rank, no_title), "artist": (artist_rank, no_artist), "first": (self.first, self.first == missing),
                   "last": (last, (self.last == missing) & ~self.held_now), "place": (at_place, self.last_place < 0), "source": (self.bits.astype(np.int64), self.bits == 0), "stops": (self.stops, np.zeros(n, dtype=bool)),
                   "lot": (self.lot_no, self.lot_no < 0)}
        self.title_rank = title_rank
        self.orders: dict[tuple[str, bool], np.ndarray] = {}
        for name, (value, blank) in columns.items():
            wide = value.astype(np.int64)
            self.orders[(name, False)] = np.lexsort((title_rank, wide, blank)).astype(np.int32)
            self.orders[(name, True)] = np.lexsort((title_rank, -wide, blank)).astype(np.int32)

    @staticmethod
    def _head(work: Any, own: tuple[str, Optional[str]]) -> tuple[str, Optional[str]]:
        """The title and artist a work's row shows: the picture's words where a card borrows its picture from a Wikidata item, as the Works list does."""
        p = work.picture
        return (p["title"], p["artist"]) if p is not None and p.get("via") else own

    # ---------- matching ----------

    def _search(self, q: str) -> tuple[np.ndarray, np.ndarray]:
        """The entries whose records match the words or number, and each entry's best rank (lower is better)."""
        key = " ".join(q.split()).casefold()
        with self._lock:
            found = self._searches.get(key)
            if found is not None:
                self._searches.move_to_end(key)
                return found
        pairs = [(at, score) for at, score in self._entries(self._matching_records(q).items())]
        entries = np.fromiter((p[0] for p in pairs), dtype=np.int32, count=len(pairs))
        scores = np.fromiter((p[1] for p in pairs), dtype=np.float32, count=len(pairs))
        order = np.lexsort((scores, entries))
        entries, scores = entries[order], scores[order]
        first = np.ones(len(entries), dtype=bool)
        first[1:] = entries[1:] != entries[:-1]
        found = (entries[first], scores[first])
        with self._lock:
            self._searches[key] = found
            while len(self._searches) > SEARCHES_KEPT:
                self._searches.popitem(last=False)
        return found

    def _entries(self, scored: Iterable[tuple[str, float]]) -> Iterator[tuple[int, float]]:
        of_record = self.of_record
        for rid, score in scored:
            at = of_record.get(rid)
            if at is None:
                at = self.extra_at.get(rid)
            if at is not None:
                yield at, score

    def _matching_records(self, q: str) -> dict[str, float]:
        """A number named by its kind ("MNR 185", "Munich 1758") is answered by that number alone. A bare number also finds its digits in the text."""
        wanted = W.parse_query(q)
        exact = {rid: EXACT for rid in self.records.number_ids(wanted)}
        if wanted["kind"]:
            return exact
        expression = W.match_expression(q)
        return {**self.records.text_scores(expression), **exact} if expression is not None else exact

    def _validate(self, f: Filter) -> tuple[int, int]:
        for name, year in (("first", f.y0), ("last", f.y1)):
            if year is not None and not self.first_year <= year <= self.now:
                raise ValueError(f"The {name} year is between {self.first_year} and {self.now}.")
        y0 = self.first_year if f.y0 is None else f.y0
        y1 = self.now if f.y1 is None else f.y1
        if y0 > y1:
            raise ValueError("The first year is after the last year.")
        for value, allowed, what in ((f.how, HOW_CODE, "way of knowing a place"), (f.source, self.sources, "source"), (f.kind, self.kinds, "kind of place")):
            for v in value:
                if v not in allowed:
                    raise ValueError(f"No such {what}: {v}.")
        if f.held and self._held_at(f.held) is None:
            raise ValueError("No such holder.")
        if f.sale and (not f.sale.startswith("sale:") or len(f.sale) <= len("sale:")):
            raise ValueError("A sale is named by its record id, as sale:D-51.")
        if f.sale and f.sale not in self.extra_at:
            raise ValueError("No such sale.")
        if f.place and f.place not in self.place_at and f.place not in self.all_place_at:
            raise ValueError("No such place.")
        return y0, y1

    def mark_differ(self, findings: Iterable[tuple[str, list[str]]], checks: Iterable[str]) -> None:
        """Remember which works show a difference: for each finding that says two records differ, its check and its
        records in order; ``checks`` are every kind of difference, found or not. The rule is the work page's: a work
        that holds one of the records, unless the finding's first record is another record of a kind the work also holds."""
        mask = np.zeros(self.n, dtype=bool)
        masks = {check: np.zeros(self.n, dtype=bool) for check in checks}
        for check, records in findings:
            if check not in masks:
                raise ValueError(f"No such kind of difference: {check}.")
            first = records[0] if records else ""
            for rid in records:
                at = self.of_record.get(rid)
                if at is None:
                    at = self.extra_at.get(rid)
                if at is None:
                    continue
                held = set(self.works[at].records) if at < self.base else {self.extras[at - self.base][0]}
                if first in held or first.split(":")[0] not in {r.split(":")[0] for r in held}:
                    mask[at] = True
                    masks[check][at] = True
        self.differ_masks = masks
        self.differ_mask = mask

    def _entry_mask(self, f: Filter) -> Optional[np.ndarray]:
        mask = None
        if f.differ or f.differs:
            if self.differ_mask is None:
                raise ValueError("The checked differences are not loaded on this server.")
            if f.differs and f.differs not in self.differ_masks:
                raise ValueError("No such kind of difference.")
            mask = self.differ_masks[f.differs] if f.differs else self.differ_mask
        if f.source:
            wanted = (self.bits & np.uint32(sum(self.source_bits[s] for s in f.source))) != 0
            mask = wanted if mask is None else mask & wanted
        if f.loose:
            mask = self.unjoined if mask is None else mask & self.unjoined
        if f.pic:
            mask = self.has_picture if mask is None else mask & self.has_picture
        if f.sale:
            wanted = np.zeros(self.n, dtype=bool)
            wanted[self.lots_of.get(f.sale.split(":", 1)[1], np.array([], dtype=np.int64))] = True
            mask = wanted if mask is None else mask & wanted
        if f.q.strip():
            found = np.zeros(self.n, dtype=bool)
            found[self._search(f.q)[0]] = True
            mask = found if mask is None else mask & found
        if f.held:
            at = self._held_at(f.held)
            if at is None:
                raise ValueError("No such holder.")
            wanted = self.held_now & (self.last_place == at)
            mask = wanted if mask is None else mask & wanted
        return mask

    def _held_at(self, held: str) -> Optional[int]:
        """A holder named in the address: its place id, or its name in any case (the name the Held now list shows)."""
        at = self.all_place_at.get(held)
        return at if at is not None else self.holder_by_name.get(held.strip().casefold())

    def _unplaced(self, f: Filter, entries: Optional[np.ndarray], any_kind: Optional[bool] = None) -> np.ndarray:
        """The entries with no location a filter lists: none under a filter about where a work was. With no search, no kind
        of record and no sale chosen, the list is of works only; a record that is not a work is listed once the reader
        chooses its kind (``any_kind``: as if a kind were chosen), names its sale, asks for the records no work joins
        (``loose``), or searches."""
        if f.placed_only:
            return np.zeros(self.n, dtype=bool)
        none = ~self.located if entries is None else entries & ~self.located
        kind_chosen = bool(f.source or f.sale or f.loose) if any_kind is None else any_kind
        return none if f.q.strip() or kind_chosen else none & self.is_work

    def holders(self, f: Filter, chosen: Optional[np.ndarray] = None, cap: int = 400) -> list[dict[str, Any]]:
        """The places a record says hold works now, with how many works each holds under the filter, the held filter itself left out.
        ``chosen`` is the filter's own entries when it has no held filter, so they need not be found twice. A holder whose
        place is a town (the record's "now" line names a town, not a museum) is marked and listed after the others."""
        if f.held or chosen is None:
            _, chosen, _, _ = self._resolve(replace(f, held=""))
        held = chosen & self.held_now & (self.last_place >= 0)
        counts = np.bincount(self.last_place[held].astype(np.int64), minlength=len(self.all_places))
        rows = [{"id": self.all_places[i]["id"], "name": self.all_places[i]["name"], "works": int(counts[i]), "town": self.all_places[i]["kind"] == "town"} for i in np.nonzero(counts)[0]]
        rows.sort(key=lambda r: (r["town"], -r["works"], r["name"]))
        return rows[:cap]

    def _span_mask(self, f: Filter, y0: int, y1: int, entries: Optional[np.ndarray]) -> np.ndarray:
        """The spans a filter keeps, before the way of knowing and the chosen place."""
        no_year = self.s_code >= NO_YEAR
        keep = (self.s_start <= y1) & (self.s_stop > y0) & ~no_year
        if f.y0 is None and f.y1 is None:
            keep |= no_year
        if f.kind:
            keep &= np.isin(self.place_kind, list(f.kind))[self.s_place]
        if entries is not None:
            keep &= entries[self.s_work]
        return keep

    @staticmethod
    def _pairs(places: np.ndarray, works: np.ndarray) -> np.ndarray:
        """Which rows of sorted (place, work) rows are the first of their pair."""
        first = np.ones(len(places), dtype=bool)
        first[1:] = (places[1:] != places[:-1]) | (works[1:] != works[:-1])
        return first

    def counts(self, f: Filter) -> dict[str, np.ndarray]:
        """Per place, in ``place_ids`` order: works, and the split by how each is known, the works the records stop at, and the rule's cards."""
        y0, y1 = self._validate(f)
        return self._counts(self._span_mask(f, y0, y1, self._entry_mask(f)), f)

    def _counts(self, keep: np.ndarray, f: Filter) -> dict[str, np.ndarray]:
        size = len(self.place_ids)
        out: dict[str, np.ndarray] = {}
        allowed = np.zeros(6, dtype=bool)
        allowed[[HOW_CODE[h] for h in f.how] if f.how else [0, 1, 2, NO_YEAR, OVERTAKEN]] = True
        placed = keep & allowed[self.s_code]
        p, w = self.s_place[placed], self.s_work[placed]
        out["works"] = np.bincount(p[self._pairs(p, w)], minlength=size)
        for k, name in enumerate(HOW):
            of_kind = placed & (self.s_code == k)
            pk, wk = self.s_place[of_kind], self.s_work[of_kind]
            out[name] = np.bincount(pk[self._pairs(pk, wk)], minlength=size)
        cards = placed & (self.s_code == 2) & self.s_card
        pc, wc = self.s_place[cards], self.s_work[cards]
        out["rule_card"] = np.bincount(pc[self._pairs(pc, wc)], minlength=size)
        stopped = keep & (self.s_code == STOPPED)
        ps, ws = self.s_place[stopped], self.s_work[stopped]
        out["stopped"] = np.bincount(ps[self._pairs(ps, ws)], minlength=size)
        out["_placed"] = placed
        return out

    def _chosen(self, f: Filter, keep: np.ndarray) -> tuple[np.ndarray, int]:
        """Which entries the list holds, and how many have no location."""
        placed = keep
        if f.place:
            at = self.place_at.get(f.place)
            placed = keep & (self.s_place == at) if at is not None else np.zeros(len(keep), dtype=bool)
        chosen = np.zeros(self.n, dtype=bool)
        chosen[self.s_work[placed]] = True
        return chosen, 0

    def _resolve(self, f: Filter) -> tuple[dict[str, np.ndarray], np.ndarray, int, int]:
        y0, y1 = self._validate(f)
        entries = self._entry_mask(f)
        counts = self._counts(self._span_mask(f, y0, y1, entries), f)
        chosen, _ = self._chosen(f, counts["_placed"])
        located_n = int(chosen.sum())
        none = self._unplaced(f, entries)
        missing = int(none.sum())
        chosen |= none
        return counts, chosen, located_n, missing

    def _exact(self, q: str) -> np.ndarray:
        """The entries one of whose records states the number searched, exactly (not its digits in a text)."""
        exact = np.zeros(self.n, dtype=bool)
        if q.strip():
            entries, scores = self._search(q)
            exact[entries[scores == EXACT]] = True
        return exact

    def _by_rule(self, f: Filter, chosen: np.ndarray) -> np.ndarray:
        """With years chosen: the entries of the result that are in those years only by the year rule, every step that
        puts them there in those years dated by a later date of the record or by the years its place worked."""
        ruled = np.zeros(self.n, dtype=bool)
        if f.y0 is None and f.y1 is None:
            return ruled
        y0, y1 = self._validate(f)
        placed = self._counts(self._span_mask(f, y0, y1, self._entry_mask(f)), f)["_placed"]
        if f.place:
            placed = placed & (self.s_place == self.place_at.get(f.place, -1))
        work, code = self.s_work[placed], self.s_code[placed]
        other = np.zeros(self.n, dtype=bool)
        ruled[work[code == HOW_CODE["rule"]]] = True
        other[work[code != HOW_CODE["rule"]]] = True
        return ruled & ~other & chosen

    # ---------- answers ----------

    def place_rows(self, counts: dict[str, np.ndarray]) -> list[dict[str, Any]]:
        rows = []
        placed = counts["_placed"]
        pp, ww = self.s_place[placed], self.s_work[placed]
        first = self._pairs(pp, ww)
        pp, ww = pp[first], ww[first]
        size = len(self.place_ids)
        by_source = {name: np.bincount(pp[(self.bits[ww] & bit) != 0], minlength=size) for name, bit in self.source_bits.items()}
        for i in np.flatnonzero(counts["works"]):
            p = self.place_info[int(i)]
            rows.append({"id": p["id"], "name": p["name"], "lat": p["lat"], "lon": p["lon"], "country": p["country"], "kind": p["kind"], "qid": p.get("qid"), "note": p.get("note"),
                         "works": int(counts["works"][i]), "sources": {name: int(c[i]) for name, c in by_source.items() if c[i]}})
        rows.sort(key=lambda r: (-r["works"], r["name"]))
        return rows

    def kind_label(self, kind: str) -> str:
        return self.sources.get(kind) or kind

    def records_by_kind(self, hit: np.ndarray) -> dict[str, int]:
        """Of the entries listed, the records on no work, by kind of record, in the filter's order of kinds."""
        kinds = self.entry_kind[hit]
        counts = np.bincount(kinds[kinds >= 0].astype(np.int64), minlength=len(self.kind_names))
        return {k: int(c) for k, c in zip(self.kind_names, counts) if c}

    def rows(self, entries: Iterable[int], refs: bool = False) -> list[dict[str, Any]]:
        """A list row per entry. ``refs``: with the numbers each entry's records state (one more read of the records file),
        which the list shows and a file of the whole result does not."""
        wanted = [int(e) for e in entries]
        ids = [self.works[e].main if e < self.base else self.extras[e - self.base][0] for e in wanted]
        heads = self.records.heads(ids)
        listed = [list(self.works[e].records) if e < self.base else [rid] for e, rid in zip(wanted, ids)]
        numbers = self._refs(listed) if refs else None
        out = []
        for e, rid in zip(wanted, ids):
            title, artist = heads.get(rid, (rid, None))
            work = self.works[e] if e < self.base else None
            if work is not None:
                title, artist = self._head(work, (title, artist))
                picture = work.picture["image"]["file"] if work.picture else None
                records = list(work.records)
            else:
                image = self.held.get(rid)
                picture = image["image"]["file"] if image else None
                records = [rid]
            first, last = int(self.first[e]), int(self.last[e])
            missing = np.iinfo(np.int16).min
            at = int(self.last_place[e])
            bits = int(self.bits[e])
            # A card's name is the National Archives catalogue's one name for it: the artist on some cards, the presumed owner
            # or a dealer on others. So a work known from a card alone has a catalogue name and no artist, unless its row
            # borrows a Wikidata item's picture, title and artist.
            named = self.display_artist(artist) or None
            borrowed = work is not None and work.picture is not None and bool(work.picture.get("via"))
            catalogued = rid.startswith("card:") and not borrowed
            out.append({"id": rid, "title": title.strip('"“” '), "artist": None if catalogued else named, "catalogue_name": named if catalogued else None, "picture": picture, "first": None if first == missing else first,
                        "last": None if last == missing or self.held_now[e] else last, "held_now": bool(self.held_now[e]), "place": self.all_places[at]["name"] if at >= 0 else None, "place_id": self.all_places[at]["id"] if at >= 0 else None,
                        "source": [word for k, word in self.sources.items() if bits & self.source_bits[k]], "records": records,
                        # The numbers the entry's records state about the object, as written: what a reader knows it by.
                        **({} if numbers is None else {"refs": numbers[len(out)]}),
                        # A work, or a record on no work: then its kind, the words a row leads with.
                        "work": work is not None, "kind": None if work is not None else self.extras[e - self.base][1],
                        "kind_label": None if work is not None else self.kind_label(self.extras[e - self.base][1])})
        return out

    def _refs(self, listed: list[list[str]], most: int = 3) -> list[list[dict[str, str]]]:
        """For each list row, the numbers its records state about the object (never a number read from a link), each once,
        in the order a file lists the kinds of number; at most ``most`` a row, and how many more in the last one's place."""
        ids = sorted({rid for records in listed for rid in records})
        by_record: dict[str, list[tuple[str, str, str]]] = collections.defaultdict(list)
        db = self.records.db()
        for start in range(0, len(ids), 500):
            part = ids[start:start + 500]
            marks = ",".join("?" * len(part))
            for rid, kind, norm, verbatim in db.execute(f"select record_id, kind, norm, verbatim from numbers where record_id in ({marks}) and how != 'link' order by rowid", part):
                if kind in NUMBER_ORDER:
                    by_record[rid].append((kind, norm, verbatim))
        out = []
        for records in listed:
            seen: dict[tuple[str, str], str] = {}
            for rid in records:
                for kind, norm, verbatim in by_record.get(rid, ()):
                    seen.setdefault((kind, norm), verbatim)
            ordered = sorted(seen.items(), key=lambda item: (NUMBER_ORDER.index(item[0][0]), item[0][1]))
            row = [{"kind": kind, "label": W.number_name(kind), "value": W.leading_number(verbatim) if kind in ("munich", "linz") else verbatim} for (kind, _), verbatim in ordered[:most]]
            if len(ordered) > most:
                row.append({"kind": "more", "label": "", "value": f"+{len(ordered) - most}"})
            out.append(row)
        return out

    def _ordered(self, f: Filter, chosen: np.ndarray, sort: str, descending: bool) -> np.ndarray:
        """The list in order. A search lists the entries that state the number searched exactly first, then the rest;
        in each part the works come before the records that are not works; the sort orders within."""
        if sort != "rank":
            order = self.orders[(sort, descending)]
            hit = order[chosen[order]]
        else:
            if not f.q.strip():
                raise ValueError("Best match needs a search.")
            entries, scores = self._search(f.q)
            score = np.full(self.n, np.inf, dtype=np.float32)
            score[entries] = scores
            hit = np.flatnonzero(chosen)
            hit = hit[np.lexsort((self.title_rank[hit], -score[hit] if descending else score[hit]))]
        if f.q.strip():
            part = (~self._exact(f.q)[hit]).astype(np.int8) * 2 + (hit >= self.base)
            hit = hit[np.argsort(part, kind="stable")]
        return hit

    def facets(self, f: Filter) -> dict[str, dict[str, int]]:
        """Beside each option of a filter: what the list would hold once it is chosen, every other filter staying as it is.
        An option about where a work was (a way of knowing a place, a kind of place) gives works with a location; a kind
        of record or a kind of difference gives the works and records the list would show, located or not."""
        def located(other: Filter) -> np.ndarray:
            y0, y1 = self._validate(other)
            keep = self._span_mask(other, y0, y1, self._entry_mask(other))
            if other.place:
                keep &= self.s_place == self.place_at.get(other.place, -1)
            return keep
        out: dict[str, dict[str, int]] = {"how": {}, "source": {}, "kind": {}}
        spans = located(replace(f, how=()))
        for name, k in HOW_CODE.items():
            of_kind = spans & (self.s_code == k)
            out["how"][name] = int(np.unique(self.s_work[of_kind]).size)
        allowed = np.zeros(6, dtype=bool)
        allowed[[HOW_CODE[h] for h in f.how] if f.how else [0, 1, 2, NO_YEAR, OVERTAKEN]] = True
        spans = located(replace(f, source=())) & allowed[self.s_code]
        seen = np.zeros(self.n, dtype=bool)
        seen[self.s_work[spans]] = True
        # Choosing a kind of record lists every entry of it, with a location or none (a lot mostly names no place).
        unsourced = replace(f, source=())
        listed = seen | self._unplaced(unsourced, self._entry_mask(unsourced), any_kind=True)
        for name, bit in self.source_bits.items():
            out["source"][name] = int(np.count_nonzero(listed & ((self.bits & bit) != 0)))
        # Each kind of difference, and "any", once the checked differences are loaded: the works the list would hold.
        out["differs"] = {}
        if self.differ_mask is not None:
            undiffered = replace(f, differ=False, differs="")
            spans = located(undiffered) & allowed[self.s_code]
            seen = np.zeros(self.n, dtype=bool)
            seen[self.s_work[spans]] = True
            seen |= self._unplaced(undiffered, self._entry_mask(undiffered))
            out["differs"]["any"] = int(np.count_nonzero(seen & self.differ_mask))
            for check, mask in self.differ_masks.items():
                out["differs"][check] = int(np.count_nonzero(seen & mask))
        # With an image: the works and records the list would hold once only those with an image are asked for.
        unpictured = replace(f, pic=False)
        spans = located(unpictured) & allowed[self.s_code]
        seen = np.zeros(self.n, dtype=bool)
        seen[self.s_work[spans]] = True
        seen |= self._unplaced(unpictured, self._entry_mask(unpictured))
        out["picture"] = {"yes": int(np.count_nonzero(seen & self.has_picture))}
        spans = located(replace(f, kind=())) & allowed[self.s_code]
        kinds = self.place_kind[self.s_place[spans]] if spans.any() else np.array([], dtype=object)
        works = self.s_work[spans]
        for name in self.kinds:
            out["kind"][name] = int(np.unique(works[kinds == name]).size) if len(works) else 0
        return out

    def answer(self, f: Filter, sort: str, descending: bool, offset: int, limit: int, box: Optional[tuple[float, float, float, float]] = None) -> dict[str, Any]:
        if sort not in SORTS:
            raise ValueError(f"No such column to sort by: {sort}.")
        counts, chosen, located, missing = self._resolve(f)
        holders = self.holders(f, chosen)
        # Years chosen: a step with no year cannot be in them. How many works that leaves out is said, never dropped in silence:
        # the works those steps would list under the other filters that the result does not hold.
        no_year = overtaken = 0
        if f.y0 is not None or f.y1 is not None:
            allowed = np.zeros(6, dtype=bool)
            allowed[[HOW_CODE[h] for h in f.how] if f.how else [0, 1, 2, NO_YEAR, OVERTAKEN]] = True
            left = self._span_mask(replace(f, y0=None, y1=None), self.first_year, self.now, self._entry_mask(f)) & allowed[self.s_code] & ~chosen[self.s_work]
            if f.place:
                left &= self.s_place == self.place_at.get(f.place, -1)
            no_year = int(np.unique(self.s_work[left & (self.s_code == NO_YEAR)]).size)
            overtaken = int(np.unique(self.s_work[left & (self.s_code == OVERTAKEN)]).size)
        # Of the result, the works in the chosen years only by the year rule, said under the years.
        by_rule = int(np.count_nonzero(self._by_rule(f, chosen)))
        # The holder chosen, by its name, and how many works a record says it holds now with no other filter.
        held_at = self._held_at(f.held) if f.held else None
        held = None if held_at is None else {"id": self.all_places[held_at]["id"], "name": self.all_places[held_at]["name"],
                                             "works": int(np.count_nonzero(self.held_now & (self.last_place == held_at)))}
        if box is not None:
            # The list follows the map; the totals stay those of the whole filtered result.
            w, s, e, n = box
            inside = (self.place_lon >= w) & (self.place_lon <= e) & (self.place_lat >= s) & (self.place_lat <= n)
            chosen = np.zeros(self.n, dtype=bool)
            chosen[self.s_work[counts["_placed"] & inside[self.s_place]]] = True
        hit = self._ordered(f, chosen, sort, descending)
        selected = next(({"id": p["id"], "name": p["name"]} for p in self.all_places if p["id"] == f.place), None) if f.place else None
        places = self.place_rows(counts)
        page = hit[offset:offset + limit]
        items = self._with_differs(f, self._with_places(f, page, self._with_matches(f.q, self.rows(page, refs=True))))
        # A search says which entries state the number searched exactly: they come first (``_ordered``).
        exact = self._exact(f.q)
        for e, item in zip(page, items):
            item["exact"] = bool(exact[e])
        return {"now": self.now, "first_year": self.first_year, "located": located, "no_place": missing, "places": places, "place_count": 1 if f.place and located else 0 if f.place else len(places), "selected": selected, "facets": self.facets(f), "holders": holders,
                "held": held, "no_year": no_year, "overtaken": overtaken, "by_rule": by_rule, "exact": int(np.count_nonzero(exact[hit])),
                "works_only": int(np.count_nonzero(hit < self.base)), "loose_records": int(np.count_nonzero(hit >= self.base)), "records_by_kind": self.records_by_kind(hit),
                "works": {"total": int(len(hit)), "offset": offset, "limit": limit, "items": items}}

    def _differences(self, f: Filter, records: list[str]) -> list[dict[str, str]]:
        """A work's checked differences, each in the finding's own sentence, only the chosen kind's when one is chosen."""
        if self.differences_of is None:
            raise ValueError("The checked differences are not loaded on this server.")
        return [d for d in self.differences_of(records) if not f.differs or d["check"] == f.differs]

    def _with_differs(self, f: Filter, items: list[dict[str, Any]], most: int = 3) -> list[dict[str, Any]]:
        """Under a filter by difference, each listed work says what differs: up to ``most`` findings in their own
        sentences, and how many more there are."""
        if not (f.differ or f.differs):
            return items
        for item in items:
            found = self._differences(f, item["records"])
            item["differs"] = [{"check": d["check"], "text": d["text"]} for d in found[:most]]
            item["differs_more"] = max(0, len(found) - most)
        return items

    def _with_places(self, f: Filter, entries: Iterable[int], items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Under a filter by place (one named place, or kinds of place), each listed work says why it is listed: the
        place that matched, the record that places the work there and that record's own words. Nothing is inferred:
        a step with no date says so, and a date is given only in the record's words."""
        if not (f.place or f.kind):
            return items
        years = f.y0 is not None or f.y1 is not None
        y0 = self.first_year if f.y0 is None else f.y0
        y1 = self.now if f.y1 is None else f.y1
        picked = []
        for e, item in zip(entries, items):
            item["placed"] = None
            if e >= self.base:
                continue
            steps = [s for s in self.works[int(e)].trail if s.holds and not s.listed and (s.place == f.place if f.place else self.place_kinds.get(s.place) in f.kind)]
            # With years chosen, the step that puts the work at the place in those years, where one has years there.
            # A step the record dates comes before one the year rule dates, so a row says "rule" only when every such step is the rule's.
            within = sorted((s for s in steps if years and s.y0 is not None and s.y0 <= y1 and (s.y0 if s.y1 is None else s.y1) >= y0), key=lambda s: s.how in RULE_HOW)
            hit = (within or steps or [None])[0]
            if hit is not None:
                picked.append((item, hit))
        words = self.step_words([(s.rid, s.step) for _, s in picked]) if self.step_words is not None else {}
        for item, s in picked:
            row = words.get((s.rid, s.step), {})
            item["placed"] = {"place_id": s.place, "place": self.place_names.get(s.place, s.place), "record": s.rid, "field": s.field, "layer": s.layer, "words": row.get("words"),
                              "date_words": row.get("date_words"), "undated": s.y0 is None and not row.get("date_words")}
            if years:
                # Whether the step's years in the filter are the record's own or the year rule's: "by" a later date the
                # record gives, or the years the place worked. The rule's years go with it, so the row can say so.
                rule = s.how if s.how in RULE_HOW else None
                item["placed"].update({"years_from": "rule" if rule else "record", "rule": rule, "rule_from": s.y0 if rule else None, "rule_to": s.y1 if rule else None})
        return items

    def _with_matches(self, q: str, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """For a search, each listed entry says why it is listed: which record, the field of that record the match is in,
        in the record's own label, and the record's words there. A record that states the number searched says that
        number with its kind ("MNR number", "Munich number"); a number named by its kind is looked for in no text."""
        if not q.strip():
            return items
        ids = [r for item in items for r in item["records"]]
        wanted = W.parse_query(q)
        numbers = self.records.matched_numbers(wanted, ids) if wanted["value"] is not None else {}
        words = {} if wanted["kind"] else self.records.matched_words(q, [r for r in ids if r not in numbers])
        for item in items:
            rid = next((r for r in item["records"] if r in numbers), None) or next((r for r in item["records"] if r in words), None)
            item["matched"] = {"record": rid, **(numbers.get(rid) or words[rid])} if rid else None
        return items

    def view(self, f: Filter, box: Optional[tuple[float, float, float, float]]) -> dict[str, Any]:
        """What the map shows, for the strip and the layer switches: works at the places in ``box``, per decade (the dates ignored, as the strip chooses the dates) and per kind of record (the dates applied)."""
        y0, y1 = self._validate(f)
        allowed = np.zeros(6, dtype=bool)
        allowed[[HOW_CODE[h] for h in f.how] if f.how else [0, 1, 2, NO_YEAR, OVERTAKEN]] = True
        entries = self._entry_mask(f)
        whole = self._span_mask(replace(f, y0=None, y1=None), self.first_year, self.now, entries) & allowed[self.s_code]
        if f.place:
            whole &= self.s_place == self.place_at.get(f.place, -1)
        if not (f.y0 is None and f.y1 is None):
            whole &= self.s_code < NO_YEAR
        if box is not None:
            w, s, e, n = box
            inside = (self.place_lon >= w) & (self.place_lon <= e) & (self.place_lat >= s) & (self.place_lat <= n)
            whole &= inside[self.s_place]
        work, start, stop = self.s_work[whole], self.s_start[whole], self.s_stop[whole]
        # A step with no year is in no bar of the strip. It counts in the total only while no years are chosen.
        no_year = self.s_code[whole] >= NO_YEAR
        any_year = f.y0 is None and f.y1 is None
        seen = np.zeros(self.n, dtype=bool)
        def tally(spans: np.ndarray) -> tuple[int, dict[str, int]]:
            seen[:] = False
            seen[work[spans]] = True
            return int(np.count_nonzero(seen)), {name: int(np.count_nonzero(seen & ((self.bits & bit) != 0))) for name, bit in self.source_bits.items()}
        bins = []
        span = self.now - self.first_year + 1
        width = next((w for w in BIN_WIDTHS if span / w <= MOST_BINS), BIN_WIDTHS[-1])
        for at in range(self.first_year - self.first_year % width, self.now + 1, width):
            last = min(at + width - 1, self.now)
            total, by = tally((start <= last) & (stop > at) & ~no_year)
            bins.append({"start": max(at, self.first_year), "end": last, "total": total, "counts": {k: v for k, v in by.items() if v}})
        dated, _ = tally((start <= y1) & (stop > y0) & ~no_year)
        undated, _ = tally(no_year) if any_year else (0, {})
        total, by = tally(((start <= y1) & (stop > y0) & ~no_year) | (no_year if any_year else False))
        return {"timeline": {"width": width, "bins": bins, "dated": dated, "undated": undated}, "counts": by, "works": total, "places": int(np.unique(self.s_place[whole]).size)}

    def find_works(self, q: str, limit: int) -> list[dict[str, Any]]:
        """Quick matches: the best few works for words or a number."""
        entries, scores = self._search(q)
        return self.rows(entries[np.argsort(scores, kind="stable")[:limit]])

    def csv_works(self, f: Filter, sort: str, descending: bool) -> Iterator[str]:
        if sort not in SORTS:
            raise ValueError(f"No such column to sort by: {sort}.")
        _, chosen, _, _ = self._resolve(f)
        hit = self._ordered(f, chosen, sort, descending)
        # Every file says why each row is in it, in the row's own words: the match of a search, the place of a place
        # filter, whether the chosen years are the record's or the year rule's, the differences of a difference filter.
        header = ["title", "artist", "name_in_archive_catalogue", "first_year_as_read", "last_year_as_read", "last_place", "source", "work_id", "record_ids", "page", "munich_number"]
        if f.q.strip():
            header += ["matched_in", "matched_words"]
        if f.place or f.kind:
            header += ["placed_at", "placed_words", "placed_date_as_written"]
        if f.y0 is not None or f.y1 is not None:
            header += ["years_from"]
        if f.differ or f.differs:
            header += ["differences"]
        return self._csv(header, self._work_lines(f, hit, self._by_rule(f, chosen)))

    def _work_lines(self, f: Filter, hit: np.ndarray, by_rule: np.ndarray) -> Iterator[list[Any]]:
        """The rows of the file, with the columns ``csv_works`` adds for the filter, in its order."""
        years = f.y0 is not None or f.y1 is not None
        for at in range(0, len(hit), CSV_BATCH):
            entries = hit[at:at + CSV_BATCH]
            rows = self.rows(entries)
            munich = self.records.numbers_of([rid for r in rows for rid in r["records"]], "munich")
            if f.q.strip():
                self._with_matches(f.q, rows)
            if f.place or f.kind:
                self._with_places(f, entries, rows)
            for e, r in zip(entries, rows):
                line = [r["title"], r["artist"] or "", r["catalogue_name"] or "", "" if r["first"] is None else r["first"], "now" if r["held_now"] else ("" if r["last"] is None else r["last"]),
                        r["place"] or "", "; ".join(r["source"]), r["id"], " ".join(r["records"]), "/provenance/work/" + urllib.parse.quote(r["id"], safe=":/"),
                        "; ".join(dict.fromkeys(n for rid in r["records"] for n in munich.get(rid, ())))]
                if f.q.strip():
                    m = r.get("matched") or {}
                    line += [", ".join(x for x in (m.get("kind_label"), m.get("where")) if x), plain_words(m.get("snippet") or "")]
                if f.place or f.kind:
                    p = r.get("placed") or {}
                    line += [p.get("place") or "", p.get("words") or "", p.get("date_words") or ""]
                if years:
                    # Under a filter by place, from the step the row names (``_with_places``), so the file and the row agree.
                    placed = r.get("placed")
                    line.append(placed["years_from"] if placed and "years_from" in placed else "rule" if by_rule[e] else "record")
                if f.differ or f.differs:
                    line.append(" | ".join(d["text"] for d in self._differences(f, r["records"])))
                yield line

    def csv_places(self, f: Filter) -> Iterator[str]:
        counts, _, _, _ = self._resolve(f)
        rows = self.place_rows(counts)
        return self._csv(["place", "country", "kind", "works", "place_id"], ([r["name"], r["country"], r["kind"], r["works"], r["id"]] for r in rows if not f.place or r["id"] == f.place))

    @staticmethod
    def _csv(header: list[str], rows: Iterable[list[Any]]) -> Iterator[str]:
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(header)
        yield buffer.getvalue()
        for row in rows:
            buffer.seek(0)
            buffer.truncate()
            writer.writerow([csv_safe(v) for v in row])
            yield buffer.getvalue()


def box_of(text: str) -> Optional[tuple[float, float, float, float]]:
    """A map view from the address, "west,south,east,north"; none when it is empty."""
    if not text.strip():
        return None
    try:
        w, s, e, n = (float(v) for v in text.split(","))
    except ValueError as error:
        raise ValueError("A map view is west,south,east,north.") from error
    return w, s, e, n


def tokens(text: str) -> tuple[str, ...]:
    """A comma-separated address value as its items."""
    return tuple(v for v in re.split(r"\s*,\s*", text.strip()) if v)
