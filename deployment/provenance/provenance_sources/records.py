"""Read the source files into document versions. No database and no network.

Each record is one document version with its own family, so records under one entity never
supersede each other: a property card and a Wikidata item are two witnesses, not two editions.
A version's named values are the pack's items.

Entities:

* ``munich:<base>``: every statement about one Munich number; the base is the number before a
  slash, so ``9658/7`` meets the card ``9658``.
* ``museum:<museum>:<object id>``: one museum painting, its ownership steps and the ledger
  entries it cites. SMK, the Rijksmuseum and Joconde are read by ``museum_records``.
* ``notice:<ref>``: one French notice, the Munich numbers read from it, and what Wikidata states
  for that MNR record. A number read from a notice stays here: it is an extraction, so it never
  joins the ``munich:`` entity of the number it names.

* Held text sources (rulings, reports, lists, archive units, Getty's sale descriptions) are read by
  ``document_sources``, under entities of their own, after everything else, so nothing above reads them.

* ``sale:<catalogue number>``: one auction sale of Getty's "D" catalogues, 1930 to 1945, and its lots.
  A sale shares no entity with a painting: nothing here says a lot is a work held elsewhere.

A photo link goes under ``munich:<base>``, beside the Wikidata statement it was made from.

Every input row is counted as used or left out, by reason. The counts are published as the
named value ``read_counts`` of the version ``read_summary``, so they can be read from the graph.

Each source file is read once, from the bytes its hash is taken from, so the token a source
reports names exactly what it read. The Joconde table and the sales file are large, so they are read as streams. Whether an image file exists is read once too, at the same
run, and is not in the token: downloads add files all the time.
"""
from __future__ import annotations

import collections
import dataclasses
import gzip
import hashlib
import json
import os
import re
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Optional

from okg.substrate.library.sources.document_versions import (
    DocumentBlock,
    DocumentValue,
    DocumentVersion,
)

from . import (
    dealer_names,
    dhm_databases,
    document_sources,
    dutch_portal,
    err_records,
    heidelberg_sales,
    loss_match,
    lostart_de,
    museum_records,
    open_museum_promotion,
    ownership,
    pop_notices,
    rbs_entries,
    ruling_links,
    sale_records,
)

#: When the French loss list and the Dutch feed were saved.
LOSS_FILES_ISSUED = "2026-11-06T00:00:00Z"
#: When the Wikidata rows and the parsed records were captured.
WIKIDATA_ISSUED = "2026-11-05T00:00:00Z"
RECORDS_ISSUED = "2026-10-14T00:00:00Z"
#: When the SMK, Rijksmuseum and Joconde records were saved.
MUSEUM_FILES_ISSUED = "2026-11-06T00:00:00Z"
#: When the French notices were saved and the photo links were made.
NOTICES_ISSUED = "2026-11-06T00:00:00Z"
PHOTO_LINKS_ISSUED = "2026-11-06T00:00:00Z"
WIKIDATA_ROWS = "records/wikidata_rows.jsonl.gz"
#: Each saved notice file: its key, its collection, and the name its counts go under.
NOTICE_FILES = (("records/pop_notices.jsonl.gz", "mnr", "mnr_pages"),
                ("records/pop_jdp.jsonl.gz", "jdp", "jdp_pages"))
PHOTO_LINKS = "match/run2/confirmed_links.json"
SMK_RECORDS = "records/smk_paintings.jsonl.gz"
RIJKS_RECORDS = "records/rijks_paintings.jsonl.gz"
JOCONDE_TABLE = "records/base-joconde.csv"
SALES_TABLE = "laptop/sources-mosaic/out/records/sales_d1930_1945.jsonl"
#: What a photo link is worth. Every link carries it, so a reader never sees one without it.
PHOTO_LINK_LABEL = "agrees with one blind model reader, no person checked"
PAINTING_QID = "Q3305213"
#: Wikidata's anonymous creator; it names nobody.
ANONYMOUS_QIDS = {"Q4233718"}
#: Wikidata unit -> centimetres. A size in any other unit is refused and counted.
UNIT_CM = {"Q174728": 1.0, "Q11573": 100.0, "Q174789": 0.1, "Q218593": 2.54}
#: The cards' image rows hold no rights field.
NARA_RIGHTS = "US National Archives catalogue; use restriction not stated in the row read"
#: A side shorter than this, on a card or in Wikidata, is taken as a misreading.
SMALLEST_SIDE = 4.0
CARD_TEXT_LIMIT = 1500
PROVENANCE_LIMIT = 4000
#: The widest span of numbers a card may cover and be read as a range.
MAX_RANGE = 500
#: Museums whose parsed records are read: the file name's suffix.
MUSEUMS = ("aic", "cleveland", "getty", "met", "nga", "walters")
LAST_MADE_YEAR = 1945

_NUM = r"(?<![\d.,])(\d{1,3}(?:[.,]\d{1,2})?)(?![\dA-Za-z])"
_PAIR = re.compile(_NUM + r"\s*(?:[xX×:]|cm\s*[xX×])\s*" + _NUM)
_HIGH = re.compile(r"\bH\.?\s*" + _NUM)
_WIDE = re.compile(r"\b[WL]\.?\s*" + _NUM)
#: A painting this much longer than wide is a misreading of the card.
_LONGEST_RATIO = 8.0
_BROKEN_DECIMAL = re.compile(r"(?<=\d)\s*[,+]\s+(?=\d\b)|(?<=\d)\+(?=\d\b)")
#: A Munich number at the head of a card number the catalogue did not parse.
_LEADING_NUMBER = re.compile(r"^(\d{1,6})(?:/(\d{1,3}))?\s*[.,/+ (]")
#: Words that name a business, not a person, so a span beside them is a holding, not a life.
_BUSINESS = re.compile(r"Galler|Galerie|\bCo\b|\bInc\b|\bSons\b|Kunsthandel|Knoedler|Rosenberg|Durand-Ruel")
#: A life this short is unlikely; a span this short in brackets is most often a holding.
LONGEST_NOT_A_LIFE = 30
_BRACKETS = re.compile(r"[(\[][^)\]]*[)\]]")
_YEAR = re.compile(r"\b(1[0-9]{3}|20[0-2][0-9])\b")


class RecordsError(ValueError):
    """A source file that cannot be read as this module expects."""


