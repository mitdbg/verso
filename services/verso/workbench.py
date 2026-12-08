"""The provenance workbench: find, read and compare records, and keep a shortlist.

Two stores, both outside the graph:

- ``records.sqlite`` in the findings folder (``ATLAS_FINDINGS_DIR``), made by
  ``deployment/provenance/export_records.py``. Opened read-only and never written.
- ``notes.jsonl`` in ``ATLAS_PROVENANCE_NOTES_DIR``, the working shortlist. One line per change,
  only appended to, the way ``labelling.py`` keeps labels. With no folder named nothing can be saved,
  and the page says so.

This module marks where records differ as written. It never says which is right, and it never
says two records are one object: a shared number is a reason to look.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "1"
MAX_COMPARE = 6
MAX_NOTE = 4000
MAX_ITEMS = 2000
MAX_NOTES_BYTES = 8_000_000
GROUP_LIMIT = 40
NUMBER_LIMIT = 100
CLOSE_CM = 2.0
NOTES_FILE = "notes.jsonl"
#: The line after a write that was cut off, so the broken line is known for what it is.
CUT_LINE = b'{"op":"cut"}'

NUMBER_NAMES = {"jdp_database": "Jeu de Paume database number", "munich": "Munich number", "mnr": "MNR number", "jdp": "Jeu de Paume number", "linz": "Linz number", "wikidata": "Wikidata item",
                "inventory": "Inventory number", "naid": "National Archives identifier", "ledger": "Ledger entry", "depot": "Depot number",
                "card": "Card number", "other": "Other number", "goupil": "Goupil record number"}


def number_name(kind: str) -> str:
    """A kind of number in words. A kind the export holds and this list does not name is its own word, capitalised,
    with " number" ("stock" -> "Stock number"), never an error."""
    return NUMBER_NAMES.get(kind) or f"{kind[:1].upper()}{kind[1:].replace('_', ' ')} number"
HOW_WORDS = {"stated": "stated by the source", "extracted": "read from the notice's text", "machine": "in the National Archives' machine reading",
             "link": "from a confirmed link"}
#: Query words that name a kind of number.
NUMBER_WORDS = {"munich": "munich", "mun": "munich", "m": "munich", "mü": "munich", "mue": "munich", "münchen": "munich", "ccp": "munich", "mnr": "mnr", "jdp": "jdp", "linz": "linz", "l": "linz",
                "naid": "naid", "nara": "naid", "q": "wikidata", "wikidata": "wikidata", "inv": "inventory", "inventory": "inventory"}
LINKING = ("munich", "mnr", "jdp", "linz", "wikidata")
#: Compare's rows, in order. Each record's export fills the ones it can.
ROWS = (("title", "Title or subject"), ("artist", "Artist or author"), ("former", "Former attribution"), ("size", "Size"), ("material", "Kind or material"),
        ("date", "Date"), ("munich", "Munich number"), ("linz", "Linz number"), ("mnr", "MNR"), ("wikidata", "Wikidata"), ("inventory", "Inventory number"),
        ("depot", "Depot"), ("location", "Held at"), ("marks", "Marks and inscriptions"), ("link", "How it was linked"))
#: Rows of numbers, matched on the number with any sub-number, not on the words after it.
NUMBER_ROWS = ("munich", "linz", "mnr")
STATE_WORDS = {"same": "Same as written", "overlap": "Part the same", "differs": "Differs as written", "one": "One record only", "none": "",
               "close": f"Within {CLOSE_CM:g} cm, either way round", "far": f"More than {CLOSE_CM:g} cm apart"}
SEARCH_COLUMNS = ("title", "people", "numbers", "text")
WHERE_WORDS = {"title": "Title", "people": "Name", "numbers": "Number"}
TEXT_WORDS = {"card": "Machine reading of the card", "notice": "Notice text", "museum": "Ownership history", "wikidata": "Title", "ledger": "Ledger entry", "photo": "Record"}


class RecordsError(RuntimeError):
    """The records file is named but cannot be used."""


class NotesError(RuntimeError):
    """The notes file cannot be used; the message says why."""


@dataclass(frozen=True)
class Settings:
    records: Path
    notes: Path | None = None

    @staticmethod
    def from_env(root: Path, env: dict[str, str] | None = None) -> "Settings":
        src = os.environ if env is None else env
        raw = (src.get("VERSO_NOTES_DIR") or src.get("ATLAS_PROVENANCE_NOTES_DIR") or "").strip()
        return Settings(root / "records.sqlite", Path(raw) if raw else None)


def fold(text: Any) -> str:
    """A value as compare matches it: no case, no accents, no punctuation."""
    plain = unicodedata.normalize("NFKD", str(text))
    return " ".join("".join(c if c.isalnum() else " " for c in plain if not unicodedata.combining(c)).casefold().split())


def leading_number(text: Any) -> str:
    """The number a cell writes, with its sub-number: "769 Aussee 678" -> 769, "1758/2" -> 1758/2, "MNR00234" -> 234."""
    found = re.match(r"\D*?(\d+)(/\d+)?", str(text))
    return found.group(1).lstrip("0") + (found.group(2) or "") if found else fold(text)


def first_word(text: Any) -> str:
    return fold(str(text).split(" ")[0])


def matcher(key: str) -> Any:
    return leading_number if key in NUMBER_ROWS else first_word if key == "wikidata" else fold


def base_of(value: str) -> str:
    return value.split("/")[0]


def row_state(key: str, cells: list[list[str]]) -> str:
    """How the stated values compare, as written."""
    present = [c for c in cells if c]
    if not present:
        return "none"
    if len(present) == 1:
        return "one"
    match = matcher(key)
    sets = [{match(v) for v in cell} for cell in present]
    if all(s == sets[0] for s in sets):
        return "same"
    if set.intersection(*sets):
        return "overlap"
    if key in NUMBER_ROWS and set.intersection(*[{base_of(v) for v in s} for s in sets]):
        return "overlap"     # the same number, one with a sub-number the other does not write
    return "differs"


def near_sizes(a: list[float], b: list[float]) -> bool:
    return (abs(a[0] - b[0]) <= CLOSE_CM and abs(a[1] - b[1]) <= CLOSE_CM) or (abs(a[0] - b[1]) <= CLOSE_CM and abs(a[1] - b[0]) <= CLOSE_CM)


def sizes_state(sizes: list[list[list[float]]]) -> str | None:
    """Whether every pair of sized records is within the stated rule, either way round. None with fewer than two."""
    present = [s for s in sizes if s]
    if len(present) < 2:
        return None
    pairs = ((one, other) for i, one in enumerate(present) for other in present[i + 1:])
    return "close" if all(any(near_sizes(a, b) for a in one for b in other) for one, other in pairs) else "far"


def cell_groups(key: str, cells: list[list[str]], sizes: list[list[list[float]]], state: str) -> list[str | None]:
    """With three records or more, which cells write the same thing: one letter for each value that repeats.
    The letter says only that the cells match as written."""
    present = [i for i, c in enumerate(cells) if c]
    if state not in ("differs", "overlap", "far") or len(present) < 3:
        return [None] * len(cells)
    match = matcher(key)
    found: list[Any] = []
    place: dict[int, int] = {}
    for i in present:
        for at, seen in enumerate(found):
            same = any(near_sizes(a, b) for a in sizes[i] for b in seen) if key == "size" else seen == {match(v) for v in cells[i]}
            if same:
                place[i] = at
                break
        else:
            found.append(sizes[i] if key == "size" else {match(v) for v in cells[i]})
            place[i] = len(found) - 1
    repeats = [at for at in set(place.values()) if list(place.values()).count(at) > 1]
    if not repeats:
        return [None] * len(cells)
    letters = {at: "ABCDEF"[n] for n, at in enumerate(sorted(repeats))}
    return [letters.get(place[i]) if i in place else None for i in range(len(cells))]


def parse_query(q: str) -> dict[str, Any]:
    """What a search names: a kind of number and the number, or a bare number, and the words for text search.

    "Munich 1758", "Mü 4544", "Mü-Nr. 4544", "MNR 234", "MNR00234", "Q66317305", "Linz 2225/996", "167367408", "1943.246".
    """
    text = " ".join(q.split())
    found = re.fullmatch(r"(?i)(q)\s*(\d+)", text)
    if found:
        return {"kind": "wikidata", "value": f"q{found.group(2)}"}
    found = re.fullmatch(r"(?i)(mnr|jdp)[\s.-]*0*(\d+\S*)", text)
    if found:
        return {"kind": found.group(1).lower(), "value": found.group(2).casefold()}
    found = re.fullmatch(r"(?i)([a-zéüäö.]+?)\.?(?:[\s-]*nr\.?|\s+n[o°.]*)?\s+(\S*\d\S*)", text)
    if found and found.group(1).rstrip(".").casefold() in NUMBER_WORDS:
        kind = NUMBER_WORDS[found.group(1).rstrip(".").casefold()]
        return {"kind": kind, "value": found.group(2).casefold()}
    if re.fullmatch(r"\S*\d\S*", text):
        return {"kind": None, "value": text.casefold()}
    return {"kind": None, "value": None}


#: A tag in a record's text ("<em>", "</em>", one cut off at the end), which a snippet never prints.
_MARKUP = re.compile(r"</?[A-Za-z][^<>]*>|<[^<>]*$")


def strip_markup(text: str) -> str:
    return _MARKUP.sub("", text)


def record_noun(label: str) -> str:
    """A kind of record as a row names it: the export's label up to its first comma ("Auction lot, 1930 to 1945" -> "Auction lot")."""
    return label.split(",")[0].strip() or label


