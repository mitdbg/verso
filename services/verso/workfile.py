"""A work's research file: each of its records shown as itself.

A provenance researcher reads sources and decides. So this module arranges what the records hold and adds no sentence of
its own about a work. It gives, from ``records.sqlite`` as exported:

- how each record identifies the object (artist, date, material, size, marks), in that record's words, with the record
  that gives them;
- every number the records state, which record states it and in which words, and the other records that state the same
  number but are not read with this work;
- each record in turn: its holder and reference, why it is read with the work, its own account of the ownership in its
  own order (a French notice's Historique paragraph by paragraph with the stored English beside it, a museum's ownership
  history line by line with the museum's punctuation, a card's scans and the National Archives' machine reading), its
  notes, and every field it has.

Nothing here dates, orders or rewords a record. A machine reading stays a reading beside its scan. The stops and years the
map uses are ``works.py``'s business and are not read here.
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterable, Optional

from . import workbench as W

#: How a record identifies the object, from the export's own compare rows, in reading order.
IDENTIFICATION = (("artist", "Artist"), ("catalogue", "Name in the catalogue"), ("former", "Former attribution"), ("date", "Made"), ("material", "Kind or material"), ("size", "Size"), ("marks", "Marks and inscriptions"))
#: The National Archives' catalogue gives each card one name. It is the artist on some cards and the presumed owner, a
#: dealer or a place on others (card 4544/Aussee 3193: catalogue "Engel", the card's Author "Nik. Knüpfer"), so it is
#: never shown as the artist: it has a row of its own, under the catalogue's own label.
CATALOGUE_NAME = "catalogue"
#: The kinds of record that describe the object itself. A ledger entry's date is the day of the entry, not of the work.
DESCRIBES = ("notice", "museum", "card", "wikidata")
#: The numbers a record states about the object, in the order a file lists them. A record's own catalogue identifier
#: (a National Archives identifier, a Wikidata item) is that record's reference, shown with the record.
NUMBER_ORDER = ("mnr", "jdp", "jdp_database", "inventory", "munich", "linz", "depot", "card", "ledger", "other")
#: Numbers that other records may share: the lead for "is this the same object?".
SHARED = ("munich", "linz", "mnr", "jdp")
SHARED_LIMIT = 12
#: What a kind of record is called where only its list row is at hand (a row carries no label of its own).
KIND_LABELS = {"notice": "French notice", "card": "National Archives card", "museum": "Museum", "ledger": "Dealer ledger entry"}
#: A record's place in the file after the main record: the notice, the museum, then the documents.
FILE_ORDER = ("notice", "museum", "card", "ledger", "wikidata", "photo")
#: A French notice's fields that its section shows, with the label a reader of English sees. Every field, under its own
#: French label, is in the record's full list.
NOTICE_FACTS = (("Autres numéros", "Other numbers"), ("Catégorie de MNR", "Ministry’s category"), ("Commentaire", "Comment on the category"), ("Statut juridique", "Legal status"),
                ("Restitution", "Restitution"), ("Localisation", "Kept at"), ("Établissement affectataire", "Assigned to"), ("Date de dernière modification de la notice", "Notice last changed"))
NOTICE_BLOCKS = (("Exposition", "Exhibited"), ("Bibliographie", "Bibliography"), ("Observations", "Remarks"))
CARD_FACTS = ("Name in the catalogue", "Series", "Microfilm publication", "Roll", "National Archives identifier")
MUSEUM_FACTS = ("Acquired",)
#: The language a museum's ownership history is published in, by the source its record came from.
MUSEUM_LANG = {"joconde": "fr", "smk": "da"}
_NOTE_LINE = re.compile(r"^\((\d{1,3})\)\s*(.+)$", re.S)
_NOTE_MARK = re.compile(r"\[(\d{1,3})\]")
_LEADING_MARKS = re.compile(r"^((?:\[\d{1,3}\]\s*)+)")
#: A line of a museum's history may break only after the museum's own separator: a semicolon, a full stop or a colon,
#: with any closing bracket or note mark after it.
#: What a record id looks like: its kind, a colon, the rest without spaces ("sale:D-51").
_RECORD_ID = re.compile(r"^[a-z][a-z_]*:\S+$")
_AFTER_SEPARATOR = re.compile(r"[;.:][\])}\"'’”]*(?:\s*\[\d{1,3}\])*\s*$")


def norm(text: str) -> str:
    return " ".join(text.split())


def short_label(record: dict[str, Any]) -> str:
    """What a record is called in a list: "Munich accession card", "National Gallery of Art", "French notice"."""
    source = record.get("source") or {}
    if record["kind"] == "card" and source.get("series"):
        series = source["series"]
        return "ERR card" if series == "ERR card file" else re.sub(r"cards$", "card", series)
    if record["kind"] == "museum" and source.get("name"):
        return source["name"]
    if record["kind"] == "ledger" and source.get("name"):
        return f"{source['name']} ledger"
    return {"wikidata": "Wikidata", "photo": "Munich photo"}.get(record["kind"]) or record.get("kind_label") or KIND_LABELS.get(record["kind"]) or record["kind"]


def field(record: dict[str, Any], label: str) -> Optional[str]:
    return next((f["value"] for f in record.get("fields", []) if f["label"] == label and f.get("value")), None)


def _source_key(record: dict[str, Any]) -> str:
    """ "joconde" in "museum:joconde:000PE000203": the source a museum's record came from."""
    parts = record["id"].split(":")
    return parts[1] if len(parts) > 2 else ""


