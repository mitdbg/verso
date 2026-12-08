"""The provenance map: where records say things are and were.

``places.sqlite`` in the findings folder, made by ``deployment/provenance/export_places.py``, is opened
read-only and never written. With no file the routes answer 404 and the page says so.

A row in it is a statement in a source, not a fact about ownership or about where a work was: the
place as written, the source's words and how it was read. This module counts those rows and puts
one record's rows in order. It draws a line between two stops only where the record leaves nothing
between them. It never says two records are one object: where the export read two together, it
says why, and that is a reason to look.
"""
from __future__ import annotations

import functools
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable

from . import workbench as W

SCHEMA = "1"
PAGE = 30
MAX_PAGE = 100
#: Two stops this many years apart or more leave a gap.
GAP_YEARS = 2
STOP_COLUMNS = ("id", "record_id", "step", "layer", "status", "place_id", "written", "words", "field", "how", "reason", "lang",
                "y0", "y1", "date_words", "date_how", "stated_from", "stated_to", "country", "together")
#: Why no line joins two stops, in words the page shows.
BREAK_WORDS = {"gap": "No stop in these records for these years.",
               "overlap": "The dates of these two stops overlap, so nothing says which came first.",
               "together": "One step names both places at once, so nothing says a work moved between them.",
               "between": "A step between these two names no place, so nothing joins them.",
               "undated": "One of these stops has no date of its own, so nothing joins them.",
               "unplaced": "A place between these two could not be placed, so nothing joins them."}
CARD = "card:"
#: A statement with no date of its own. One dated only by the years its place worked is one of these.
NO_DATE = "(y0 is null or date_how = 'place')"


class PlacesError(RuntimeError):
    """The file is there and cannot be used."""