def parse_card_size(text: str) -> Optional[tuple[str, str, str]]:
    """(first side, second side, the text read) from a card's Measurements field, or None.

    The field runs from "Measurements" to "Weight" in reading order, but the machine reading
    can move a value out of it, so a card with no field gives None rather than a guess from
    elsewhere on the card. A side shorter than 4 cm is taken as a misreading. Inches,
    millimetres and metres are not converted: a field that names them gives None."""
    match = re.search(r"Measurements?\s*:?(.*?)(?:Weight|Depot possessor|Arrival)", text, re.S)
    if match is None:
        return None
    field_text = " ".join(match.group(1).split())
    field_text = _BROKEN_DECIMAL.sub(".", field_text)  # "161, 5 X 124,5" and "54+5 : 38"
    if re.search(r"\b(in|inch|inches|mm|m)\b|\"", field_text):
        return None
    pair = _PAIR.search(field_text)
    if pair is not None:
        a, b = pair.group(1), pair.group(2)
    else:
        high, wide = _HIGH.search(field_text), _WIDE.search(field_text)
        if high is None or wide is None:
            return None
        a, b = high.group(1), wide.group(1)
    a, b = a.replace(",", "."), b.replace(",", ".")
    low, high = sorted((float(a), float(b)))
    if low < SMALLEST_SIDE or high > low * _LONGEST_RATIO:
        return None
    return a, b, field_text[:200]


def number_base(verbatim: str) -> str:
    """The number before a slash, in upper case, as the cards write a suffix."""
    return verbatim.split("/", 1)[0].strip().upper()


def card_numbers(verbatim: str, wanted: set[str]) -> list[tuple[str, str]]:
    """The wanted numbers one card covers, each with how it matched: ``exact``; ``range``, a
    card covering a span of numbers; or ``range_unsure``, a span written wrongly (a reversed
    or very wide one), which is read only at its two ends."""
    number = number_base(verbatim)
    span = re.fullmatch(r"(\d+)\s*-\s*(\d+)", number)
    if span is None:
        return [(number, "exact")] if number in wanted else []
    low_text, high_text = span.group(1), span.group(2)
    low, high = int(low_text), int(high_text)
    if low == high:
        return [(low_text, "exact")] if low_text in wanted else []
    if len(high_text) < len(low_text):  # 28486-88 is 28486 to 28488
        high = int(low_text[:len(low_text) - len(high_text)] + high_text)
    if high < low or high - low > MAX_RANGE:
        return [(n, "range_unsure") for n in sorted({low_text, high_text}) if n in wanted]
    return [(str(n), "range") for n in range(low, high + 1) if str(n) in wanted]


def card_number(card: Mapping[str, Any]) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """(the number, its sub-number, the sub-number's basis).

    The sub-number is read from the parser's `munich_sub`, then from the number as the card
    writes it ("1698/1 Aussee 1497/2", "272/8(Hohenfurth 4/13)"): both have basis `stated`.
    The tail of the depot number is a weaker sign, basis `depot_tail`: it disagrees with a
    stated sub-number on about 10% of the cards that give both. A card the catalogue did not parse is
    read from the head of its verbatim number, in the Munich series only: "3041 a u b" in
    another series is not a Munich number."""
    parsed = _text(card.get("munich_no"))
    verbatim = _text(card.get("card_number_verbatim"))
    stated = re.match(r"\d+", _text(card.get("munich_sub")) or "")  # "8(Hohenfurth 4/13)"
    sub = stated.group(0) if stated else None
    head = _LEADING_NUMBER.match(verbatim) if verbatim else None
    if parsed is None and head is not None and str(card.get("series", "")).startswith("munich"):
        parsed = head.group(1)
    if parsed is None:
        return None, None, None
    if "/" in parsed:
        parsed, own = parsed.split("/", 1)
        sub = sub or own
    if sub is None and head is not None and head.group(1) == parsed:
        sub = head.group(2)
    if sub is not None:
        return (parsed, sub, "stated") if sub.isdigit() else (parsed, None, None)
    depot = _text(card.get("depot_no")) or ""
    tail = depot.rsplit("/", 1)[1].strip() if "/" in depot else ""
    return (parsed, tail, "depot_tail") if tail.isdigit() else (parsed, None, None)


def _text(value: Any) -> Optional[str]:
    return None if value is None or value == "" else str(value)