# ---------- a French notice's history ----------

class English:
    """The stored English of the notices' sentences, found again in a notice's own text. The translations file is keyed by
    sentence; a notice's paragraph is those sentences in order, so the paragraph's English is put back together from them.
    Text with no stored sentence stays in French, in place."""

    START = 4

    def __init__(self, sentences: dict[str, str]):
        self._by_start: dict[str, list[str]] = {}
        for key in sentences:
            if len(key) >= self.START:
                self._by_start.setdefault(key[:self.START], []).append(key)
        for keys in self._by_start.values():
            keys.sort(key=len, reverse=True)
        self._sentences = sentences

    def _at(self, text: str, at: int) -> Optional[str]:
        """The longest stored sentence that begins here and ends where a sentence can end: at the paragraph's end or before a space."""
        return next((k for k in self._by_start.get(text[at:at + self.START], ())
                     if text.startswith(k, at) and (at + len(k) == len(text) or text[at + len(k)] == " ")), None)

    def paragraph(self, french: str) -> list[dict[str, str]]:
        """A paragraph as pieces in order: ``{"en": …}`` where a stored sentence covers it, ``{"fr": …}`` where none does.
        A stored sentence is looked for only where a sentence can begin: at the paragraph's start, right after the sentence
        before it, or after closing punctuation. So a short stored sentence is never found inside a longer one."""
        text = norm(french)
        out: list[dict[str, str]] = []
        at, loose = 0, 0
        while at < len(text):
            begins = at == 0 or (text[at - 1] == " " and (at - 1 == loose or (at >= 2 and text[at - 2] in ".;:!?»”\")")))
            key = self._at(text, at) if begins else None
            if key is None:
                at += 1
                continue
            if text[loose:at].strip():
                out.append({"fr": text[loose:at].strip()})
            out.append({"en": self._sentences[key]})
            at += len(key)
            loose = at
        if text[loose:].strip():
            out.append({"fr": text[loose:].strip()})
        return out


def notice_history(text: str, english: English) -> dict[str, Any]:
    """The Historique in the notice's own paragraphs and order, each with its English."""
    paragraphs = [p for p in (norm(p) for p in text.split("\n")) if p]
    rows = [{"fr": p, "en": english.paragraph(p)} for p in paragraphs]
    return {"kind": "notice", "paragraphs": rows, "translated": any("en" in piece for r in rows for piece in r["en"])}


def notes(text: Optional[str]) -> list[dict[str, str]]:
    """A notice's numbered notes, one per line: "(2) Bundesarchiv BAK B323/564." A line with no number keeps its words."""
    out = []
    for line in (text or "").split("\n"):
        line = line.strip()
        if not line:
            continue
        found = _NOTE_LINE.match(line)
        out.append({"n": found[1], "text": found[2].strip()} if found else {"n": "", "text": line})
    return out


# ---------- a museum's ownership history ----------

def museum_lines(text: str, steps: Iterable[str]) -> list[str]:
    """The history as the museum published it, broken into lines and nothing else: every character stays, in order.

    A line breaks at the museum's own line breaks, and where one of the export's ownership steps begins right after the
    museum's own separator (a semicolon, a full stop or a colon). A note mark that follows a separator stays with the line
    it closes: "London;[1]". Where a step cannot be found in the text, the text is simply not broken there."""
    lines: list[str] = []
    wanted = [norm(s) for s in steps if s and norm(s)]
    for part in text.split("\n"):
        part = norm(part)
        if not part:
            continue
        cuts = [0]
        at = 0
        for step in wanted:
            found = part.find(step, at)
            if found < 0:
                continue
            if found > cuts[-1] and _AFTER_SEPARATOR.search(part[:found]):
                cuts.append(found)
            at = found + len(step)
        for i, (a, b) in enumerate(zip(cuts, cuts[1:] + [len(part)])):
            piece = part[a:b].strip()
            marks = _LEADING_MARKS.match(piece)
            if marks and i > 0:
                lines[-1] += marks[1].replace(" ", "")
                piece = piece[marks.end():].strip()
            if piece:
                lines.append(piece)
    return lines


