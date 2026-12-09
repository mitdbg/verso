"""Collect each record's ownership text, and publish what the name list finds in it.

One ``ownership_record`` per record, in its own entity ``ownership:<kind>:<ref>``, so the check
sees exactly that record's mentions. Kinds:

* ``museum``: the steps of a museum painting already read, or its history text if it has no steps.
* ``notice``: the history text of a French notice already read.
* ``ledger``: the people and firms of a Knoedler stock book entry, by role. Every entry is read,
  not only those a museum cites. The dealer himself and the artist are not read. Getty gives a few
  numbers to two different entries, so such an entry goes by its own key: see ``ledger_ref``.
* ``card``: the "Presumed Owner" and "History and Ownership" fields of a property card.

Museums and notices come from the versions the records source already made, so a museum added
there is read here too. Only text a record has can be checked: no text gives ``has_text`` false,
never "not named".

Card text is a machine reading in which values can sit far from their labels, above all on the
card's front. The presumed owner is read as the window from its label to "Inv. No.", without the
other labels, the catalogued subject and author, and lines of numbers or materials.

No database, no network and no model.
"""
from __future__ import annotations

import collections
import dataclasses
import re
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional

from okg.substrate.library.sources.document_versions import DocumentBlock, DocumentValue, DocumentVersion

from . import dealer_names, ledger  # noqa: F401
from .ledger import KNOEDLER, ledger_ref

ISSUED = "2026-11-06T00:00:00Z"
CARDS = "laptop/sources-mosaic/nara/cards/cards.jsonl"
#: Card series that have the two labelled fields.
CARD_SERIES = ("munich_accessions", "munich_transfers", "munich_linz", "munich_restitutions",
               "wiesbaden_accessions", "marburg_1", "marburg_2")
#: The Knoedler party fields that name an owner, seller or buyer, and the role of each.
LEDGER_ROLES = (("seller", "seller"), ("buyer", "buyer"), ("joint_owner", "joint owner"),
                ("previous_owner", "previous owner"), ("consignor", "consignor"), ("post_owner", "later owner"))
_HISTORY = re.compile(r"History\s+and\s+Ownership\s*:?(.*?)(?:Condition\s+and\s+Repair|Location\s*:|House\s*:|$)", re.S | re.I)
_PRESUMED = re.compile(r"Pres\w*\s+Owner\s*:?(.*?)(?:Inv\.?\s*No|Weight\s*:|Depot\s+possessor|$)", re.S | re.I)
_LABEL = re.compile(r"^(?:Measurements?|Mersurements|Material|Author|Subject|Classification|Property Card|L|W|H|B|Mun\.?)\s*[:.]?\s*$", re.I)
_MATERIAL = re.compile(r"\b(?:oil|canvas|panel|wood|bronze|marble|porcelain|paper|silver|gold|tempera|ivory|watercolou?r|"
                       r"pastell?|linen|leather|pottery|bone|stone|glass|tapestry|engraving|etching)\b", re.I)
_NO_LETTERS = re.compile(r"^[^A-Za-zÀ-ÿ]*$")
_MANY_DIGITS = re.compile(r"\d.*\d.*\d")
_COUNTRY = re.compile(r"^(?:France|Prance|Holland|Germany|Poland|USSR|Russia|Hungary|Italy|Austria|Belgium|Czechoslovakia|"
                      r"Yugoslavia|Greece|Luxembourg|Jewish|Unknown|unknown owner|Private owner|Private coll(?:ection)?)\.?$")


@dataclasses.dataclass
class Segment:
    """One stretch of ownership text, where it came from, and the record's date for it."""

    text: str
    found_in: str
    year: Optional[int] = None
    role: Optional[str] = None
    written: Optional[str] = None  # the name alone, when the text also holds its place


@dataclasses.dataclass
class Record:
    kind: str
    ref: str
    segments: list[Segment]
    year_basis: str = "record"


def _clean(text: str) -> str:
    return " ".join(text.split())