def mark_words(text: str, words: set[str]) -> str:
    """The text with each of its words that holds a word searched between \\x02 and \\x03."""
    return " ".join(f"\x02{part}\x03" if words & set(fold(part).split()) else part for part in text.split())


def word_window(text: str, words: set[str], most: int = 24) -> str:
    """Up to ``most`` words of a field around the first word searched, marked, cut with "…"."""
    parts = text.split()
    hits = [i for i, part in enumerate(parts) if words & set(fold(part).split())]
    start = max(0, (hits[0] if hits else 0) - most // 3)
    end = min(len(parts), start + most)
    return ("…" if start else "") + mark_words(" ".join(parts[start:end]), words) + ("…" if end < len(parts) else "")


#: How far a record that names the searched words as a person is moved ahead of the rest. Larger than any text rank,
#: smaller than the place an exactly stated number takes.
NAMED_FIRST = 1000.0


def match_expression(q: str) -> str | None:
    """Each word must appear; the last, unless a number, may be the start of a word."""
    words = re.findall(r"\w+", q, re.UNICODE)
    if not words:
        return None
    quoted = [f'"{w}"' for w in words]
    if not words[-1].isdigit():
        quoted[-1] += "*"
    return " ".join(quoted)


class RecordStore:
    """The read-only records file. One connection per thread."""

    def __init__(self, path: Path):
        self.path = path
        self._local = threading.local()
        self._meta: dict[str, Any] | None = None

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
                raise RecordsError(f"the records file could not be read: {type(error).__name__}") from error
            self._local.db = found
        return found

    def meta(self) -> dict[str, Any]:
        if self._meta is None:
            values = {r["key"]: r["value"] for r in self.db().execute("select key, value from meta")}
            if values.get("schema") != SCHEMA:
                raise RecordsError(f"the records file has schema {values.get('schema')!r}, not {SCHEMA}")
            self._meta = {"generation": values["generation"], "exported_at": values["exported_at"], "lead": values["lead"],
                          "machine_reading": values["machine_reading"], "photo_link_label": values["photo_link_label"],
                          "kinds": json.loads(values["counts"])["kinds"],
                          # A note for a kind of record, under its key "<kind>_note" ("sale_note" for auction sales and their lots).
                          "kind_notes": {k[: -len("_note")]: v for k, v in values.items() if k.endswith("_note") and v}}
        return self._meta

    def row(self, row: sqlite3.Row, match: dict[str, Any] | None = None) -> dict[str, Any]:
        return {"id": row["id"], "kind": row["kind"], "title": row["title"], "artist": row["artist"], "source": json.loads(row["source"]),
                "thumb": json.loads(row["thumb"]) if row["thumb"] else None, "match": match}

    def number_ids(self, wanted: dict[str, Any]) -> set[str]:
        """Every record that states a number, with no limit: the map's filter counts them."""
        if wanted["value"] is None:
            return set()
        values = {wanted["value"], wanted["value"].split("/")[0], wanted["value"].lstrip("0") or wanted["value"]}
        where, args = f"norm in ({','.join('?' * len(values))})", list(values)
        if wanted["kind"]:
            where += " and kind = ?"
            args.append(wanted["kind"])
        return {r[0] for r in self.db().execute(f"select record_id from numbers where {where} and how != 'link'", args)}

    def text_scores(self, expression: str) -> dict[str, float]:
        """Every record that matches, with the search table's rank (lower is better), weighted as the record search weighs it."""
        try:
            scores = {r[0]: r[1] for r in self.db().execute("select record_id, bm25(search, 0, 8, 6, 8, 1) from search where search match ?", (expression,))}
            # A record that names the words as a person (its artist, or a party to a sale) comes before one whose title
            # or text only mentions them: "Rembrandt" lists Rembrandt's works before copies after Rembrandt.
            for (rid,) in self.db().execute("select record_id from search where search match ?", (f"people : ({expression})",)):
                if rid in scores:
                    scores[rid] -= NAMED_FIRST
            return scores
        except sqlite3.OperationalError as error:
            raise RecordsError(f"the search could not be run: {error}") from error

    def matched_words(self, q: str, record_ids: list[str]) -> dict[str, dict[str, str]]:
        """For each of these records that matches the words searched: where the match is, in the record's own label for
        the field ("Seller as stated", "Ownership history") or a number's kind ("Munich number"), the record's kind in
        its own words, and the record's words there, cut with "…", the matched words between \\x02 and \\x03, no markup."""
        expression = match_expression(q)
        if expression is None or not record_ids:
            return {}
        out: dict[str, dict[str, str]] = {}
        try:
            for at in range(0, len(record_ids), 900):
                part = record_ids[at:at + 900]
                rows = self.db().execute(f"""select s.record_id, r.kind, {", ".join(f"snippet(search, {i}, char(2), char(3), '…', 24) s{i}" for i in (1, 2, 3, 4))}
                                             from search s join records r on r.id = s.record_id
                                             where search match ? and s.record_id in ({",".join("?" * len(part))})""", (expression, *part)).fetchall()
                for r in rows:
                    where = next(((c, r[f"s{i}"]) for i, c in enumerate(SEARCH_COLUMNS, 1) if "\x02" in (r[f"s{i}"] or "")), None)
                    if where:
                        out[r["record_id"]] = self._match_in_field(r["record_id"], r["kind"], where[0], where[1])
        except sqlite3.OperationalError as error:
            raise RecordsError(f"the search could not be run: {error}") from error
        return out

    def _match_in_field(self, rid: str, kind: str, column: str, snippet: str) -> dict[str, str]:
        """Which field of the record holds the words the search table marked in ``column``, and its words there. The
        search table joins a record's names and its numbers into one column each; the record's fields keep their labels."""
        body = self.body(rid) or {}
        words = set(fold(" ".join(re.findall("\x02(.*?)\x03", snippet, re.S))).split())
        found = {"where": WHERE_WORDS.get(column) or TEXT_WORDS.get(kind, "Record"), "kind_label": record_noun(body.get("kind_label") or kind), "snippet": snippet}
        if column == "numbers":
            stated = [n for n in self._numbers(rid) if words & set(fold(n["verbatim"]).split())]
            if stated:
                found["where"] = number_name(stated[0]["kind"])
                found["snippet"] = mark_words(stated[0]["verbatim"], words) if len(stated) == 1 else \
                    " · ".join(f"{number_name(n['kind'])} {mark_words(n['verbatim'], words)}" for n in stated)
        elif column != "title" and words:
            for f in body.get("fields") or []:
                value = str(f.get("value") or "")
                if value and words <= set(fold(value).split()):
                    found["where"], found["snippet"] = f["label"], word_window(value, words)
                    break
        found["snippet"] = strip_markup(found["snippet"])
        return found

    def _numbers(self, rid: str) -> list[dict[str, str]]:
        return [{"kind": r[0], "verbatim": r[1]} for r in self.db().execute("select kind, verbatim from numbers where record_id = ? and how != 'link'", (rid,))]

    def matched_numbers(self, wanted: dict[str, Any], record_ids: list[str]) -> dict[str, dict[str, str]]:
        """Of these records, those that state the number searched exactly: the number's kind, the record's kind in its
        own words, and the number as the record writes it, between \\x02 and \\x03."""
        if wanted["value"] is None or not record_ids:
            return {}
        values = {wanted["value"], wanted["value"].split("/")[0], wanted["value"].lstrip("0") or wanted["value"]}
        out: dict[str, dict[str, str]] = {}
        for at in range(0, len(record_ids), 900):
            part = record_ids[at:at + 900]
            where, args = f"n.norm in ({','.join('?' * len(values))}) and n.record_id in ({','.join('?' * len(part))})", [*values, *part]
            if wanted["kind"]:
                where += " and n.kind = ?"
                args.append(wanted["kind"])
            for r in self.db().execute(f"""select n.record_id, n.kind, n.verbatim, r.kind rk from numbers n join records r on r.id = n.record_id
                                           where {where} and n.how != 'link' order by n.record_id, n.rowid""", args).fetchall():
                if r["record_id"] not in out:
                    body = self.body(r["record_id"]) or {}
                    out[r["record_id"]] = {"where": number_name(r["kind"]), "kind_label": record_noun(body.get("kind_label") or r["rk"]),
                                           "snippet": f"\x02{strip_markup(r['verbatim'])}\x03"}
        return out

    def numbers_of(self, record_ids: list[str], kind: str) -> dict[str, list[str]]:
        """The numbers of one kind these records state, as each writes them, in the records file's order."""
        out: dict[str, list[str]] = {}
        for at in range(0, len(record_ids), 900):
            part = record_ids[at:at + 900]
            for rid, verbatim in self.db().execute(f"select record_id, verbatim from numbers where kind = ? and how != 'link' and record_id in ({','.join('?' * len(part))}) order by rowid",
                                                   (kind, *part)):
                out.setdefault(rid, []).append(verbatim)
        return out

    def heads(self, ids: list[str]) -> dict[str, tuple[str, Any]]:
        """Titles and artists of many records, by one query."""
        out: dict[str, tuple[str, Any]] = {}
        for at in range(0, len(ids), 900):
            part = ids[at:at + 900]
            for r in self.db().execute(f"select id, title, artist from records where id in ({','.join('?' * len(part))})", part):
                out[r[0]] = (r[1], r[2])
        return out

    def _number_hits(self, wanted: dict[str, Any], kind: str) -> list[dict[str, Any]]:
        if wanted["value"] is None:
            return []
        values = {wanted["value"], wanted["value"].split("/")[0], wanted["value"].lstrip("0") or wanted["value"]}
        marks = ",".join("?" * len(values))
        where, args = f"n.norm in ({marks})", list(values)
        if wanted["kind"]:
            where += " and n.kind = ?"
            args.append(wanted["kind"])
        if kind:
            where += " and r.kind = ?"
            args.append(kind)
        rows = self.db().execute(f"""select n.kind nk, n.verbatim, n.how, n.sentence, r.* from numbers n join records r on r.id = n.record_id
                                     where {where} and n.how != 'link'
                                     order by case n.kind when 'munich' then 0 when 'mnr' then 1 when 'linz' then 2 when 'wikidata' then 3 else 4 end,
                                              case n.how when 'stated' then 0 when 'extracted' then 1 else 2 end, r.kind, r.id limit ?""", (*args, NUMBER_LIMIT)).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            out.setdefault(r["id"], self.row(r, {"type": "number", "kind": number_name(r["nk"]), "verbatim": r["verbatim"], "how": r["how"], "how_words": HOW_WORDS[r["how"]], "sentence": r["sentence"]}))
        return list(out.values())

    def _text_hits(self, q: str, kind: str, skip: set[str], offset: int, limit: int) -> tuple[int, list[dict[str, Any]], dict[str, int]]:
        expression = match_expression(q)
        if expression is None:
            return 0, [], {}
        db = self.db()
        left_out = (" and s.record_id not in (" + ",".join("?" * len(skip)) + ")") if skip else ""
        try:
            counts = {r["kind"]: r["n"] for r in db.execute(f"""select r.kind, count(*) n from search s join records r on r.id = s.record_id
                                                                where search match ?{left_out} group by r.kind""", (expression, *skip))}
            total = counts.get(kind, 0) if kind else sum(counts.values())
            filtered = " and r.kind = ?" if kind else ""
            rows = db.execute(f"""select r.*, {", ".join(f"snippet(search, {i}, char(2), char(3), '…', 16) s{i}" for i in (1, 2, 3, 4))}
                                  from search s join records r on r.id = s.record_id where search match ?{left_out}{filtered}
                                  order by bm25(search, 0, 8, 6, 8, 1), r.id limit ? offset ?""", (expression, *skip, *((kind,) if kind else ()), limit, offset)).fetchall()
        except sqlite3.OperationalError as error:
            raise RecordsError(f"the search could not be run: {error}") from error
        out = []
        for r in rows:
            where = next(((c, r[f"s{i}"]) for i, c in enumerate(SEARCH_COLUMNS, 1) if "\x02" in (r[f"s{i}"] or "")), None)
            if where:
                out.append(self.row(r, {"type": "text", "where": WHERE_WORDS.get(where[0]) or TEXT_WORDS.get(r["kind"], "Record"), "snippet": where[1]}))
            else:
                out.append(self.row(r, {"type": "text", "where": TEXT_WORDS.get(r["kind"], "Record"), "snippet": ""}))
        return total, out, counts

    def search(self, q: str, *, kind: str, offset: int, limit: int) -> dict[str, Any]:
        wanted = parse_query(q)
        hits = self._number_hits(wanted, kind)
        numbers = hits if offset == 0 else []
        numbers_skip = {r["id"] for r in hits}
        # A number named by kind is answered by the number; its digits in other text are still shown after it.
        text_q = wanted["value"] if wanted["value"] and wanted["kind"] else q
        total, text, counts = self._text_hits(text_q, kind, numbers_skip, offset, limit)
        return {"q": q, "kind": kind, "reads_as": number_name(wanted["kind"]) if wanted["kind"] else None, "numbers": numbers, "text": text, "text_total": total,
                "offset": offset, "limit": limit, "kinds": counts, "meta": self.meta()}

    def body(self, record_id: str) -> dict[str, Any] | None:
        row = self.db().execute("select body from records where id = ?", (record_id,)).fetchone()
        return json.loads(row["body"]) if row else None

    def _links(self, record: dict[str, Any]) -> list[dict[str, Any]]:
        db = self.db()
        groups: list[dict[str, Any]] = []
        seen: set[tuple[str, str, bool]] = set()
        rid = record["id"]
        for n in record["numbers"]:
            if n["kind"] not in LINKING or n["how"] == "link":
                continue
            rows = db.execute("""select n.verbatim, n.how, r.* from numbers n join records r on r.id = n.record_id
                                 where n.kind = ? and n.norm = ? and n.record_id != ? and n.how != 'link'
                                 order by case r.kind when 'card' then 1 when 'notice' then 0 when 'wikidata' then 2 else 3 end, r.id""", (n["kind"], n["norm"], rid)).fetchall()
            for machine in (False, True):
                if (n["kind"], n["norm"], machine) in seen:
                    continue
                part = [r for r in rows if ((r["how"] == "machine" or n["how"] == "machine") == machine)]
                if not part:
                    continue
                seen.add((n["kind"], n["norm"], machine))
                unique = list({r["id"]: r for r in part}.values())
                groups.append({"key": f"{n['kind']}:{n['norm']}:{'m' if machine else 's'}", "kind": n["kind"], "number": n["verbatim"], "total": len(unique), "machine": machine,
                               "title": f"Same {number_name(n['kind'])}: {n['verbatim']}", "note": n.get("sentence"),
                               "own_how": HOW_WORDS[n["how"]], "items": [self.row(r, {"type": "link", "verbatim": r["verbatim"], "how": r["how"], "how_words": HOW_WORDS[r["how"]]}) for r in unique[:GROUP_LIMIT]]})
        confirmed = db.execute("select a, b, kind, label from confirmed where a = ? or b = ?", (rid, rid)).fetchall()
        for kind in sorted({c["kind"] for c in confirmed}):
            ids = [c["b"] if c["a"] == rid else c["a"] for c in confirmed if c["kind"] == kind]
            label = next(c["label"] for c in confirmed if c["kind"] == kind)
            rows = [r for i in ids if (r := db.execute("select * from records where id = ?", (i,)).fetchone())]
            groups.append({"key": f"confirmed:{kind}", "kind": kind, "number": None, "total": len(rows), "machine": False, "note": None, "own_how": None,
                           "title": "Confirmed photo link" if kind == "photo" else "Ledger entry a museum cites", "label": label,
                           "items": [self.row(r, {"type": "link", "verbatim": None, "how": "link", "how_words": label}) for r in rows]})
        return groups

    def findings_of(self, record_id: str) -> list[str]:
        return [r["finding"] for r in self.db().execute("select distinct finding from finding_records where record_id = ?", (record_id,))]

    def record(self, record_id: str) -> dict[str, Any] | None:
        record = self.body(record_id)
        if record is None:
            return None
        return {**record, "links": self._links(record), "findings": self.findings_of(record_id), "meta": self.meta()}

    def records_of_finding(self, finding: str) -> list[str]:
        return [r["record_id"] for r in self.db().execute("select record_id from finding_records where finding = ? order by position", (finding,))]

    def titles(self, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        out = {}
        for rid in ids:
            row = self.db().execute("select * from records where id = ?", (rid,)).fetchone()
            if row:
                out[rid] = self.row(row)
        return out

    def compare(self, ids: list[str]) -> dict[str, Any]:
        bodies = [self.body(i) for i in ids]
        missing = [i for i, b in zip(ids, bodies) if b is None]
        if missing:
            raise KeyError(missing[0])
        records: list[dict[str, Any]] = bodies  # type: ignore[assignment]
        rows = []
        for key, label in ROWS:
            cells = [r["compare"].get(key, []) for r in records]
            state = row_state(key, cells)
            if key == "size" and (near := sizes_state([r["size"] for r in records])):
                state = near
            if state != "none":
                shown = cells
                if key == "size":
                    from .workfile import structured_size      # a museum's structured size, set out in words as the record page does
                    shown = [[words for value in cell for words in structured_size(value)] for cell in cells]
                rows.append({"key": key, "label": label, "cells": shown, "state": state, "state_words": STATE_WORDS[state],
                             "groups": cell_groups(key, cells, [r["size"] for r in records], state)})
        chains = [r.get("chain") for r in records]
        years: dict[int | None, list[list[dict[str, Any]]]] = {}
        for column, chain in enumerate(chains):
            for entry in (chain or {}).get("entries", []):
                step = entry.get("step")
                if step:
                    years.setdefault(step["year"], [[] for _ in records])[column].append(step)
        timeline = [{"year": y, "cells": years[y]} for y in sorted((y for y in years if y is not None))]
        if None in years:
            timeline.append({"year": None, "cells": years[None]})
        heads = [{k: r[k] for k in ("id", "kind", "kind_label", "title", "artist", "source", "images", "image_note", "reading", "checks", "numbers")} for r in records]
        return {"records": heads, "rows": rows, "timeline": timeline, "chains": [bool(c) for c in chains], "meta": self.meta()}


class NotesStore:
    """The shortlist: one line per change, replayed on each read. Nothing is rewritten."""

    def __init__(self, folder: Path):
        self.path = folder / NOTES_FILE
        self.folder = folder
        self._lock = threading.RLock()

    def problem(self) -> str | None:
        return None if self.folder.is_dir() else "the folder named for working notes does not exist"

    def _lines(self) -> list[dict[str, Any]]:
        try:
            # Split on newlines only: a note can hold other line separators, which stay raw in a line.
            lines = [line for line in self.path.read_bytes().split(b"\n") if line.strip()]
            out = []
            for i, line in enumerate(lines):
                try:
                    found = json.loads(line.decode("utf-8"))
                except ValueError:
                    # A write cut off by a crash: the last line, or one a later write marked.
                    if i != len(lines) - 1 and lines[i + 1] != CUT_LINE:
                        raise
                    continue
                if found.get("op") != "cut":
                    out.append(found)
            return out
        except FileNotFoundError:
            return []
        except (OSError, ValueError) as error:
            raise NotesError(f"the notes file could not be read: {type(error).__name__}") from error

    def items(self) -> list[dict[str, Any]]:
        state: dict[str, dict[str, Any]] = {}
        for line in self._lines():
            key, op = line["key"], line["op"]
            if op == "add":
                state[key] = {"key": key, "type": line["type"], "ids": line["ids"], "title": line.get("title"), "note": line.get("note", ""), "added_at": line["at"], "updated_at": line["at"]}
            elif key in state and op == "note":
                state[key].update(note=line["note"], updated_at=line["at"])
            elif key in state and op == "remove":
                del state[key]
        return list(state.values())

    def write(self, line: dict[str, Any]) -> None:
        with self._lock:
            try:
                if self.path.exists() and self.path.stat().st_size > MAX_NOTES_BYTES:
                    raise NotesError("the notes file is full")
                data = (json.dumps({**line, "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}, ensure_ascii=False) + "\n").encode("utf-8")
                if self.path.exists() and self.path.stat().st_size:
                    with self.path.open("rb") as tail:
                        tail.seek(-1, os.SEEK_END)
                        if tail.read(1) != b"\n":
                            data = b"\n" + CUT_LINE + b"\n" + data   # a write was cut off: mark it, and start a new line
                fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o640)
                try:
                    os.write(fd, data)
                    os.fsync(fd)
                finally:
                    os.close(fd)
            except OSError as error:
                raise NotesError(f"the notes file could not be written: {type(error).__name__}") from error

    def apply(self, data: dict[str, Any], records: RecordStore) -> dict[str, Any]:
        """One change from the page. Raises ValueError with what is wrong with it."""
        with self._lock:
            return self._apply(data, records)

    def _apply(self, data: dict[str, Any], records: RecordStore) -> dict[str, Any]:
        op = data.get("op")
        current = {i["key"]: i for i in self.items()}
        if op == "add":
            ids = data.get("ids")
            if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids) or len(ids) > MAX_COMPARE:
                raise ValueError(f"ids is a list of one to {MAX_COMPARE} records.")
            ids = list(dict.fromkeys(ids))
            known = records.titles(ids)
            if len(known) != len(ids):
                raise ValueError("A record in this list is not in the records file.")
            note = data.get("note", "")
            if not isinstance(note, str) or len(note) > MAX_NOTE:
                raise ValueError(f"note is text of at most {MAX_NOTE} characters.")
            if len(current) >= MAX_ITEMS:
                raise ValueError(f"The shortlist holds at most {MAX_ITEMS} entries.")
            kind = "record" if len(ids) == 1 else "comparison"
            key = ids[0] if kind == "record" else "compare:" + ",".join(ids)
            if key not in current:
                self.write({"op": "add", "key": key, "type": kind, "ids": ids, "note": note.strip()})
            return {"key": key}
        key = data.get("key")
        if key not in current:
            raise ValueError("This entry is not on the shortlist.")
        if op == "note":
            note = data.get("note")
            if not isinstance(note, str) or len(note) > MAX_NOTE:
                raise ValueError(f"note is text of at most {MAX_NOTE} characters.")
            self.write({"op": "note", "key": key, "note": note.strip()})
            return {"key": key}
        if op == "remove":
            self.write({"op": "remove", "key": key})
            return {"key": key}
        raise ValueError("op is add, note or remove.")

    def listing(self, records: RecordStore) -> list[dict[str, Any]]:
        items = self.items()
        titles = records.titles({i for item in items for i in item["ids"]})
        return [{**item, "records": [titles[i] for i in item["ids"] if i in titles], "missing": [i for i in item["ids"] if i not in titles]} for item in items]