def museum_history(record: dict[str, Any]) -> Optional[dict[str, Any]]:
    text = field(record, "Ownership history")
    if not text:
        return None
    steps = [e["step"]["text"] for e in (record.get("chain") or {}).get("entries", []) if e.get("step") and e["step"].get("text")]
    marks = sorted({int(m) for m in _NOTE_MARK.findall(text)})
    return {"kind": "museum", "lines": museum_lines(text, steps), "lang": MUSEUM_LANG.get(_source_key(record)),
            # The museum's numbered notes, when its text carries their marks in a run from 1: the notes themselves are not in the export.
            "note_marks": marks if marks and marks == list(range(1, len(marks) + 1)) else []}


# ---------- identification and numbers ----------

def _labels(records: list[dict[str, Any]]) -> list[str]:
    """ "Munich accession card ×2, Munich Linz card": the records that give one value."""
    counts: dict[str, int] = {}
    for r in records:
        counts[short_label(r)] = counts.get(short_label(r), 0) + 1
    return [name if n == 1 else f"{name} ×{n}" for name, n in counts.items()]


def _value_lang(record: dict[str, Any]) -> Optional[str]:
    return "fr" if record["kind"] == "notice" else MUSEUM_LANG.get(_source_key(record)) if record["kind"] == "museum" else None


def structured_size(text: str) -> list[str]:
    """A size the export kept as a museum's structured list (Statens Museum for Kunst), set out in words: the museum's own
    parts, measures, values and units and its own note, nothing converted. Any other text is returned as it is."""
    text = text.strip()
    if not (text.startswith("[{") and text.endswith("}]")):
        return [text]
    try:
        items = json.loads(text)
    except ValueError:
        return [text]
    if not all(isinstance(i, dict) and i.get("value") not in (None, "") for i in items):
        return [text]
    parts: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        parts.setdefault(str(item.get("part") or ""), []).append(item)
    out = []
    for part, rows in parts.items():
        measures = ", ".join(" ".join(str(x) for x in (r.get("type"), r.get("value"), r.get("unit")) if x) for r in rows)
        said = list(dict.fromkeys(str(r["notes"]) for r in rows if r.get("notes")))
        out.append(f"{part + ': ' if part else ''}{measures}{' (' + '; '.join(said) + ')' if said else ''}")
    return out


def _given(record: dict[str, Any], key: str) -> list[Any]:
    """What a record gives for one row. A card's name is its catalogue name, whatever the export calls it."""
    compare = record.get("compare") or {}
    if record["kind"] == "card":
        return compare.get("artist", []) if key == CATALOGUE_NAME else [] if key == "artist" else compare.get(key, [])
    return [] if key == CATALOGUE_NAME else compare.get(key, [])