def _year(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(str(value)[:4])
    except ValueError:
        return None


def _qid(uri: Optional[str]) -> Optional[str]:
    return uri.rsplit("/", 1)[-1] if uri else None


def json_lines(data: bytes) -> Iterator[Mapping[str, Any]]:
    for line in data.decode("utf-8").splitlines():
        if line.strip():
            yield json.loads(line)


class Sources:
    """The source files, each read once, with the SHA-256 of the bytes read."""

    def __init__(self, root: Path, creator_labels: Path, size_units: Path) -> None:
        self.root, self.creator_labels, self.size_units = root, creator_labels, size_units
        self.hashes: dict[str, str] = {}
        self._bytes: dict[str, bytes] = {}
        self._rows: dict[str, list[Mapping[str, Any]]] = {}

    def files(self) -> list[tuple[str, Path]]:
        """Every file a run reads, by the key its hash goes under."""
        s = "laptop/sources-mosaic"
        names = [WIKIDATA_ROWS, "records/commons_licences.jsonl",
                 *(key for key, _, _ in NOTICE_FILES), PHOTO_LINKS, SMK_RECORDS, RIJKS_RECORDS, JOCONDE_TABLE,
                 f"{s}/nara/cards/cards.jsonl", f"{s}/out/records/knoedler.jsonl",
                 f"{s}/out/records/goupil.jsonl", f"{s}/out/reference/stock_citation_pairs.jsonl", SALES_TABLE,
                 *(f"{s}/out/records/museum_{m}.jsonl" for m in MUSEUMS)]
        out = [(name, self.root / name) for name in names]
        out += [(f"manifests/{p.name}", p) for p in sorted((self.root / "manifests").glob("*.jsonl"))
                if not p.name.startswith("sample_")]
        out += [(_volume_key(v.name), self.root / _volume_key(v.name)) for v in rbs_entries.VOLUMES]
        out += [(f"{dutch_portal.FEED_FOLDER}/{p.name}", p)
                for p in sorted((self.root / dutch_portal.FEED_FOLDER).glob("page*.xml.gz"))]
        out += document_sources.files(self.root)
        return out + [("creator_labels", self.creator_labels), ("size_units", self.size_units),
                      ("aliu_names", dealer_names.NAMES_PATH)]

    def raw(self, key: str) -> bytes:
        """The bytes of a file as they are on disk, with their hash taken. A file more than one
        reader needs is read once."""
        if key not in self._bytes:
            self._bytes[key] = dict(self.files())[key].read_bytes()
            self.hashes[key] = hashlib.sha256(self._bytes[key]).hexdigest()
        return self._bytes[key]

    def stream(self, key: str) -> Iterator[bytes]:
        """A file in pieces, hashed as they pass. The hash is set only when the file is read to its
        end, so a read that stops early leaves the run with no token."""
        digest = hashlib.sha256()
        with dict(self.files())[key].open("rb") as handle:
            while chunk := handle.read(1 << 20):
                digest.update(chunk)
                yield chunk
        self.hashes[key] = digest.hexdigest()

    def read(self, key: str) -> bytes:
        data = self.raw(key)
        return gzip.decompress(data) if dict(self.files())[key].suffix == ".gz" else data

    def lines(self, key: str) -> Iterator[Mapping[str, Any]]:
        return json_lines(self.read(key))

    def rows(self, key: str) -> list[Mapping[str, Any]]:
        """The lines of a file more than one reader needs, so it is still read once."""
        if key not in self._rows:
            self._rows[key] = list(self.lines(key))
        return self._rows[key]

    def json(self, key: str) -> Any:
        return json.loads(self.read(key).decode("utf-8"))


def _volume_key(name: str) -> str:
    return f"{rbs_entries.TEXT_FOLDER}/{name}.txt"


def _version(entity: str, family: str, issued: str, title: str, term: str,
             values: Iterable[tuple[str, str, Mapping[str, Any]]]) -> DocumentVersion:
    """One record as a version: one block with its title, one named value per item."""
    return DocumentVersion(
        entity=entity, family=family, version=family, issued_at=issued, doc_kind=term, title=title[:300],
        blocks=[DocumentBlock("title", "title", title or family, {})],
        values=[DocumentValue(key=key, name=name, payload={k: v for k, v in payload.items() if v is not None})
                for key, name, payload in values])


@dataclass
class Holdings:
    """Reduced images the downloads produced, and their rights. A path is given only for a
    file that exists when the run reads it."""

    images: Path
    counts: collections.Counter
    by_id: dict[str, dict[str, Any]] = field(default_factory=dict)
    commons: dict[str, str] = field(default_factory=dict)
    held_files: set[str] = field(default_factory=set)
    missing_files: set[str] = field(default_factory=set)

    @classmethod
    def read(cls, src: Sources, counts: collections.Counter) -> "Holdings":
        out = cls(src.root / "images", counts)
        for key, _ in src.files():
            if key.startswith("manifests/"):
                for row in src.lines(key):
                    out.by_id[str(row["id"])] = {"path": row["out"], "rights": row.get("rights")}
        for row in src.lines("records/commons_licences.jsonl"):
            out.commons[str(row["file"])] = str((row.get("licence") or {}).get("LicenseShortName") or "")
        return out

    def held(self, key: str) -> Optional[dict[str, Any]]:
        found = self.by_id.get(key)
        if found is None:
            return None
        if not os.path.exists(self.images / found["path"]):
            self.missing_files.add(found["path"])
            return None
        self.held_files.add(found["path"])
        return found

    def museum(self, museum: str, object_id: str) -> dict[str, Any]:
        return self.held(f"{museum}:{object_id}") or {}

    def card(self, naid: str, images: Iterable[Mapping[str, Any]]) -> list[str]:
        found = (self.held(f"nara:{naid}:{image.get('object_id')}") for image in images)
        return [f["path"] for f in found if f]

    def wikidata(self, image_url: Optional[str]) -> dict[str, Any]:
        if not image_url:
            return {}
        name = urllib.parse.unquote(image_url.rsplit("/", 1)[-1])
        found = self.held("commons:" + name)
        return {"path": found["path"], "rights": self.commons.get(name)} if found else {}


def sizes_cm(found: Iterable[list[str]], counts: collections.Counter) -> list[str]:
    """Each (amount, unit) as centimetres in text; a value in another unit is refused."""
    out: list[str] = []
    for amount, unit in found:
        factor = UNIT_CM.get(unit)
        if factor is None:
            counts["size_values_refused_unit"] += 1
            continue
        if factor != 1.0:
            counts["size_values_converted"] += 1
        centimetres = float(amount) * factor
        if centimetres < SMALLEST_SIDE:
            counts["size_values_refused_too_small"] += 1
            continue
        value = f"{centimetres:g}"
        if value not in out:
            out.append(value)
    return out


def wikidata_statements(src: Sources, holdings: Holdings,
                        counts: collections.Counter) -> dict[tuple[str, str], dict[str, Any]]:
    """(item, number) -> one statement, keeping every label, creator, type and size."""
    found_labels = src.json("creator_labels")
    labels = found_labels["items"]
    counts["creator_items_asked"] = int(found_labels["asked"])
    counts["creator_items_answered"] = len(labels)
    counts["creator_label_batches_failed"] = int(found_labels["failed_batches"])
    units = src.json("size_units")
    counts["size_unit_batches_failed"] = int(units["failed_batches"])
    counts["size_items_asked"] = int(units["asked"])
    counts["size_items_answered"] = len(units["items"])
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for row in src.rows(WIKIDATA_ROWS):
        counts["wikidata_rows"] += 1
        number, qid = _text(row.get("munich")), _qid(row.get("item"))
        if number is None or qid is None:
            counts["wikidata_rows_no_munich_number"] += 1
            continue
        one = found.setdefault((qid, number), {k: [] for k in ("title", "type", "creator", "image")}
                               | {"jdp": None, "mnr": None, "sized": False})
        one["sized"] = one["sized"] or bool(row.get("height") or row.get("width"))
        for key, value in (("title", _text(row.get("label"))), ("type", _qid(row.get("type"))),
                           ("creator", _qid(row.get("creator"))), ("image", _text(row.get("image")))):
            if value and value not in one[key]:
                one[key].append(value)
        for key in ("jdp", "mnr"):
            one[key] = one[key] or row.get(key)
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for (qid, number), one in found.items():
        creators = [c for c in one["creator"] if c not in ANONYMOUS_QIDS]
        counts["creators_anonymous"] += len(one["creator"]) - len(creators)
        counts["creators_without_label"] += sum(c not in labels for c in creators)
        names = sorted({n for c in creators for n in labels.get(c, [])})
        size = (units["items"].get(qid) or {})
        counts["statements_size_with_no_unit_read"] += 1 if one["sized"] and not size else 0
        heights, widths = sizes_cm(size.get("height", []), counts), sizes_cm(size.get("width", []), counts)
        counts["images_after_the_first_not_kept"] += max(0, len(one["image"]) - 1)
        image = holdings.wikidata(one["image"][0] if one["image"] else None)
        others = {k: one[k] for k in ("jdp", "mnr") if one.get(k)}
        out[(qid, number)] = {
            "qid": qid, "number_verbatim": number,
            "object_type": "painting" if PAINTING_QID in one["type"] else (one["type"] or [None])[0],
            "object_types": json.dumps(sorted(one["type"])),
            "title": one["title"][0] if one["title"] else qid,
            "titles_verbatim": json.dumps(one["title"], ensure_ascii=False),
            "creator_qids": json.dumps(creators) if creators else None,
            "creator_name": json.dumps(names, ensure_ascii=False) if names else None,
            "heights_cm": json.dumps(heights) if heights else None,
            "widths_cm": json.dumps(widths) if widths else None,
            "sizes_verbatim": json.dumps(size, sort_keys=True) if size else None,
            "other_ids": json.dumps(others, sort_keys=True) if others else None,
            "image_path": image.get("path"), "image_licence": _text(image.get("rights"))}
    return out


def card_payload(card: Mapping[str, Any], sub: Optional[str], basis: Optional[str], match_kind: str,
                 holdings: Holdings) -> dict[str, Any]:
    images = list(card.get("images") or [])
    text = str(images[0].get("extracted_text") or "") if images else ""
    size = parse_card_size(text)
    naid = str(card["naid"])
    paths = holdings.card(naid, images)
    return {"naid": naid, "series": str(card["series"]),
            "card_number_verbatim": _text(card.get("card_number_verbatim")),
            "sub_number": sub, "sub_basis": basis, "match_kind": match_kind, "depot_name": _text(card.get("depot_name")),
            "object_kind": _text(card.get("classification_key")),
            "classification_verbatim": _text(card.get("classification_verbatim")),
            "subject_verbatim": _text(card.get("subject_verbatim")),
            "height_cm": size[0] if size else None, "width_cm": size[1] if size else None,
            "size_verbatim": size[2] if size else None,
            "card_text": text[:CARD_TEXT_LIMIT] or None,
            "image_paths": json.dumps(paths), "image_licence": NARA_RIGHTS if paths else None}


def _no_number_reason(card: Mapping[str, Any]) -> str:
    series = str(card.get("series", ""))
    if series == "munich_photos":
        return "cards_munich_photos_no_number"
    if not series.startswith("munich"):
        return "cards_other_series_no_number"
    verbatim = str(card.get("card_number_verbatim") or "")
    if verbatim.startswith("USFA"):
        return "cards_munich_usfa_number_only"
    return "cards_munich_mar_number_only" if verbatim.startswith("Mar ") else "cards_munich_number_unread"


def munich_versions(src: Sources, holdings: Holdings,
                    counts: collections.Counter) -> Iterator[DocumentVersion]:
    statements = wikidata_statements(src, holdings, counts)
    wanted = {number_base(n) for _, n in statements}
    counts["numbers_stated"] = len(wanted)
    for (qid, number), payload in sorted(statements.items()):
        counts["stated_number"] += 1
        family = f"wikidata:{qid}:{number}"
        yield _version(f"munich:{number_base(number)}", family, WIKIDATA_ISSUED, payload["title"],
                       "stated_number", [("item", "stated_number", payload)])
    joined: set[str] = set()
    for card in src.lines("laptop/sources-mosaic/nara/cards/cards.jsonl"):
        counts["cards_read"] += 1
        number, sub, basis = card_number(card)
        if number is None:
            counts[_no_number_reason(card)] += 1
            continue
        if _text(card.get("munich_no")) is None:
            counts["cards_number_recovered"] += 1
        hits = card_numbers(number, wanted)
        if not hits:
            counts["cards_number_outside_slice"] += 1
            continue
        counts["cards_joined"] += 1
        for base, match_kind in hits:
            payload = card_payload(card, sub, basis, match_kind, holdings)
            counts["property_card"] += 1
            counts[f"property_card_{match_kind}"] += 1
            counts["property_card_with_size"] += 1 if payload["height_cm"] else 0
            joined.add(base)
            yield _version(f"munich:{base}", f"card:{card['naid']}", RECORDS_ISSUED,
                           str(card.get("title_verbatim") or card["naid"]), "property_card",
                           [("card", "property_card", payload)])
    counts["numbers_with_no_card_read"] = len(wanted - joined)


def _painting(museum: str, attrs: Mapping[str, Any], holdings: Holdings) -> dict[str, Any]:
    object_id = str(attrs["object_id"])
    image = holdings.museum(museum, object_id)
    return {"object_id": object_id, "institution": str(attrs["institution"]),
            "accession_number": _text(attrs.get("accession_number")),
            "title": str(attrs.get("title") or object_id),
            "artist_names": json.dumps(attrs.get("artist_names") or [], ensure_ascii=False),
            "height_cm": _text(attrs.get("height_cm")), "width_cm": _text(attrs.get("width_cm")),
            "dimensions_verbatim": _text(attrs.get("dimensions")),
            "made_year": _year(attrs.get("end_year")),
            "acquisition_year": _year(attrs.get("acquisition_year")),
            "provenance_verbatim": (_text(attrs.get("provenance_text")) or "")[:PROVENANCE_LIMIT] or None,
            "image_path": image.get("path"), "image_licence": _text(image.get("rights"))}


def event_years(attrs: Mapping[str, Any]) -> tuple[Optional[int], Optional[int], Optional[str]]:
    """(start, end, the rule when a cleaning applied). The parsed records store a person's life
    dates as the event's date: "(1871-1964; born Emily Crane)" gives 1871-1964. Such a span is
    replaced by the years outside brackets, or by nothing. A span of 30 years or fewer, or one
    beside a dealer or gallery, is a holding and is kept: "(M. Knoedler & Co., 1929-1934)"."""
    start, end = _year(attrs.get("start_year")), _year(attrs.get("end_year"))
    if start is None or end is None or start >= end:
        return start, end, None
    text = str(attrs.get("text") or "")
    if end - start <= LONGEST_NOT_A_LIFE or attrs.get("party_role") == "dealer":
        return start, end, None
    life = any(str(start) in part and str(end) in part and not _BUSINESS.search(part)
               for part in _BRACKETS.findall(text))
    if not life:
        return start, end, None
    years = [int(y) for y in _YEAR.findall(_BRACKETS.sub(" ", text))]
    return (min(years), max(years), "life-dates-removed-1") if years else (None, None, "life-dates-removed-1")


def _event(attrs: Mapping[str, Any], counts: collections.Counter) -> dict[str, Any]:
    start, end, rule = event_years(attrs)
    if rule:
        counts["events_life_dates_removed"] += 1
    return {"sequence": int(attrs["sequence"]), "event_type": _text(attrs.get("event_type")),
            "party_name": _text(attrs.get("party_name")), "party_role": _text(attrs.get("party_role")),
            "start_year": start, "end_year": end, "date_rule": rule,
            "stored_years": f"{attrs.get('start_year')}-{attrs.get('end_year')}" if rule else None,
            "date_qualifier": _text(attrs.get("date_qualifier")),
            "place_text": _text(attrs.get("place_text")),
            "uncertain": bool(attrs.get("uncertain")),
            "names_dealer": bool(attrs.get("names_knoedler") or attrs.get("names_goupil")),
            "text_verbatim": str(attrs["text"])}


def ledger_entries(src: Sources, wanted: set[str], counts: collections.Counter) -> dict[str, dict[str, Any]]:
    """The entries museums cite. A citation names only Getty's number, so one that Getty gives to two
    different entries cannot say which is meant: neither is taken, and it is counted."""
    out: dict[str, dict[str, Any]] = {}
    for name in ("knoedler", "goupil"):
        for row in src.lines(f"laptop/sources-mosaic/out/records/{name}.jsonl"):
            counts[f"{name}_rows_read"] += 1
            attrs = row.get("attrs") or {}
            key = attrs.get("pi_record_no")
            if row.get("subtype") == "stock_book_entry" and key in wanted:
                if attrs.get("pi_record_no_repeated"):
                    counts["ledger_entries_left_out_number_repeated"] += 1
                    continue
                out[str(key)] = attrs
    return out


def museum_versions(src: Sources, holdings: Holdings,
                    counts: collections.Counter) -> Iterator[DocumentVersion]:
    records = "laptop/sources-mosaic/out"
    pairs: dict[tuple[str, str], list[Mapping[str, Any]]] = collections.defaultdict(list)
    for pair in src.lines(f"{records}/reference/stock_citation_pairs.jsonl"):
        counts["citations_read"] += 1
        if pair.get("status") == "artist_agrees" and pair.get("entry_count") == 1:
            pairs[(str(pair["museum"]), str(pair["museum_object_key"]))].append(pair)
        else:
            why = pair.get("status") if pair.get("status") != "artist_agrees" else "several_entries"
            counts[f"citations_left_out_{why}"] += 1
    entries = ledger_entries(src, {p["entry_keys"][0] for ps in pairs.values() for p in ps}, counts)
    for museum in MUSEUMS:
        rows = list(src.lines(f"{records}/records/museum_{museum}.jsonl"))
        events: dict[str, list[Mapping[str, Any]]] = collections.defaultdict(list)
        for row in rows:
            counts["museum_rows_read"] += 1
            if row.get("subtype") == "provenance_event":
                events[str(row["attrs"]["object_id"])].append(row["attrs"])
            elif row.get("subtype") != "museum_object":
                counts["museum_rows_other_kind"] += 1
        for row in rows:
            if row.get("subtype") != "museum_object":
                continue
            attrs = row["attrs"]
            made = _year(attrs.get("end_year"))
            object_id = str(attrs["object_id"])
            if made is None or made > LAST_MADE_YEAR:
                counts["paintings_left_out_made_later_or_undated"] += 1
                counts["events_left_out_with_their_painting"] += len(events.pop(object_id, []))
                continue
            counts["museum_painting"] += 1
            entity = f"museum:{museum}:{object_id}"
            seen: set[int] = set()
            values: list[tuple[str, str, Mapping[str, Any]]] = [
                ("painting", "museum_painting", _painting(museum, attrs, holdings))]
            for event in events.pop(object_id, []):
                if int(event["sequence"]) in seen:
                    counts["events_left_out_repeated_sequence"] += 1
                    continue
                seen.add(int(event["sequence"]))
                counts["ownership_event"] += 1
                values.append((f"ev{event['sequence']}", "ownership_event", _event(event, counts)))
            yield _version(entity, f"catalogue:{object_id}", RECORDS_ISSUED, str(attrs.get("title") or object_id),
                           "museum_painting", values)
            cited: set[str] = set()
            for pair in pairs.pop((museum, object_id), []):
                key = pair["entry_keys"][0]
                entry = entries.get(key)
                if entry is None:
                    counts["citations_left_out_entry_not_found"] += 1
                    continue
                if key in cited:  # the museum cites one entry twice
                    counts["citations_left_out_cited_again"] += 1
                    continue
                cited.add(key)
                counts["ledger_entry"] += 1
                yield _version(entity, f"ledger:{key}", RECORDS_ISSUED, f"{entry.get('dealer')} {key}",
                               "ledger_entry", [("entry", "ledger_entry", {
                                   "entry_key": key, "dealer": str(entry.get("dealer")),
                                   "title": _text(entry.get("title")), "cited_text": _text(pair.get("cited_text")),
                                   "entry_year": _year(entry.get("entry_date_year")),
                                   "sale_year": _year(entry.get("sale_date_year")),
                                   "price_amount": _text(entry.get("price_amount_verbatim")),
                                   "price_currency": _text(entry.get("price_currency")),
                                   "purchase_amount": _text(entry.get("purchase_amount_verbatim")),
                                   "purchase_currency": _text(entry.get("purchase_currency")),
                                   "page_image_url": _text(entry.get("page_image_url"))})])
        counts["events_left_out_no_painting"] += sum(len(v) for v in events.values())
    counts["citations_left_out_painting_not_read"] += sum(len(v) for v in pairs.values())


def more_museum_versions(src: Sources, holdings: Holdings,
                         counts: collections.Counter) -> Iterator[DocumentVersion]:
    """The SMK, Rijksmuseum and Joconde paintings, through the same code as the other museums and
    under the same rule: a painting with no making date, or one after 1945, is left out and counted."""
    sources: tuple[tuple[str, Iterable[Any]], ...] = (
        ("smk", (museum_records.read_smk(r, counts) for r in src.lines(SMK_RECORDS))),
        ("rijks", (museum_records.read_rijks(r, counts) for r in src.lines(RIJKS_RECORDS))),
        ("joconde", museum_records.read_joconde(src.stream(JOCONDE_TABLE), counts)))
    for museum, readings in sources:
        seen: set[str] = set()
        for reading in readings:
            if reading is None:
                continue
            attrs, events = reading
            made = _year(attrs.get("end_year"))
            if made is None or made > LAST_MADE_YEAR:
                counts[f"{museum}_left_out_no_making_date" if made is None else f"{museum}_left_out_latest_date_after_1945"] += 1
                continue
            object_id = str(attrs["object_id"])
            if object_id in seen:
                counts[f"{museum}_left_out_repeated"] += 1
                continue
            seen.add(object_id)
            counts[f"{museum}_painting"] += 1
            history = attrs.get("provenance_text") or ""
            counts[f"{museum}_provenance_cut"] += 1 if len(history) > PROVENANCE_LIMIT else 0
            counts[f"{museum}_title_blank"] += 1 if not attrs.get("title") else 0
            counts[f"{museum}_with_ownership_text"] += 1 if history else 0
            painting = _painting(museum, attrs, holdings)
            painting["image_licence"] = painting["image_licence"] or (attrs.get("rights") if painting["image_path"] else None)
            painting |= {key: attrs.get(key) for key in ("size_basis", "made_verbatim", "acquisition_verbatim")}
            values: list[tuple[str, str, Mapping[str, Any]]] = [("painting", "museum_painting", painting)]
            for event in events:
                counts[f"{museum}_ownership_event"] += 1
                values.append((f"ev{event['sequence']}", "ownership_event", _event(event, counts)))
            yield _version(f"museum:{museum}:{object_id}", f"catalogue:{object_id}", MUSEUM_FILES_ISSUED,
                           str(attrs.get("title") or object_id), "museum_painting", values)


def mnr_statements(src: Sources, counts: collections.Counter) -> dict[str, set[tuple[str, str]]]:
    """MNR record -> each (item, Munich number) Wikidata states for it. Wikidata writes most
    records as the notice's ref, a few in lower case or with a space."""
    found: dict[str, set[tuple[str, str]]] = collections.defaultdict(set)
    for row in src.rows(WIKIDATA_ROWS):
        ref, number, qid = _text(row.get("mnr")), _text(row.get("munich")), _qid(row.get("item"))
        if ref and number and qid:
            found[re.sub(r"\s", "", ref).upper()].add((qid, number))
    counts["mnr_records_with_a_stated_number"] = len(found)
    return found


def notice_versions(src: Sources, counts: collections.Counter) -> Iterator[DocumentVersion]:
    """Each real notice, its extracted numbers, and Wikidata's statements for its MNR record. A
    saved page that says it was not found is dropped and counted. A cut-off file is counted too."""
    stated = mnr_statements(src, counts)
    seen: set[str] = set()
    for key, collection, name in NOTICE_FILES:
        for row in pop_notices.read_lines(src.raw(key), counts, name):
            counts[f"{name}_read"] += 1
            ref, page = str(row["ref"]), str(row.get("html") or "")
            if not pop_notices.is_real(page):
                counts[f"{name}_not_found"] += 1
                continue
            if ref in seen:
                counts[f"{name}_repeated"] += 1
                continue
            seen.add(ref)
            notice = pop_notices.read_notice(ref, page)
            history = notice["provenance_verbatim"] or ""
            counts["notices_provenance_cut"] += 1 if len(history) > PROVENANCE_LIMIT else 0
            counts["french_notice"] += 1
            counts[f"french_notice_{collection}"] += 1
            counts["notice_number"] += len(notice["numbers"])
            counts["notices_with_a_number"] += 1 if notice["numbers"] else 0
            entity = f"notice:{ref}"
            values: list[tuple[str, str, Mapping[str, Any]]] = [("notice", "french_notice", {
                "ref": ref, "collection": collection, "title": notice["title"] or ref,
                "artist_verbatim": notice["artist_verbatim"],
                "inventory_number": notice["inventory_number"],
                "dimensions_verbatim": notice["dimensions_verbatim"],
                "provenance_verbatim": history[:PROVENANCE_LIMIT] or None})]
            values += [(f"n{i}", "notice_number", n) for i, n in enumerate(notice["numbers"])]
            yield _version(entity, f"pop:{ref}", NOTICES_ISSUED, notice["title"] or ref, "french_notice", values)
            for qid, number in sorted(stated.get(ref.upper(), ())):
                counts["mnr_statement"] += 1
                yield _version(entity, f"wikidata:{qid}:{number}", WIKIDATA_ISSUED, f"{qid} {number}",
                               "mnr_statement", [("statement", "mnr_statement", {
                                   "qid": qid, "ref": ref, "number_verbatim": number})])
    counts["mnr_records_stated_with_no_notice_read"] = sum(ref not in seen for ref in stated)


def _held_photo(src: Sources, path: Optional[str], counts: collections.Counter) -> Optional[str]:
    """The path of a photo, only when the file exists."""
    if path and os.path.exists(src.root / "images" / path):
        counts["photo_link_images_held"] += 1
        return path
    counts["photo_link_images_not_held"] += 1
    return None


def photo_link_versions(src: Sources, counts: collections.Counter) -> Iterator[DocumentVersion]:
    """Each photo link, under the Munich number it names. A link whose item does not state that
    number is left out and counted: it would name a number nothing else here vouches for."""
    stated = {(q, str(row.get("munich"))) for row in src.rows(WIKIDATA_ROWS) if (q := _qid(row.get("item")))}
    seen: set[tuple[str, str]] = set()
    for link in src.json(PHOTO_LINKS):
        counts["photo_links_read"] += 1
        qid = str(link["q"])
        for number in link["number"]:
            if (qid, number) not in stated:
                counts["photo_links_left_out_number_not_stated"] += 1
                continue
            if (qid, number) in seen:
                counts["photo_links_left_out_repeated"] += 1
                continue
            seen.add((qid, number))
            front, back = _held_photo(src, link.get("front"), counts), _held_photo(src, link.get("back"), counts)
            counts["photo_link"] += 1
            yield _version(f"munich:{number_base(number)}", f"photo-link:{qid}:{number}", PHOTO_LINKS_ISSUED,
                           f"Photo link {qid} {number}: {PHOTO_LINK_LABEL}", "photo_link", [("link", "photo_link", {
                               "qid": qid, "number_verbatim": number, "label": PHOTO_LINK_LABEL,
                               "front_path": front, "back_path": back,
                               "image_licence": NARA_RIGHTS if front or back else None,
                               "match_score": str(link["score"]), "score_group": str(link["group"]),
                               "read_numbers": json.dumps(link["read"]), "reader_sample": str(link["from"])})])


def loss_entries(src: Sources, counts: collections.Counter) -> list[dict[str, Any]]:
    """Every entry of the French loss list. The saved text is read as UTF-8 with no repair."""
    texts = {v.name: src.raw(_volume_key(v.name)).decode("utf-8") for v in rbs_entries.VOLUMES}
    return list(rbs_entries.read_all(texts, counts))


def loss_entry_versions(entries: Iterable[Mapping[str, Any]], counts: collections.Counter) -> Iterator[DocumentVersion]:
    """One version per entry, each with its citation and its label as a claim."""
    for entry in entries:
        counts["loss_entry"] += 1
        payload = {**entry, "photo_mark": entry.get("photo_mark"), "raw_cut": bool(entry.get("raw_cut")),
                   "pdf_page": str(entry["pdf_page"]), "source_page": rbs_entries.SOURCE_PAGE, "source_file": f"{rbs_entries.SOURCE_FILES}{entry['volume']}.pdf",
                   "licence": rbs_entries.LICENCE, "claim_label": rbs_entries.CLAIM_LABEL}
        yield _version(entry["ref"], "entry", LOSS_FILES_ISSUED, str(entry.get("title_verbatim") or entry["ref"]), "loss_entry",
                       [("entry", "loss_entry", payload)])


def portal_versions(src: Sources, counts: collections.Counter) -> Iterator[DocumentVersion]:
    """One version per record of the Dutch portal's feed, with its timeline steps."""
    keys = [key for key, _ in src.files() if key.startswith(dutch_portal.FEED_FOLDER)]
    if not keys:
        raise RecordsError(f"no feed pages under {dutch_portal.FEED_FOLDER}")
    for record, steps in dutch_portal.read_pages((src.raw(key) for key in keys), counts):
        counts["portal_record"] += 1
        counts["portal_step"] += len(steps)
        payload = {**record, **{k: json.dumps(record[k], ensure_ascii=False) if record[k] else None
                                for k in ("creator_names", "creator_roles", "material", "declarations")},
                   "steps": str(len(steps))}
        values: list[tuple[str, str, Mapping[str, Any]]] = [("record", "portal_record", payload)]
        values += [(f"s{step['step_no']}", "portal_step",
                    step | {"record_id": record["record_id"], "feed": record["feed"], "terms": record["terms"]}) for step in steps]
        yield _version(f"portal:{record['record_id']}", "record", LOSS_FILES_ISSUED,
                       str(record.get("title") or record["record_id"]), "portal_record", values)


def loss_match_versions(versions: Iterable[DocumentVersion], entries: Iterable[Mapping[str, Any]],
                        counts: collections.Counter) -> Iterator[DocumentVersion]:
    """One version per MNR notice and museum painting, with what it met on the loss list."""
    index = loss_match.Index(entries, counts)
    for subject in loss_match.subjects_of(versions):
        result = loss_match.check(subject, index)
        found = len(result["candidates"])
        counts["loss_match_record"] += 1
        outcome = "could_not_check" if result["why_not"] else "possible_match" if found else "no_match"
        counts[f"loss_match_{subject.kind}_{outcome}"] += 1
        counts["loss_match_held_before_war"] += 1 if result["held_before_war"] else 0
        counts["loss_candidates_found"] += found
        counts["loss_candidates_kept"] += min(found, loss_match.MAX_CANDIDATES)
        yield _version(f"loss-check:{subject.kind}:{subject.ref}", "loss-check", LOSS_FILES_ISSUED,
                       f"Loss-list check of {subject.ref}", "loss_match_record", loss_match.check_payload(result))


def sale_versions(src: Sources, counts: collections.Counter) -> Iterator[DocumentVersion]:
    """One version per auction lot and per sale, under the sale's entity. The value names are their own,
    so the owner index, the ownership records, loss matching and the pack read none of them."""
    for kind, attrs in sale_records.read_sales(src.stream(SALES_TABLE), counts):
        key = str(attrs["key"])
        if kind == sale_records.LOT:
            yield _version(f"sale:{attrs['catalog_number']}", f"lot:{key}", RECORDS_ISSUED,
                           str(attrs.get("title_display") or key), kind, [("lot", kind, attrs)])
        else:
            yield _version(f"sale:{key}", f"sale:{key}", RECORDS_ISSUED, sale_records.sale_title(attrs), kind, [("sale", kind, attrs)])


@dataclass
class Reading:
    versions: list[DocumentVersion]
    counts: collections.Counter
    #: key -> SHA-256 of the bytes read, for every file of ``Sources.files``.
    hashes: dict[str, str]


def promoted_open_museum_versions(
    src: Sources, holdings: Holdings, counts: collections.Counter
) -> Iterator[DocumentVersion]:
    """Promote pre-1946 paintings from NGA, Mia, Smithsonian, and Yale LUX open-data folders
    when present under ``src.root``, using the exact same rules as ``more_museum_versions``."""
    seen: dict[str, set[str]] = collections.defaultdict(set)
    for museum, (attrs, events) in open_museum_promotion.iter_promoted_open_museums(src.root, counts):
        made = _year(attrs.get("end_year"))
        if made is None or made > LAST_MADE_YEAR:
            counts[f"{museum}_left_out_no_making_date" if made is None else f"{museum}_left_out_latest_date_after_1945"] += 1
            continue
        object_id = str(attrs["object_id"])
        if object_id in seen[museum]:
            counts[f"{museum}_left_out_repeated"] += 1
            continue
        seen[museum].add(object_id)
        counts[f"{museum}_painting"] += 1
        history = attrs.get("provenance_text") or ""
        counts[f"{museum}_provenance_cut"] += 1 if len(history) > PROVENANCE_LIMIT else 0
        counts[f"{museum}_with_ownership_text"] += 1 if history else 0
        painting = _painting(museum, attrs, holdings)
        painting["image_licence"] = painting["image_licence"] or (attrs.get("rights") if painting["image_path"] else None)
        painting |= {key: attrs.get(key) for key in ("size_basis", "made_verbatim", "acquisition_verbatim")}
        values: list[tuple[str, str, Mapping[str, Any]]] = [("painting", "museum_painting", painting)]
        for event in events:
            counts[f"{museum}_ownership_event"] += 1
            values.append((f"ev{event['sequence']}", "ownership_event", _event(event, counts)))
        yield _version(
            f"museum:{museum}:{object_id}",
            f"catalogue:{object_id}",
            MUSEUM_FILES_ISSUED,
            str(attrs.get("title") or object_id),
            "museum_painting",
            values,
        )


def _iter_jsonl_file(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def optional_archive_versions(root: Path, counts: collections.Counter) -> Iterator[DocumentVersion]:
    """Ingest optional supplemental archive snapshots (DHM Linz/CCP, Heidelberg German Sales,
    LostArt.de, ERR cards) when their JSONL exports exist under ``root/records/``."""
    rec_dir = root / "records"
    dhm_linz_dir = rec_dir / "dhm_linz"
    if (dhm_linz_dir / "index.jsonl").is_file():
        yield from dhm_databases.load_dhm_versions(
            database="dhm_linz",
            index_path=dhm_linz_dir / "index.jsonl",
            pages_dir=dhm_linz_dir / "raw",
            counts=counts,
        )
    elif (rec_dir / "dhm_linz.jsonl").is_file():
        yield from dhm_databases.load_dhm_jsonl_versions(
            database="dhm_linz",
            rows=_iter_jsonl_file(rec_dir / "dhm_linz.jsonl"),
            counts=counts,
        )
    dhm_ccp_dir = rec_dir / "dhm_ccp"
    if (dhm_ccp_dir / "index.jsonl").is_file():
        yield from dhm_databases.load_dhm_versions(
            database="dhm_ccp",
            index_path=dhm_ccp_dir / "index.jsonl",
            pages_dir=dhm_ccp_dir / "raw",
            counts=counts,
        )
    elif (rec_dir / "dhm_ccp.jsonl").is_file():
        yield from dhm_databases.load_dhm_jsonl_versions(
            database="dhm_ccp",
            rows=_iter_jsonl_file(rec_dir / "dhm_ccp.jsonl"),
            counts=counts,
        )
    heidelberg = rec_dir / "heidelberg_sales.jsonl"
    if heidelberg.is_file():
        yield from heidelberg_sales.load_heidelberg_versions(_iter_jsonl_file(heidelberg), counts)
    lostart = rec_dir / "lostart_de.jsonl"
    if lostart.is_file():
        yield from lostart_de.load_lostart_versions(_iter_jsonl_file(lostart), counts)
    err_jsonl = rec_dir / "err_cards.jsonl"
    if err_jsonl.is_file():
        for row in _iter_jsonl_file(err_jsonl):
            card_id = str(row.get("card_id") or "").strip()
            if not card_id:
                continue
            counts["err_card_from_jsonl"] += 1
            yield _version(
                f"err:{card_id}",
                f"card:{card_id}",
                RECORDS_ISSUED,
                str(row.get("title") or card_id),
                "err_card",
                [("card", "err_card", row)],
            )


def read_all(
    data_root: str | Path,
    creator_labels: str | Path,
    size_units: str | Path,
    *,
    promote_open_museums: bool = False,
    promote_rulings: bool = False,
) -> Reading:
    src = Sources(Path(data_root), Path(creator_labels), Path(size_units))
    counts: collections.Counter = collections.Counter()
    holdings = Holdings.read(src, counts)
    versions = list(munich_versions(src, holdings, counts))
    versions.extend(museum_versions(src, holdings, counts))
    versions.extend(more_museum_versions(src, holdings, counts))
    if promote_open_museums:
        versions.extend(promoted_open_museum_versions(src, holdings, counts))
    versions.extend(notice_versions(src, counts))
    versions.extend(photo_link_versions(src, counts))
    versions.extend(ownership.ownership_versions(list(versions), src.lines, src.raw("aliu_names"), counts))
    entries = loss_entries(src, counts)
    versions.extend(loss_match_versions(list(versions), entries, counts))
    versions.extend(loss_entry_versions(entries, counts))
    versions.extend(portal_versions(src, counts))
    versions.extend(sale_versions(src, counts))
    held_docs = list(document_sources.document_versions(src.root, src.hashes, counts))
    versions.extend(held_docs)
    if promote_rulings:
        versions.extend(ruling_links.promote_ruling_versions(held_docs, counts))
    versions.extend(optional_archive_versions(src.root, counts))
    counts["images_held"] = len(holdings.held_files)
    counts["images_listed_not_held"] = len(holdings.missing_files)
    summary = {k: counts[k] for k in sorted(counts)}
    versions.append(DocumentVersion(
        entity="provenance:read", family="read_summary", version="read_summary", issued_at=WIKIDATA_ISSUED,
        doc_kind="read_summary", title="Records read and left out",
        blocks=[DocumentBlock("counts", "counts", json.dumps(summary, sort_keys=True), {})],
        values=[DocumentValue(key="counts", name="read_counts", payload=summary)]))
    return Reading(versions, counts, src.hashes)


def save_snapshot(reading: Reading, path: str | Path) -> None:
    """Write what a run read, so the items come from the same read as the versions, file
    existence included. The bytes are fixed by the content: no time goes in."""
    body = json.dumps({"versions": [dataclasses.asdict(v) for v in reading.versions],
                       "counts": dict(reading.counts)}, sort_keys=True, ensure_ascii=False)
    target = Path(path)
    temporary = target.with_suffix(".part")
    temporary.write_bytes(gzip.compress(body.encode("utf-8"), compresslevel=1, mtime=0))
    os.replace(temporary, target)


def load_snapshot(data: bytes) -> list[DocumentVersion]:
    """The versions of a snapshot, from its bytes."""
    versions = []
    for raw in json.loads(gzip.decompress(data).decode("utf-8"))["versions"]:
        known = {f.name for f in dataclasses.fields(DocumentVersion)}
        kept = {k: v for k, v in raw.items() if k in known and k not in ("blocks", "values")}
        versions.append(DocumentVersion(**kept, blocks=[DocumentBlock(**b) for b in raw["blocks"]],
                                        values=[DocumentValue(**v) for v in raw["values"]]))
    return versions