def card_fields(card: Mapping[str, Any]) -> list[Segment]:
    """The two labelled fields of a card, front and back read together. When fine-tuned
    LoRA structured fields (``lora_fields``) are attached to the card, prefer them over
    regex slicing of NARA's unsegmented ``extracted_text``."""
    lora = card.get("lora_fields")
    if isinstance(lora, Mapping) and (lora.get("history_ownership") or lora.get("presumed_owner")):
        out: list[Segment] = []
        hist = str(lora.get("history_ownership") or "").strip()
        if len(hist) > 2:
            out.append(Segment(hist, "History and Ownership (LoRA OCR)"))
        pres = str(lora.get("presumed_owner") or "").strip()
        if len(pres) > 2 and not _COUNTRY.match(pres):
            out.append(Segment(pres, "Presumed Owner (LoRA OCR)"))
        if out:
            return out

    full = "\n".join(str(image.get("extracted_text") or "") for image in card.get("images") or [])
    out = []
    history = _HISTORY.search(full)
    if history:
        out += [Segment(line.strip(), "History and Ownership") for line in history.group(1).splitlines()
                if len(line.strip()) > 2]
    presumed = _PRESUMED.search(full)
    if presumed:
        skip = {_clean(str(card.get(k) or "")).lower() for k in ("subject_verbatim", "associated_name_verbatim")}
        for line in presumed.group(1).splitlines():
            line = line.strip()
            if len(line) < 3 or _LABEL.match(line) or _NO_LETTERS.match(line) or _MANY_DIGITS.search(line) \
                    or _MATERIAL.search(line) or _COUNTRY.match(line) or line.lower() in skip \
                    or line.lower().startswith(("id.acc", "id acc", "1d.acc", "acc.to", "presumed to")):
                continue
            out.append(Segment(line, "Presumed Owner"))
    return out


def card_records(rows: Iterable[Mapping[str, Any]], counts: collections.Counter) -> Iterator[Record]:
    for card in rows:
        if str(card.get("series")) not in CARD_SERIES:
            counts["ownership_cards_other_series"] += 1
            continue
        yield Record("card", str(card["naid"]), card_fields(card))


def ledger_year(attrs: Mapping[str, Any], role: str) -> Optional[int]:
    """The sale's year for a buyer, the entry's for everyone else, else the other one."""
    first, second = ("sale_date_year", "entry_date_year") if role == "buyer" else ("entry_date_year", "sale_date_year")
    for key in (first, second):
        try:
            return int(str(attrs.get(key))[:4])
        except ValueError:
            continue
    return None


def ledger_segments(attrs: Mapping[str, Any]) -> list[Segment]:
    """One segment per party, in the ledger's words, then the Getty editors' name. A party's
    place is written beside it, so a place in the ledger can support the name."""
    out: list[Segment] = []
    for prefix, role in LEDGER_ROLES:
        names = attrs.get(f"{prefix}_names") or []
        places = attrs.get(f"{prefix}_locations") or []
        for i, name in enumerate(names):
            place = places[i] if i < len(places) else None
            text = f"{name}, {place}" if place else str(name)
            out.append(Segment(text, f"ledger {role}", ledger_year(attrs, role), role, str(name)))
        for name in attrs.get(f"{prefix}_authority_names") or []:
            if name not in names:
                out.append(Segment(str(name), f"ledger {role}, Getty's name", ledger_year(attrs, role), role))
    return out


def ledger_records(rows: Iterable[Mapping[str, Any]]) -> Iterator[Record]:
    for row in rows:
        if row.get("subtype") == "stock_book_entry":
            yield Record("ledger", ledger_ref(row), ledger_segments(row.get("attrs") or {}), "ledger date")


def step_year(step: Mapping[str, Any]) -> Optional[int]:
    """A step's date, only when it is one year. A span is the lowest and highest of every year in
    the step, which can be a date in the title, so the sentence is read instead."""
    start, end = step.get("start_year"), step.get("end_year")
    if start is None or end is None:
        return start if end is None else end
    return start if start == end else None