class PlaceStore:
    """The read-only places file, beside the records it speaks of. One connection per thread."""

    def __init__(self, path: Path, records: W.RecordStore):
        self.path = path
        self.records = records
        self._local = threading.local()
        self._meta: dict[str, Any] | None = None
        self._cached = functools.lru_cache(maxsize=512)(self._places)

    def available(self) -> bool:
        return self.path.is_file()

    def db(self) -> sqlite3.Connection:
        found = getattr(self._local, "db", None)
        if found is None:
            try:
                found = sqlite3.connect(f"file:{self.path}?mode=ro&immutable=1", uri=True, check_same_thread=False)
                found.row_factory = sqlite3.Row
                found.execute("select 1 from meta limit 1").fetchone()
            except sqlite3.Error as error:
                raise PlacesError(f"the places file could not be read: {type(error).__name__}") from error
            self._local.db = found
        return found

    def meta(self) -> dict[str, Any]:
        if self._meta is None:
            values = {r["key"]: r["value"] for r in self.db().execute("select key, value from meta")}
            if values.get("schema") != SCHEMA:
                raise PlacesError(f"the places file has schema {values.get('schema')!r}, not {SCHEMA}")
            self._meta = {"generation": values["generation"], "exported_at": values["exported_at"], "now": int(values["now"]), "counts": json.loads(values["counts"]),
                          "layers": json.loads(values["layers"]), "how": json.loads(values["how"]), "measured": json.loads(values["measured"])}
        return self._meta

    @staticmethod
    def _window(start: int | None, end: int | None, undated: bool) -> tuple[str, list[Any]]:
        """Which statements a time setting keeps. A statement counts when its years touch the window."""
        if start is None and end is None:
            return ("", []) if undated else (f" and not {NO_DATE}", [])
        parts, args = [], []
        if start is not None:
            parts.append("y1 >= ?")
            args.append(start)
        if end is not None:
            parts.append("y0 <= ?")
            args.append(end)
        dated = " and ".join(parts)
        return f" and ((not {NO_DATE} and {dated}){f' or {NO_DATE}' if undated else ''})", args

    def places(self, layers: Iterable[str], start: int | None, end: int | None, undated: bool) -> dict[str, Any]:
        return self._cached(tuple(sorted(set(layers))), start, end, undated)

    def _places(self, layers: tuple[str, ...], start: int | None, end: int | None, undated: bool) -> dict[str, Any]:
        known = self.meta()["layers"]
        unknown = [x for x in layers if x not in known]
        if unknown:
            raise ValueError(f"Unknown layer {unknown[0]!r}.")
        db = self.db()
        marks = ",".join("?" * len(layers))
        window, args = self._window(start, end, undated)
        kept: dict[str, dict[str, Any]] = {}
        shown = 0
        if layers:
            for row in db.execute(f"""select place_id, layer, count(*) statements, count(distinct record_id) n from stops
                                      where status='placed' and layer in ({marks}){window} group by 1, 2""", (*layers, *args)):
                entry = kept.setdefault(row["place_id"], {"id": row["place_id"], "counts": {}, "total": 0})
                entry["counts"][row["layer"]] = row["n"]
                shown += row["statements"]
            for row in db.execute(f"""select place_id, count(distinct record_id) n from stops
                                      where status='placed' and layer in ({marks}){window} group by 1""", (*layers, *args)):
                kept[row["place_id"]]["total"] = row["n"]
        names = {r["id"]: r for r in db.execute("select id, name, lat, lon, kind, country from places")}
        rows = []
        for entry in kept.values():
            p = names[entry["id"]]
            rows.append({**entry, "name": p["name"], "lat": p["lat"], "lon": p["lon"], "kind": p["kind"], "country": p["country"]})
        rows.sort(key=lambda r: (-r["total"], r["name"]))
        total = db.execute(f"select count(*) n from stops where status='placed' and layer in ({marks})", layers).fetchone()["n"] if layers else 0
        undated_n = db.execute(f"select count(*) n from stops where status='placed' and {NO_DATE} and layer in ({marks})", layers).fetchone()["n"] if layers else 0
        return {"places": rows, "shown": shown, "total": total, "undated": undated_n, "hidden": total - shown}

    def years(self) -> dict[str, Any]:
        """Statements with a date of their own, per year and layer, for the time control. A "held now" row, a depot's "by"
        row and a row shown only for the years its place worked would bury the rest, so they are left out."""
        rows = self.db().execute("select stated_from year, layer, count(*) n from stops where status='placed' and stated_from is not null and date_how not in ('now', 'place') group by 1, 2 order by 1")
        out: dict[int, dict[str, int]] = {}
        for r in rows:
            out.setdefault(r["year"], {})[r["layer"]] = r["n"]
        return {"years": [{"year": y, "counts": c} for y, c in sorted(out.items())], "meta": self.meta()}

    def unresolved(self, limit: int) -> dict[str, Any]:
        rows = [dict(r) for r in self.db().execute("select written, layer, status, reason, n from unresolved order by n desc limit ?", (limit,))]
        return {"rows": rows, "meta": self.meta()}

    def _row(self, row: sqlite3.Row) -> dict[str, Any]:
        return {k: row[k] for k in STOP_COLUMNS}

    def place(self, place_id: str, layers: Iterable[str], start: int | None, end: int | None, undated: bool, offset: int, limit: int) -> dict[str, Any] | None:
        db = self.db()
        place = db.execute("select * from places where id = ?", (place_id,)).fetchone()
        if place is None:
            return None
        wanted = tuple(sorted(set(layers)))
        marks = ",".join("?" * len(wanted))
        window, args = self._window(start, end, undated)
        where = f"place_id = ? and status='placed' and layer in ({marks}){window}"
        params = (place_id, *wanted, *args)
        total = db.execute(f"select count(distinct record_id) n from stops where {where}", params).fetchone()["n"] if wanted else 0
        ids = [r["record_id"] for r in db.execute(f"select record_id, min(id) first from stops where {where} group by record_id order by first limit ? offset ?", (*params, limit, offset))] if wanted else []
        by_record: dict[str, list[dict[str, Any]]] = {}
        if ids:
            for row in db.execute(f"select * from stops where {where} and record_id in ({','.join('?' * len(ids))}) order by record_id, step", (*params, *ids)):
                by_record.setdefault(row["record_id"], []).append(self._row(row))
        titles = self.records.titles(ids)
        written = [dict(r) for r in db.execute(f"select written, count(*) n from stops where {where} group by written order by n desc limit 12", params)] if wanted else []
        rows = []
        for rid in ids:
            head = titles.get(rid)
            if head is None:
                raise PlacesError(f"a stop names a record that is not in the records file: {rid}")
            rows.append({**head, "statements": by_record[rid], "marks": self.marks(rid), "route": self.has_route(rid)})
        return {"place": dict(place), "total": total, "offset": offset, "limit": limit, "rows": rows, "written": written, "meta": self.meta()}

    def step_words(self, steps: list[tuple[str, int]]) -> dict[tuple[str, int], dict[str, Any]]:
        """The record's own words for each (record, step): the sentence or field that names the place, and its date as written."""
        out: dict[tuple[str, int], dict[str, Any]] = {}
        wanted = set(steps)
        for rid in sorted({r for r, _ in wanted}):
            for row in self.db().execute("select record_id, step, words, date_words from stops where record_id = ?", (rid,)):
                if (row[0], row[1]) in wanted:
                    out[(row[0], row[1])] = {"words": row[2], "date_words": row[3]}
        return out

    def has_route(self, rid: str) -> bool:
        n = self.db().execute("select count(distinct place_id) n from stops where record_id = ? and status='placed'", (rid,)).fetchone()["n"]
        return n > 1 or self.db().execute("select 1 from joins where a = ? or b = ? limit 1", (rid, rid)).fetchone() is not None

    def marks(self, rid: str) -> list[str]:
        """A record's persecuted marks, as its record page shows them. They come first wherever the record's words do."""
        body = self.records.body(rid) or {}
        return list(dict.fromkeys(f"{m['name']}: {m['mark']}" for c in body.get("checks", []) for m in c.get("mentions", []) if m.get("persecuted") and m.get("mark")))

    def _links(self, at: str) -> list[tuple[str, sqlite3.Row]]:
        return [(row["b"] if row["a"] == at else row["a"], row) for row in self.db().execute("select a, b, kind, why from joins where a = ? or b = ?", (at, at))]

    def _group(self, rid: str) -> dict[str, dict[str, Any]]:
        """The records read together with this one, each with why. The group is the same from any member: a notice,
        its cards, and their twin cards. It never runs on through a second notice. A card two notices reach joins neither."""
        twins = {rid: None}
        if rid.startswith(CARD):
            twins |= {other: row for other, row in self._links(rid) if row["kind"] == "twin"}
        notices = {other: row for card in twins for other, row in self._links(card) if row["kind"] == "link" and other != rid}
        anchor = rid if not rid.startswith(CARD) else next(iter(notices)) if len(notices) == 1 else None
        found: dict[str, dict[str, Any]] = {}
        if anchor is None:
            return {other: {"why": row["why"], "twin": True} for other, row in twins.items() if row is not None}
        for card, row in self._links(anchor):
            if row["kind"] != "link":
                continue
            found[card] = {"why": row["why"], "twin": False}
            for other, pair in self._links(card):
                if pair["kind"] == "twin":
                    found[other] = {"why": pair["why"], "twin": True}
        if anchor != rid:
            found[anchor] = {"why": notices[anchor]["why"], "twin": False}
        found.pop(rid, None)
        return found

    def _repeats(self, ids: Iterable[str]) -> set[str]:
        """Of two cards with one number one is drawn: their dates can disagree, and drawing both would mix up the order.
        The one with more placed stops is kept, then the lower id, so the choice does not depend on which was opened."""
        wanted = set(ids)
        dropped: set[str] = set()
        for rid in sorted(wanted):
            for other, row in self._links(rid):
                if row["kind"] == "twin" and other in wanted:
                    keep = min((rid, other), key=lambda r: (-self.db().execute("select count(*) n from stops where record_id = ? and status='placed'", (r,)).fetchone()["n"], r))
                    dropped.add(rid if keep == other else other)
        return dropped

    def route(self, rid: str, leave_out: Iterable[str] = ()) -> dict[str, Any] | None:
        """One record's stops in date order, with the records read with it, and what joins each stop to the next."""
        head = self.records.titles([rid]).get(rid)
        if head is None:
            return None
        joined = self._group(rid)
        repeats = self._repeats({rid, *joined})
        skipped = set(leave_out)
        titles = self.records.titles(joined)
        with_it = [{**titles[j], "why": about["why"], "twin": about["twin"], "repeats": j in repeats, "drawn": j not in skipped and j not in repeats} for j, about in joined.items() if j in titles]
        # The order of records is fixed by the records, not by which one was opened, so a route reads the same from each.
        ids = sorted({r for r in {rid, *joined} if r not in repeats and r not in skipped}, key=record_rank)
        db = self.db()
        rows: list[dict[str, Any]] = []
        for rank, record in enumerate(ids):
            rows += order_keys([self._row(r) for r in db.execute("select * from stops where record_id = ? order by step", (record,))], rank, self.meta()["now"])
        rows.sort(key=lambda r: r["_key"])
        stops = number(self._places_of(rows), rows)
        # A mark stays whatever a reader takes off the route.
        return {"record": head, "joined": with_it, "stops": stops, "segments": segments(stops), "repeated": rid in repeats, "marks": list(dict.fromkeys(m for i in sorted({rid, *joined}) for m in self.marks(i))),
                "counted": {"stops": len(stops), "placed": sum(1 for s in stops if s["status"] == "placed"), "not_placed": sum(1 for s in stops if s["status"] in ("unresolved", "broad"))},
                "words": BREAK_WORDS, "meta": self.meta()}

    def _places_of(self, rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        ids = {r["place_id"] for r in rows if r["place_id"]}
        if not ids:
            return {}
        return {r["id"]: dict(r) for r in self.db().execute(f"select id, name, lat, lon, kind, country from places where id in ({','.join('?' * len(ids))})", tuple(ids))}


def record_rank(rid: str) -> tuple[int, str]:
    """Notices first, then museums, then cards: a card's arrival follows the notice's history in a tie."""
    return ({"notice": 0, "museum": 1, "card": 2}.get(rid.split(":", 1)[0], 3), rid)


def order_keys(rows: list[dict[str, Any]], rank: int, now: int) -> list[dict[str, Any]]:
    """Each row's place in date order. A row with no date stays after the row its record puts before it."""
    last = -9999
    out = []
    for row in rows:
        if row["date_how"] == "now":
            year = now
        elif row["date_how"] == "by":
            year = row["stated_to"]      # "by 1945": it comes before what happened in 1945
        else:
            year = row["stated_from"] if row["stated_from"] is not None else row["y0"] if row["y0"] is not None else None
        if year is None:
            year = last
        last = year
        # In one year a stop "by" that year comes first, and one dated only by the place's working years comes last.
        phase = {"by": 0, "place": 2}.get(row["date_how"] or "", 1)
        out.append({**row, "_key": (1 if row["date_how"] == "now" else 0, year, phase, rank, row["step"])})
    return out


def number(places: dict[str, dict[str, Any]], rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Number the stops. Rows at one place in a row share a number, and two records' same statement is one row."""
    out: list[dict[str, Any]] = []
    n = 0
    at: str | None = None
    for row in rows:
        row = {k: v for k, v in row.items() if k != "_key"}
        previous = out[-1] if out else None
        if previous and row["status"] == "placed" and previous["status"] == "placed" and row["place_id"] == previous["place_id"] \
                and (row["y0"], row["y1"], row["layer"]) == (previous["y0"], previous["y1"], previous["layer"]) and row["words"] == previous["words"]:
            continue
        if row["status"] == "placed":
            if row["place_id"] != at:
                n += 1
                at = row["place_id"]
            row["n"] = n
            row["place"] = places.get(row["place_id"])
        else:
            row["n"] = None
            row["place"] = None
        out.append(row)
    return out




def segments(stops: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What joins each numbered stop to the next. ``line`` only where nothing stands between them: both dated,
    in order, under two years apart, and no step without a place between them. Rows at one place in a row count as
    one stop, which lasts until the latest date among them."""
    groups: list[dict[str, Any]] = []
    between: list[dict[str, Any]] = []
    for stop in stops:
        if stop["status"] != "placed":
            if groups:
                between.append(stop)
        elif groups and stop["place_id"] == groups[-1]["rows"][0]["place_id"]:
            groups[-1]["rows"].append(stop)
            between = []
        else:
            groups.append({"rows": [stop], "before": between})
            between = []
    return [segment(a, b) for a, b in zip(groups, groups[1:])]


def segment(one: dict[str, Any], next_one: dict[str, Any]) -> dict[str, Any]:
    a, b, between = one["rows"][0], next_one["rows"][0], next_one["before"]
    left = max((r["stated_to"] for r in one["rows"] if r["stated_to"] is not None), default=None)
    right = b["stated_from"]
    arrives = right if right is not None else b["stated_to"]      # "by 1945" says only when the stop had begun
    made = {"from": a["n"], "to": b["n"], "from_place": a["place_id"], "to_place": b["place_id"], "from_year": left, "to_year": arrives}
    if left is not None and arrives is not None:
        if arrives < left:
            return {**made, "kind": "overlap"}
        if right is None or arrives - left >= GAP_YEARS:
            return {**made, "kind": "gap", "years": arrives - left}
    if any(s["status"] == "unresolved" for s in between):
        return {**made, "kind": "unplaced"}
    # A step that names only a country holds the line only when the next stop lies in that country.
    country = (b.get("place") or {}).get("country")
    if any(s["status"] == "none" or (s["status"] == "broad" and (not s.get("country") or s["country"] != country)) for s in between):
        return {**made, "kind": "between"}
    if left is None or right is None:
        return {**made, "kind": "undated"}
    if b.get("together"):
        return {**made, "kind": "together"}
    # Two records dated to one year say nothing of the order within it, and a record's own order is not reversed.
    if left == arrives and not {r.get("record_id") for r in one["rows"]} & {r.get("record_id") for r in next_one["rows"]}:
        return {**made, "kind": "overlap"}
    if any(x.get("record_id") == y.get("record_id") and y.get("step", 0) < x.get("step", 0) for x in one["rows"] for y in next_one["rows"]):
        return {**made, "kind": "overlap"}
    return {**made, "kind": "line"}