def identification(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """How the records identify the object. One row per kind of fact; in it, what each record writes, whole, with the
    records that write exactly that. Nothing is merged that is not written the same."""
    rows = []
    for key, label in IDENTIFICATION:
        values: dict[str, dict[str, Any]] = {}
        for r in records:
            if r["kind"] not in DESCRIBES:
                continue
            given = [str(v) for v in _given(r, key)]
            written = list(dict.fromkeys(t for t in (norm(v) for g in given for v in (structured_size(g) if key == "size" else [g])) if t))
            if written:
                values.setdefault("\n".join(written), {"parts": written, "lang": _value_lang(r), "records": []})["records"].append(r)
        if values:
            rows.append({"key": key, "label": label, "values": [{"parts": v["parts"], "lang": v["lang"], "from": _labels(v["records"])} for v in values.values()]})
    return rows


#: Kinds of record whose title is the record's own name and says nothing of what the object is called.
NAMES_ITSELF = frozenset({"wikidata_registry", "photo"})


def titles(records: list[dict[str, Any]], shown: str) -> list[dict[str, Any]]:
    """The other titles the work's records use, each with the records that use it."""
    found: dict[str, list[dict[str, Any]]] = {}
    for r in records:
        # A registry number and a photograph name themselves ("Wikidata item Q1, lostart number 5"), not the object.
        named = [] if r.get("kind") in NAMES_ITSELF else [r.get("title")]
        for value in (r.get("compare") or {}).get("title", []) or named:
            text = norm(str(value or "")).strip("\"“” ")
            if text and text.casefold() != norm(shown).strip("\"“” ").casefold():
                found.setdefault(text, []).append(r)
    return [{"title": t, "from": _labels(rs)} for t, rs in found.items()]


def numbers(records: list[dict[str, Any]], store: W.RecordStore) -> dict[str, Any]:
    """Every number the work's records state: its kind, the number, and each record that states it, as written and how it
    was read. And, once, the records outside this work that state one of the numbers other records can share, each with
    the numbers it shares: a reason to look, never a statement that it is the same object."""
    ids = [r["id"] for r in records]
    by_id = {r["id"]: r for r in records}
    marks = ",".join("?" * len(ids))
    db = store.db()
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    found = db.execute(f"select kind, norm, verbatim, how, record_id, sentence from numbers where record_id in ({marks}) and how != 'link' order by rowid", ids).fetchall()
    for kind, value, verbatim, how, record_id, sentence in sorted(found, key=lambda row: ids.index(row[4])):
        if kind not in NUMBER_ORDER:
            continue
        group = groups.setdefault((kind, value), {"kind": kind, "label": W.number_name(kind), "norm": value, "stated": []})
        group["stated"].append({"record": record_id, "from": short_label(by_id[record_id]), "verbatim": verbatim, "how": how, "how_words": W.HOW_WORDS[how], "sentence": sentence})
    stated = sorted(groups.values(), key=lambda g: (NUMBER_ORDER.index(g["kind"]), g["norm"]))
    others: dict[str, dict[str, Any]] = {}
    for group in stated:
        written = [s["verbatim"] for s in group["stated"]]
        group["value"] = W.leading_number(written[0]) if group["kind"] in ("munich", "linz") else min(written, key=len)
        if group["kind"] not in SHARED:
            continue
        rows = db.execute(f"""select r.* from numbers n join records r on r.id = n.record_id
                              where n.kind = ? and n.norm = ? and n.how != 'link' and n.record_id not in ({marks})
                              order by case r.kind when 'notice' then 0 when 'museum' then 1 when 'card' then 2 else 3 end, r.id""", (group["kind"], group["norm"], *ids)).fetchall()
        for r in rows:
            row = store.row(r)
            card = row["kind"] == "card"
            entry = others.setdefault(row["id"], {**row, "artist": None if card else row["artist"], "catalogued": row["artist"] if card else None, "label": short_label(row), "shares": []})
            share = f"{group['label']} {group['value']}"
            if share not in entry["shares"]:
                entry["shares"].append(share)
    return {"stated": stated, "others": {"total": len(others), "items": list(others.values())[:SHARED_LIMIT]}}


# ---------- one record of the file ----------

def _shown_ref(kind: str, ref: Optional[str]) -> Optional[str]:
    """A record's reference beside its kind: "Munich accession card 1406/Aussee 1205", not "... card Card 1406/Aussee 1205"."""
    if not ref:
        return ref
    return re.sub(r"^Card\s+", "", ref) if kind == "card" else re.sub(r"^Munich photo,\s*", "", ref) if kind == "photo" else ref


#: What "Copy text" copies from a record, said in its first line, so the words keep their owner when pasted elsewhere.
TEXT_OF = {"notice": "Historique and notes of the notice, as published", "museum": "Ownership history as published by the museum",
           "card": "Machine reading of the card by the National Archives; it has errors, read the scan"}


def citation_parts(record: dict[str, Any]) -> dict[str, Optional[str]]:
    """What a citation of this record names: the title, the artist where the record names one, the holder with what it
    publishes the record in, and the record's own reference. A card's catalogue name is not given as its artist."""
    source = record.get("source") or {}
    kind = record["kind"]
    holder = source.get("name")
    identifier = source.get("ref") or record["id"]
    if kind == "card":
        film = ", ".join(x for x in (f"microfilm publication {field(record, 'Microfilm publication')}" if field(record, "Microfilm publication") else "",
                                     f"roll {field(record, 'Roll')}" if field(record, "Roll") else "", source.get("series") or "") if x)
        holder = ", ".join(x for x in ("National Archives (United States)", film) if x)
        naid = field(record, "National Archives identifier")
        identifier = f"{identifier}{f', National Archives identifier {naid}' if naid else ''}"
    elif kind == "notice":
        base = field(record, "Nom de la base")
        holder = ", ".join(x for x in ("Ministère de la Culture (France)", f"base {base}" if base else "") if x)
        changed = field(record, "Date de dernière modification de la notice")
        identifier = f"{identifier}{f', notice modifiée le {changed}' if changed else ''}"
    elif kind == "museum":
        identifier = f"accession number {identifier}"
    return {"title": record.get("title") or record["id"], "artist": None if kind == "card" else record.get("artist"), "source": holder, "identifier": identifier,
            "uri": source.get("url"), "text_of": TEXT_OF.get(kind)}


def record_section(record: dict[str, Any], why: list[str], english: English) -> dict[str, Any]:
    kind = record["kind"]
    fields = record.get("fields", [])
    facts: list[dict[str, Any]] = []
    blocks: list[dict[str, Any]] = []
    history: Optional[dict[str, Any]] = None
    footnotes: list[dict[str, str]] = []
    if kind == "notice":
        text = field(record, "Historique")
        history = notice_history(text, english) if text else None
        footnotes = notes(field(record, "Notes"))
        facts = [{"label": label, "value": field(record, name), "lang": "fr"} for name, label in NOTICE_FACTS if field(record, name)]
        blocks = [{"label": label, "value": field(record, name), "lang": "fr"} for name, label in NOTICE_BLOCKS if field(record, name)]
    elif kind == "museum":
        history = museum_history(record)
        facts = [{"label": name, "value": field(record, name), "lang": None} for name in MUSEUM_FACTS if field(record, name)]
    elif kind == "card":
        facts = [{"label": name, "value": field(record, name), "lang": None} for name in CARD_FACTS if field(record, name)]
    elif kind != "wikidata":      # a Wikidata item's statements are in the identification, the numbers and its full list
        seen: dict[str, list[str]] = {}
        for f in fields:
            if f.get("value"):
                seen.setdefault(f["label"], []).append(f["value"])
        facts = [{"label": label, "value": "\n".join(values), "lang": None} for label, values in seen.items()]
    source = record.get("source") or {}
    return {"id": record["id"], "kind": kind, "kind_label": record.get("kind_label") or kind, "label": short_label(record), "title": record.get("title") or "",
            "artist": None if kind == "card" else record.get("artist"), "catalogued": record.get("artist") if kind == "card" else None,
            "ref": _shown_ref(kind, source.get("ref")), "url": source.get("url"), "url_label": source.get("url_label"),
            # What the source says of its own record, where it says it: printed as given.
            "licence": source.get("licence"), "source_note": source.get("note"), "credit": source.get("credit"), "why": why, "facts": facts, "blocks": blocks, "history": history, "notes": footnotes,
            "images": record.get("images") or [], "image_note": record.get("image_note"), "reading": record.get("reading") or [],
            "cite": citation_parts(record), "fields": [{"label": f["label"], "value": f["value"], "lang": f.get("lang")} for f in fields if f.get("value")]}


def build(main: str, records: list[dict[str, Any]], reasons: list[dict[str, str]], store: W.RecordStore, english: English, shown_title: str) -> dict[str, Any]:
    """The file of one work. ``records`` are the stored records, whole; ``reasons`` say why pairs of them are read together."""
    order = sorted(records, key=lambda r: (r["id"] != main, FILE_ORDER.index(r["kind"]) if r["kind"] in FILE_ORDER else len(FILE_ORDER), r["id"]))
    sections = []
    for r in order:
        why = list(dict.fromkeys(x["why"] for x in reasons if r["id"] in (x["a"], x["b"]))) if r["id"] != main else []
        sections.append(record_section(r, why, english))
    notes = store.meta().get("kind_notes") or {}
    for section in sections:
        # The export's note for a kind of record it says something about ("sale_note" for a sale and for its lots).
        section["kind_note"] = notes.get(section["kind"]) or notes.get(section["kind"].split("_")[0])
        # The same paragraph is printed once: a source note that repeats the kind's note, a credit that repeats the note.
        if section["source_note"] and section["source_note"] == section["kind_note"]:
            section["source_note"] = None
        if section["credit"] and section["credit"] in (section["source_note"], section["kind_note"]):
            section["credit"] = None
        # A field whose value is another record's id (a lot's "Sale") opens that record, and shows that record's title.
        for fact in section["facts"]:
            value = fact["value"]
            # A value that is not text (a number in the export) names no record.
            linked = store.titles([value]) if isinstance(value, str) and value != section["id"] and _RECORD_ID.match(value) else {}
            if linked:
                fact["record"] = value
                fact["value"] = linked[value].get("title") or value
    return {"titles": titles(order, shown_title), "identification": identification(order), "numbers": numbers(order, store), "records": sections,
            "machine_reading": store.meta()["machine_reading"]}