def version_records(versions: Iterable[DocumentVersion]) -> Iterator[Record]:
    """Museums and notices, from the versions the records source already made."""
    for version in versions:
        names = {value.name: value for value in version.values}
        if "museum_painting" in names:
            segments = [Segment(str(v.payload["text_verbatim"]), f"step {v.payload['sequence']}",
                                step_year(v.payload), v.payload.get("party_role"))
                        for v in version.values if v.name == "ownership_event"]
            if not segments and names["museum_painting"].payload.get("provenance_verbatim"):
                segments = [Segment(str(names["museum_painting"].payload["provenance_verbatim"]), "history text")]
            yield Record("museum", version.entity.split(":", 1)[1], segments, "step date")
        elif "french_notice" in names:
            text = names["french_notice"].payload.get("provenance_verbatim")
            yield Record("notice", str(names["french_notice"].payload["ref"]),
                         [Segment(str(text), "Historique")] if text else [])


def mentions_in(record: Record, matcher: dealer_names.Matcher) -> list[dealer_names.Mention]:
    found: dict[tuple[str, str], dealer_names.Mention] = {}
    for segment in record.segments:
        for mention in matcher.in_text(segment.text, segment.found_in, segment.year, record.year_basis):
            found.setdefault((mention.name_id, mention.sentence), mention)
    return list(found.values())


def record_version(record: Record, mentions: list[dealer_names.Mention]) -> DocumentVersion:
    entity = f"ownership:{record.kind}:{record.ref}"
    text = sum(len(s.text) for s in record.segments)
    values = [DocumentValue(key="record", name="ownership_record", payload={
        "record_kind": record.kind, "ref": record.ref, "has_text": bool(record.segments), "text_chars": str(text)})]
    for i, m in enumerate(mentions):
        values.append(DocumentValue(key=f"m{i}", name="dealer_mention", payload={k: v for k, v in {
            "mention_no": str(i), "name_id": m.name_id, "listed_name": m.listed_name, "role": m.role,
            "citation": m.citation, "matched_text": m.matched_text, "basis": m.basis,
            "sentence_verbatim": m.sentence, "found_in": m.found_in, "year": m.year, "year_basis": m.year_basis,
            "period": m.period, "uncertain_entry": m.uncertain_entry, "persecuted": m.persecuted, "pattern": dealer_names.PATTERN}.items()
            if v is not None}))
    return DocumentVersion(entity=entity, family="ownership", version="ownership", issued_at=ISSUED,
                           doc_kind="ownership_record", title=f"Ownership text of {record.kind} {record.ref}",
                           blocks=[DocumentBlock("title", "title", f"{record.kind} {record.ref}", {})], values=values)


def all_records(versions: Iterable[DocumentVersion], lines: Callable[[str], Iterable[Mapping[str, Any]]],
                counts: collections.Counter) -> Iterator[Record]:
    yield from version_records(versions)
    yield from ledger_records(lines(KNOEDLER))
    yield from card_records(lines(CARDS), counts)


def ownership_versions(versions: Iterable[DocumentVersion], lines: Callable[[str], Iterable[Mapping[str, Any]]],
                       names: bytes, counts: collections.Counter) -> Iterator[DocumentVersion]:
    """One version per record. Ledger entries repeat one name many times, so strong mentions are
    counted here as well as in the check."""
    entries, held = dealer_names.load(names)
    counts["names_on_the_list"] = len(entries)
    counts["names_held_back"] = len(held)
    matcher = dealer_names.Matcher(entries)
    for record in all_records(list(versions), lines, counts):
        mentions = mentions_in(record, matcher)
        counts["ownership_record"] += 1
        counts[f"ownership_record_{record.kind}"] += 1
        counts[f"ownership_record_{record.kind}_no_text"] += 0 if record.segments else 1
        counts["ownership_ledger_entries_sharing_a_number"] += 1 if record.kind == "ledger" and "~" in record.ref else 0
        counts["dealer_mention"] += len(mentions)
        counts["dealer_mention_surname_only"] += sum(m.basis == "surname_only" for m in mentions)
        yield record_version(record, mentions)
