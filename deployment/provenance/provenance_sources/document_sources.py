"""Read the held text sources into document versions: rulings, reports, lists and archive units.
No database and no network.

Each source is read from the folder the fetch wrote under ``records/``, with the fetch's own log
for the address of each file. Every document keeps its text as written, in blocks, and the
licence or terms note of its folder's ``NOTE.md``. Nothing here is a fact about a painting: the
value names are their own, so the ownership records, the owner index, loss matching and the pack
read none of them.

Sources and their entities:

* ``uk_sap:<media id>``: one UK Spoliation Advisory Panel report, from the text of its PDF. A
  print and an accessible copy of one report are two files with two media ids, and stay two.
* ``nl_rc:<Dutch path>``: one Dutch Restitutions Committee advice. The Dutch page is the family
  ``nl`` and the English page the family ``en`` of one entity, joined by the language link each
  page carries.
* ``at_beirat:<file stem>``: one Austrian advisory board decision; an English version, the file
  ending ``_englisch`` or ``_english``, is the family ``en`` beside the German ``de``.
* ``de_bk:<file id>``: one German Advisory Commission recommendation.
* ``aliu:<file stem>`` and ``buehrle:<file stem>``: one report each.
* ``ru_lostart:page:<file>`` for each saved catalogue page, and ``ru_lostart:object:<card id>``
  for each object a page lists. A page shown both in parts and whole lists an object twice; the
  first is read and the repeat counted.
* ``na_snk:<unit path>``: one description unit of the Dutch archive inventory 2.08.42, by the
  path of unit numbers from the top; ``na_snk:inventory`` holds the inventory's own description.
* ``nepip:<museum>|<accession number>``: one row of the NEPIP list, the family its row number.
* ``openartdata:page`` and ``openartdata:<country>:<name>``: the red-flag page and each name on it.
* ``getty-sale:<catalogue number>``: Getty's sale description (family ``description``) and each
  copy of the catalogue (family ``copy:<owner>:<copy>:<n>``).

Where a ruling names an NK number, a Munich number or an inventory number, the number is kept as
the value ``ruling_number`` with the words around it. It is read from the text by pattern and is
an extraction: it joins no other entity.

A PDF is not read for text here: the text was taken from it when it was fetched. A PDF is hashed
only to find its address in the fetch log. A PDF with no text file is left out and counted.
"""
from __future__ import annotations

import collections
import csv
import gzip
import hashlib
import html
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Optional

from okg.substrate.library.sources.document_versions import DocumentBlock, DocumentValue, DocumentVersion

#: When the folders were fetched (each NOTE.md says 2026-11-06) and when Getty's tables were saved.
FETCHED = "2026-11-06T00:00:00Z"
GETTY_SAVED = "2026-10-13T00:00:00Z"
RECORDS = "records"
LOGS = "logs/b3"
#: Source folder -> (its fetch log, the doc kind of its documents).
PDF_SOURCES = {
    "uk_sap": ("sap", "uk_panel_report"),
    "at_beirat": ("at_besch", "at_board_decision"),
    "de_bk": ("de_bk", "de_commission_recommendation"),
    "aliu": ("aliu", "aliu_report"),
    "buehrle": ("buehrle", "buehrle_report"),
}
#: The folder that holds each source's PDFs.
PDF_FOLDER = {"de_bk": "rec"}
#: Rulings: their numbers are read.
RULINGS = {"uk_sap", "nl_rc", "at_beirat", "de_bk"}
RU_LOG = f"{LOGS}/ru.jsonl"
RU_SITE = "https://www.lostart.ru"
NA_SNK_XML = f"{RECORDS}/na_snk/2.08.42.xml"
NA_SNK_URL = "https://www.nationaalarchief.nl/onderzoeken/archief/2.08.42/download/xml"
NEPIP_XLSX = f"{RECORDS}/nepip/NEPIP-list.xlsx"
NEPIP_URL = "https://www.aam-us.org/wp-content/uploads/2024/07/NEPIP-list.xlsx"
OAD_PAGE = f"{RECORDS}/openartdata/red-flag-names.html"
OAD_URL = "https://www.openartdata.org/p/red-flag-names-from-art-looting.html"
#: Lines of the page that continue the entry above them, found by reading every line that does not open
#: with a name: the page breaks these two entries with a line break.
OAD_CONTINUATIONS = ("Dealer, reported to have received", "Reported responsible for looting of collections in Poznan")
GETTY = f"{RECORDS}/getty/raw"
GETTY_DESCRIPTIONS = f"{GETTY}/sales_descriptions.csv"
GETTY_COPIES = f"{GETTY}/sales_catalogs_info.csv"
GETTY_README = f"{GETTY}/sales_catalogs.README.md"
#: The Getty folder has no NOTE.md: its terms are the sales catalogues README's licence sentence.
GETTY_LICENCE_WORDS = "The Sales Catalogs dataset is offered under the Creative Commons"
#: The columns of the catalogue-copy table that have a name; the rest of its 999 are blank.
GETTY_COPY_COLUMNS = 6
#: Every source folder this module reads, so a missing one is counted, not silent.
FOLDERS = ("uk_sap", "nl_rc", "at_beirat", "de_bk", "aliu", "buehrle", "ru_lostart", "na_snk", "nepip",
           "openartdata", "getty")
#: The NEPIP sheet's columns, as its header row writes them.
NEPIP_COLUMNS = ("Museum_Name", "Accession_num", "Artist", "Nationality", "Place", "Title", "Type", "Description",
                 "URL", "Status", "Create_dte", "Update_dte")
#: Every count this module keeps starts with this.
COUNT_PREFIX = "doc_"
#: The words kept around a number: this many characters each side.
CONTEXT = 150
#: Language tails of an Austrian file stem.
_AT_ENGLISH = re.compile(r"_(?:englisch|english)$", re.I)
_PAGE_MARK = re.compile(r"^\[page (\d+)\]$", re.M)
#: NK 1759, NK1759, NK 2365a. A range writes its first number.
_NK = re.compile(r"\b(NK)[\s.-]?(\d{1,5}[A-Za-z]?)\b")
_MUNICH = re.compile(r"(Mü(?:nchener|nchner|nchen)?[\s.-]*(?:Nr|Nummer|No)\.?|Munich\s+(?:no\.|No\.|number|Nr\.?)|Münchener\s+Nummer)"
                     r"\s*:?\s*(\d{1,6}(?:/\d{1,4})?)\b")
_INVENTORY = re.compile(r"(?i)(Inv(?:entar)?\.?\s*-?\s*(?:Nr|No|nº|n°)\.?|inventory\s+(?:no\.|number)|inventaris(?:nummer|nr\.?)"
                        r"|Inventarnummer|inv\.\s*nr\.?|inv\.\s*no\.?)\s*:?\s*([A-Z]{0,5}[\s.-]?\d[\w./-]{0,20})")
_TRAIL = ".,;:/-"


class DocumentsError(ValueError):
    """A source file that cannot be read as this module expects."""


def _glob(root: Path, folder: str, pattern: str) -> list[tuple[str, Path]]:
    return [(f"{folder}/{p.name}", p) for p in sorted((root / folder).glob(pattern)) if p.is_file()]


def files(root: Path) -> list[tuple[str, Path]]:
    """Every file this module reads, by the key its hash goes under. A folder that is absent adds none."""
    out: list[tuple[str, Path]] = []
    for name in FOLDERS:
        if name != "getty":
            out += _glob(root, f"{RECORDS}/{name}", "NOTE.md")
    for name in PDF_SOURCES:
        out += _glob(root, f"{RECORDS}/{name}/text", "*.txt")
        out += _glob(root, f"{RECORDS}/{name}/{PDF_FOLDER.get(name, 'pdf')}", "*")
    out += _glob(root, f"{RECORDS}/nl_rc/html", "*.html.gz")
    out += _glob(root, f"{RECORDS}/ru_lostart/html", "*.html.gz")
    for key in (NA_SNK_XML, NEPIP_XLSX, OAD_PAGE, GETTY_DESCRIPTIONS, GETTY_COPIES, GETTY_README):
        if (root / key).is_file():
            out.append((key, root / key))
    for log, _ in PDF_SOURCES.values():
        out += _glob(root, LOGS, f"{log}.jsonl")
    out += _glob(root, LOGS, "ru.jsonl")  # the Dutch pages name their own address, so nl_rc.jsonl is not read
    return out


class Reader:
    """Reads files by key, hashing each, and keeps no bytes: these files are read once each."""

    def __init__(self, root: Path, hashes: dict[str, str]) -> None:
        self.root, self.hashes = root, hashes
        self.paths = dict(files(root))

    def has(self, key: str) -> bool:
        return key in self.paths

    def keys(self, prefix: str) -> list[str]:
        return sorted(k for k in self.paths if k.startswith(prefix))

    def bytes(self, key: str) -> bytes:
        data = self.paths[key].read_bytes()
        self.hashes[key] = hashlib.sha256(data).hexdigest()
        return data

    def text(self, key: str) -> str:
        data = self.bytes(key)
        return (gzip.decompress(data) if key.endswith(".gz") else data).decode("utf-8")


def clean(text: str, counts: collections.Counter, name: str) -> str:
    """Text a version can hold: a NUL becomes U+FFFD, counted."""
    found = text.count("\x00")
    if found:
        counts[f"{name}_nul_characters_replaced"] += found
    return text.replace("\x00", "\ufffd")


def note(reader: Reader, folder: str) -> dict[str, str]:
    """The folder's NOTE.md lines: its address, date, licence wording and care."""
    key = f"{RECORDS}/{folder}/NOTE.md"
    if not reader.has(key):
        raise DocumentsError(f"no NOTE.md for {folder}: its terms cannot be stated")
    out: dict[str, str] = {}
    for line in reader.text(key).splitlines():
        for label, field in (("URL:", "source_url"), ("Date read and fetched:", "fetched"),
                             ("Licence wording:", "licence_note"), ("Evidence level and care:", "terms_care")):
            if line.startswith(label):
                out[field] = line[len(label):].strip()
    if "licence_note" not in out:
        raise DocumentsError(f"NOTE.md for {folder} states no licence wording")
    return out


def pages(text: str) -> list[DocumentBlock]:
    """The text in blocks, one per ``[page N]`` mark the text extraction wrote, or one block."""
    marks = list(_PAGE_MARK.finditer(text))
    if not marks:
        return [DocumentBlock("text", "text", text, {})]
    out = []
    head = text[:marks[0].start()].strip()
    if head:
        out.append(DocumentBlock("p0", "page", head, {"page": "0"}))
    for i, mark in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        key = f"p{mark.group(1)}"
        if any(b.key == key for b in out):
            key = f"{key}.{i}"
        out.append(DocumentBlock(key, "page", text[mark.end():end].strip("\n"), {"page": mark.group(1)}))
    return out


def ruling_numbers(blocks: Iterable[DocumentBlock], counts: collections.Counter, name: str) -> list[tuple[str, str, dict[str, Any]]]:
    """Each distinct (kind, number) a ruling names, with its first place and the words around it."""
    found: dict[tuple[str, str], dict[str, Any]] = {}
    for block in blocks:
        text = block.text
        for kind, pattern in (("nk", _NK), ("munich", _MUNICH), ("inventory", _INVENTORY)):
            for match in pattern.finditer(text):
                number = match.group(2).strip().rstrip(_TRAIL)
                if not any(ch.isdigit() for ch in number):
                    continue
                if kind == "nk":
                    number = f"NK {number}"
                one = found.get((kind, number))
                if one is None:
                    start, end = max(0, match.start() - CONTEXT), min(len(text), match.end() + CONTEXT)
                    found[(kind, number)] = {"kind": kind, "number_verbatim": number, "label_verbatim": match.group(1),
                                             "words_around": " ".join(text[start:end].split()), "block": block.key,
                                             "times_named": 1, "basis": "read from the text by pattern"}
                else:
                    one["times_named"] += 1
    out = []
    for i, ((kind, _), payload) in enumerate(sorted(found.items())):
        counts[f"{name}_ruling_number"] += 1
        counts[f"ruling_number_{kind}"] += 1
        out.append((f"n{i}", "ruling_number", payload))
    return out


def version(entity: str, family: str, issued: str, kind: str, title: str, blocks: list[DocumentBlock],
            values: list[tuple[str, str, Mapping[str, Any]]]) -> DocumentVersion:
    title = " ".join((title or entity).split())[:300] or entity
    return DocumentVersion(
        entity=entity, family=family, version=family, issued_at=issued, doc_kind=kind, title=title,
        blocks=[DocumentBlock("title", "title", title, {}), *blocks],
        values=[DocumentValue(key=key, name=name, payload={k: v for k, v in payload.items() if v is not None})
                for key, name, payload in values])


def fetch_log(reader: Reader, log: str) -> dict[str, str]:
    """SHA-256 of a fetched file -> the address it came from, for every saved fetch."""
    key = f"{LOGS}/{log}.jsonl"
    if not reader.has(key):
        return {}
    out: dict[str, str] = {}
    for line in reader.text(key).splitlines():
        if line.strip():
            row = json.loads(line)
            if row.get("status") == 200 and row.get("sha256"):
                out[str(row["sha256"])] = str(row.get("final") or row["url"])
    return out


def _entity_of(name: str, stem: str) -> tuple[str, str]:
    """(entity, family) of one report file."""
    if name == "uk_sap":
        return f"uk_sap:{stem.split('_', 1)[0]}", "report"
    if name == "de_bk":
        return f"de_bk:{stem.split('_', 1)[-1]}", "recommendation"
    if name == "at_beirat":
        base = _AT_ENGLISH.sub("", stem)
        return f"at_beirat:{base}", "en" if base != stem else "de"
    return f"{name}:{stem}", "report"


def pdf_versions(reader: Reader, name: str, counts: collections.Counter) -> Iterator[DocumentVersion]:
    """One version per text file of a PDF source. A PDF with no text is left out and counted."""
    log, kind = PDF_SOURCES[name]
    terms = note(reader, name)
    addresses = fetch_log(reader, log)
    folder = f"{RECORDS}/{name}/{PDF_FOLDER.get(name, 'pdf')}/"
    pdfs: dict[str, str] = {}
    for key in reader.keys(folder):
        counts[f"{name}_pdfs_held"] += 1
        stem = key[len(folder):]
        stem = stem[:-4] if stem.endswith(".pdf") else stem
        pdfs[stem] = hashlib.sha256(reader.bytes(key)).hexdigest()
    texts = reader.keys(f"{RECORDS}/{name}/text/")
    seen: set[tuple[str, str]] = set()
    for key in texts:
        stem = key.rsplit("/", 1)[1][:-4]
        counts[f"{name}_texts_read"] += 1
        text = clean(reader.text(key), counts, name)
        if not text.strip():
            counts[f"{name}_left_out_text_empty"] += 1
            continue
        entity, family = _entity_of(name, stem)
        if (entity, family) in seen:
            raise DocumentsError(f"two {name} files make one document: {entity} {family}")
        seen.add((entity, family))
        sha = pdfs.get(stem)
        url = addresses.get(sha) if sha else None
        counts[f"{name}_text_without_pdf"] += 0 if sha else 1
        counts[f"{name}_without_address"] += 0 if url else 1
        blocks = pages(text)
        payload = {"source": name, "file": key, "pdf_sha256": sha, "url": url, "text_chars": str(len(text)),
                   "pages": str(sum(b.kind == "page" for b in blocks)), "language": family if name == "at_beirat" else None,
                   **terms}
        values: list[tuple[str, str, Mapping[str, Any]]] = [("document", "source_document", payload)]
        if name in RULINGS:
            values += ruling_numbers(blocks, counts, name)
        counts[f"{name}_document"] += 1
        counts["held_document"] += 1
        title = next((line.strip() for b in blocks for line in b.text.splitlines() if line.strip()), stem)
        yield version(entity, family, FETCHED, kind, f"{stem}: {title}" if name != "aliu" else stem, blocks, values)
    held_text = {k.rsplit("/", 1)[1][:-4] for k in texts}
    counts[f"{name}_left_out_pdf_without_text"] += sum(stem not in held_text for stem in pdfs)


def _strip(fragment: str) -> str:
    """Visible text of an HTML fragment, one line per block element."""
    fragment = re.sub(r"(?is)<(script|style|noscript)\b.*?</\1>", "", fragment)
    fragment = re.sub(r"(?is)<!--.*?-->", "", fragment)
    fragment = re.sub(r"(?i)<br\s*/?>|</(?:p|div|li|h\d|tr|td|th|table|ul|ol|section|article)>", "\n", fragment)
    text = html.unescape(re.sub(r"<[^>]+>", "", fragment)).replace("\xa0", " ")
    return "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())


def _attr(page: str, pattern: str) -> Optional[str]:
    match = re.search(pattern, page, re.S)
    return html.unescape(match.group(1)).strip() if match else None


def nl_rc_versions(reader: Reader, counts: collections.Counter) -> Iterator[DocumentVersion]:
    """One version per committee page. Each page names its other-language page; the pair share the
    Dutch page's entity. An English page that names no Dutch page stands under its own address."""
    terms = note(reader, "nl_rc")
    read: list[dict[str, Any]] = []
    for key in reader.keys(f"{RECORDS}/nl_rc/html/"):
        counts["nl_rc_pages_read"] += 1
        page = clean(reader.text(key), counts, "nl_rc")
        url = _attr(page, r'<link rel="canonical" href="([^"]+)"')
        if url is None:
            counts["nl_rc_left_out_no_address"] += 1
            continue
        language = "en" if "/en/" in url else "nl"
        other = _attr(page, r'wpml-ls-item-(?:en|nl)\b[^>]*>\s*<a href="([^"]+)"')
        main = re.search(r"(?s)<main\b.*?</main>", page)
        text = _strip(main.group(0)) if main else ""
        if not text:
            counts["nl_rc_left_out_no_text"] += 1
            continue
        read.append({"key": key, "url": url, "language": language, "other": other, "text": text,
                     "title": _attr(page, r'<meta property="og:title" content="([^"]*)"'),
                     "summary": _attr(page, r'<meta name="description" content="([^"]*)"'),
                     "modified": _attr(page, r'<meta property="article:modified_time" content="([^"]*)"')})
    dutch = {r["url"] for r in read if r["language"] == "nl"}
    seen: set[tuple[str, str]] = set()
    for r in read:
        if r["language"] == "nl":
            base = r["url"]
        elif r["other"] in dutch:
            base = r["other"]
            counts["nl_rc_english_joined_to_dutch"] += 1
        else:
            base = r["url"]
            counts["nl_rc_english_without_dutch_page_read"] += 1
        entity = "nl_rc:" + re.sub(r"^https?://www\.restitutiecommissie\.nl", "", base)
        if (entity, r["language"]) in seen:
            counts["nl_rc_left_out_second_page_same_advice_and_language"] += 1
            continue
        seen.add((entity, r["language"]))
        blocks = [DocumentBlock("text", "text", r["text"], {})]
        payload = {"source": "nl_rc", "file": r["key"], "url": r["url"], "language": r["language"],
                   "other_language_url": r["other"], "title_verbatim": r["title"], "summary_verbatim": r["summary"],
                   "modified": r["modified"], "text_chars": str(len(r["text"])), **terms}
        values: list[tuple[str, str, Mapping[str, Any]]] = [("document", "source_document", payload)]
        values += ruling_numbers(blocks, counts, "nl_rc")
        counts["nl_rc_document"] += 1
        counts[f"nl_rc_document_{r['language']}"] += 1
        counts["held_document"] += 1
        yield version(entity, r["language"], FETCHED, "nl_committee_advice", r["title"] or r["url"], blocks, values)


_RU_ROW = re.compile(r'<tr>\s*<td valign="top" align="center" width="30">(\d+)</td>(.*?)</tr>', re.S)
_RU_FIELD = re.compile(r"<b>([^<]+?):\s*</b>\s*<span>(.*?)</span>", re.S)


def ru_versions(reader: Reader, counts: collections.Counter) -> Iterator[DocumentVersion]:
    """One version per saved catalogue page, with its text, and one per object a page lists, with its
    fields as the page labels them. The fetch log gives each page's address."""
    terms = note(reader, "ru_lostart")
    paths: dict[str, str] = {}
    if reader.has(RU_LOG):
        for line in reader.text(RU_LOG).splitlines():
            if line.strip():
                row = json.loads(line)
                paths[str(row["file"])] = str(row["p"])
    seen: set[str] = set()
    for key in reader.keys(f"{RECORDS}/ru_lostart/html/"):
        counts["ru_lostart_pages_read"] += 1
        file_id = key.rsplit("/", 1)[1].split(".", 1)[0]
        page = clean(reader.text(key), counts, "ru_lostart")
        path = paths.get(file_id)
        counts["ru_lostart_pages_without_address"] += 0 if path else 1
        url = RU_SITE + path if path else None
        heading = _attr(page, r"<h1>(.*?)</h1>")
        detail = re.search(r'(?s)<div class="news-detail">(.*?)<div style="clear:both">', page)
        text = "\n".join(t for t in (heading, _strip(detail.group(1)) if detail else "") if t)
        listing = re.search(r'(?s)<table class="list".*?</table>', page)
        rows = _RU_ROW.findall(listing.group(0)) if listing else []
        stated = re.search(r"(\d+) - (\d+) из (\d+)", page)
        if stated and int(stated.group(2)) - int(stated.group(1)) + 1 != len(rows):
            counts["ru_lostart_pages_listing_fewer_objects_than_stated"] += 1
        counts["ru_lostart_page"] += 1
        counts["held_document"] += 1
        yield version(f"ru_lostart:page:{file_id}", "page", FETCHED, "ru_lostart_page", heading or file_id,
                      [DocumentBlock("text", "text", text, {})],
                      [("document", "source_document", {"source": "ru_lostart", "file": key, "url": url,
                                                         "objects_listed": str(len(rows)),
                                                         "objects_stated_on_page": stated.group(3) if stated else None,
                                                         "text_chars": str(len(text)), **terms})])
        for position, body in rows:
            counts["ru_lostart_object_rows_read"] += 1
            link = re.search(r'<a href="([^"]+)"', body)
            card = re.fullmatch(r"/bitrix/urlrewrite\.php(\d+(?:/\d+)?)/", link.group(1)) if link else None
            if card is None:
                counts["ru_lostart_left_out_object_without_card_link"] += 1
                continue
            object_id = card.group(1)
            if object_id in seen:
                counts["ru_lostart_left_out_object_listed_again"] += 1
                continue
            seen.add(object_id)
            fields = {_strip(label): _strip(value) for label, value in _RU_FIELD.findall(body)}
            title = fields.get("Заглавие / Наименование") or _strip(link.group(0) + "</a>") or object_id
            counts["ru_lostart_object"] += 1
            counts["held_document"] += 1
            yield version(f"ru_lostart:object:{object_id}", "object", FETCHED, "ru_lostart_object", title,
                          [DocumentBlock("text", "text", _strip(body), {})],
                          [("object", "lost_object_entry", {
                              "source": "ru_lostart", "card_id": object_id, "card_link_verbatim": link.group(1),
                              "page_entity": f"ru_lostart:page:{file_id}", "page_url": url, "position_on_page": position,
                              "control_number": fields.get("Контрольный номер"),
                              "inventory_number": fields.get("Инвентарный (учетный) номер"),
                              "fields_verbatim": json.dumps(fields, ensure_ascii=False, sort_keys=True),
                              "licence_note": terms["licence_note"], "terms_care": terms.get("terms_care")})])


def _unit_text(element: ET.Element) -> str:
    return " ".join(" ".join(element.itertext()).split())


def na_snk_versions(reader: Reader, counts: collections.Counter) -> Iterator[DocumentVersion]:
    """One version per description unit (``<c>``) of the inventory, by its path of unit numbers. A
    unit with no number of its own takes its position among its siblings."""
    if not reader.has(NA_SNK_XML):
        counts["na_snk_file_missing"] += 1
        return
    terms = note(reader, "na_snk")
    data = reader.bytes(NA_SNK_XML)
    root = ET.fromstring(re.sub(rb"<!DOCTYPE[^>]*>", b"", data, count=1))
    archdesc = root.find("archdesc")
    if archdesc is None:
        raise DocumentsError("the inventory has no archdesc")
    intro = " ".join(_unit_text(e) for e in archdesc if e.tag not in ("dsc",))
    counts["na_snk_inventory"] += 1
    counts["held_document"] += 1
    yield version("na_snk:inventory", "inventory", FETCHED, "na_snk_inventory",
                  _unit_text(archdesc.find("did/unittitle")) if archdesc.find("did/unittitle") is not None else "2.08.42",
                  [DocumentBlock("text", "text", intro, {})],
                  [("document", "source_document", {"source": "na_snk", "file": NA_SNK_XML, "url": NA_SNK_URL,
                                                     "text_chars": str(len(intro)), **terms})])
    seen: set[str] = set()

    def walk(parent: ET.Element, path: list[str]) -> Iterator[DocumentVersion]:
        for position, unit in enumerate(parent.findall("c"), start=1):
            counts["na_snk_units_read"] += 1
            did = unit.find("did")
            number = handle = None
            title = date = None
            if did is not None:
                for unitid in did.findall("unitid"):
                    kind = unitid.get("type")
                    if kind == "handle":
                        handle = (unitid.text or "").strip()
                    elif kind not in ("obsolete",) and (unitid.text or "").strip() and number is None:
                        number = (unitid.text or "").strip()
                title = _unit_text(did.find("unittitle")) if did.find("unittitle") is not None else None
                date = _unit_text(did.find("unitdate")) if did.find("unitdate") is not None else None
            part = number or f"#{position}"
            counts["na_snk_units_numbered_by_position"] += 0 if number else 1
            here = [*path, part.replace("/", "%2F")]
            key = "/".join(here)
            if key in seen:  # a placeholder number such as "---" among siblings: the position tells them apart
                counts["na_snk_units_sharing_a_number_with_a_sibling"] += 1
                here[-1] = f"{here[-1]}#{position}"
                key = "/".join(here)
            if key in seen:
                raise DocumentsError(f"two inventory units share a path: {key}")
            seen.add(key)
            own = [e for e in unit if e.tag != "c"]
            text = " ".join(_unit_text(e) for e in own)
            level = unit.get("otherlevel") or unit.get("level")
            counts["na_snk_unit"] += 1
            counts[f"na_snk_unit_{level}"] += 1
            counts["held_document"] += 1
            yield version(f"na_snk:{key}", "unit", FETCHED, "na_snk_unit", f"{number or ''} {title or ''}".strip() or key,
                          [DocumentBlock("text", "text", text, {})],
                          [("unit", "archive_unit", {"source": "na_snk", "path": key, "level": level, "unit_number": number,
                                                     "title_verbatim": title, "date_verbatim": date, "handle": handle,
                                                     "parent": "/".join(path) or None, "url": handle or NA_SNK_URL,
                                                     "licence_note": terms["licence_note"], "terms_care": terms.get("terms_care")})])
            yield from walk(unit, here)

    dsc = archdesc.find("dsc")
    if dsc is not None:
        yield from walk(dsc, [])


_XL = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def xlsx_rows(data: bytes) -> Iterator[tuple[int, dict[str, Optional[str]]]]:
    """(row number, column letter -> cell text) of the first sheet, read with no library."""
    book = zipfile.ZipFile(io.BytesIO(data))
    shared = ["".join(t.text or "" for t in si.iter(f"{_XL}t"))
              for si in ET.fromstring(book.read("xl/sharedStrings.xml")).findall(f"{_XL}si")]
    sheet = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))
    for row in sheet.find(f"{_XL}sheetData").findall(f"{_XL}row"):
        cells: dict[str, Optional[str]] = {}
        for cell in row.findall(f"{_XL}c"):
            column = re.match(r"[A-Z]+", cell.get("r", "")).group(0)
            value, kind, inline = cell.find(f"{_XL}v"), cell.get("t"), cell.find(f"{_XL}is")
            if kind == "s" and value is not None:
                cells[column] = shared[int(value.text)]
            elif inline is not None:
                cells[column] = "".join(t.text or "" for t in inline.iter(f"{_XL}t"))
            else:
                cells[column] = value.text if value is not None else None
        yield int(row.get("r")), cells


def nepip_versions(reader: Reader, counts: collections.Counter) -> Iterator[DocumentVersion]:
    """One version per row of the NEPIP list, under its museum and accession number."""
    if not reader.has(NEPIP_XLSX):
        counts["nepip_file_missing"] += 1
        return
    terms = note(reader, "nepip")
    rows = xlsx_rows(reader.bytes(NEPIP_XLSX))
    _, header = next(rows)
    letters = sorted(header, key=lambda c: (len(c), c))
    if tuple(header[c] for c in letters) != NEPIP_COLUMNS:
        raise DocumentsError(f"the NEPIP header is not as expected: {[header[c] for c in letters]}")
    ids: collections.Counter = collections.Counter()
    for number, cells in rows:
        counts["nepip_rows_read"] += 1
        row = {name: cells.get(letter) for letter, name in zip(letters, NEPIP_COLUMNS)}
        extra = set(cells) - set(letters)
        if extra and any(cells[c] for c in extra):
            raise DocumentsError(f"NEPIP row {number} has a cell outside the header: {sorted(extra)}")
        if not any((v or "").strip() for v in row.values()):
            counts["nepip_left_out_blank_row"] += 1
            continue
        museum, accession = (row["Museum_Name"] or "").strip(), (row["Accession_num"] or "").strip()
        entity = f"nepip:{museum}|{accession}"
        ids[entity] += 1
        counts["nepip_rows_sharing_museum_and_accession"] += 1 if ids[entity] > 1 else 0
        counts["nepip_row"] += 1
        counts["held_document"] += 1
        yield version(entity, f"row:{number}", FETCHED, "nepip_row", f"{museum}: {row['Title'] or accession}",
                      [DocumentBlock("text", "text", row["Description"] or "", {})],
                      [("row", "nepip_object", {**{k.lower(): v for k, v in row.items()}, "source": "nepip",
                                                "row_number": str(number), "file_url": NEPIP_URL,
                                                "licence_note": terms["licence_note"], "terms_care": terms.get("terms_care")})])


def oad_versions(reader: Reader, counts: collections.Counter) -> Iterator[DocumentVersion]:
    """The red-flag page as one version, and one version per name under its country heading. The
    names run from "ALIU LIST OF RED FLAG NAMES" to the page's closing "Source" line, one per line,
    except the lines ``OAD_CONTINUATIONS`` names, which join the entry above."""
    if not reader.has(OAD_PAGE):
        counts["openartdata_file_missing"] += 1
        return
    terms = note(reader, "openartdata")
    page = reader.text(OAD_PAGE)
    start = page.find("post-body entry-content")
    end = page.find("post-footer", start)
    if start < 0 or end < 0:
        raise DocumentsError("the red-flag page has no post body")
    body = page[page.find(">", start) + 1:end]
    text = _strip(body)
    counts["openartdata_page"] += 1
    counts["held_document"] += 1
    yield version("openartdata:page", "page", FETCHED, "openartdata_page", "ALIU red flag names (Open Art Data copy)",
                  [DocumentBlock("text", "text", text, {})],
                  [("document", "source_document", {"source": "openartdata", "file": OAD_PAGE, "url": OAD_URL,
                                                     "text_chars": str(len(text)), **terms})])
    lines = text.splitlines()
    try:
        first = lines.index("ALIU LIST OF RED FLAG NAMES")
    except ValueError as exc:
        raise DocumentsError("the red-flag page has no list heading") from exc
    country = None
    entries: list[tuple[str, str]] = []
    for line in lines[first + 1:]:
        if line == "Source":
            break
        counts["openartdata_lines_read"] += 1
        if re.fullmatch(r"[A-Z][A-Z ]+", line):
            country = line
            counts["openartdata_country_headings"] += 1
            continue
        if country is None:
            raise DocumentsError(f"a name before any country: {line[:60]}")
        if line.startswith(OAD_CONTINUATIONS) and entries:
            counts["openartdata_lines_joined_to_the_entry_above"] += 1
            entries[-1] = (entries[-1][0], f"{entries[-1][1]} {line}")
            continue
        entries.append((country, line))
    seen: collections.Counter = collections.Counter()
    for country, entry in entries:
        name = entry.split(".", 1)[0].strip()
        seen[(country, name)] += 1
        suffix = f"#{seen[(country, name)]}" if seen[(country, name)] > 1 else ""
        counts["openartdata_names_repeated_in_country"] += 1 if suffix else 0
        counts["openartdata_name"] += 1
        counts["held_document"] += 1
        yield version(f"openartdata:{country}:{name}{suffix}", "name", FETCHED, "openartdata_name", f"{name} ({country})",
                      [DocumentBlock("text", "text", entry, {})],
                      [("name", "red_flag_name", {"source": "openartdata", "country_heading": country, "name_verbatim": name,
                                                  "entry_verbatim": entry, "url": OAD_URL,
                                                  "licence_note": terms["licence_note"], "terms_care": terms.get("terms_care")})])


def _csv(text: str) -> Iterator[list[str]]:
    csv.field_size_limit(1 << 28)
    return csv.reader(io.StringIO(text.lstrip("\ufeff"), newline=""))


def getty_versions(reader: Reader, counts: collections.Counter) -> Iterator[DocumentVersion]:
    """Getty's sale descriptions, one version each, and each recorded copy of a catalogue."""
    if not (reader.has(GETTY_DESCRIPTIONS) and reader.has(GETTY_COPIES) and reader.has(GETTY_README)):
        counts["getty_tables_missing"] += 1
        return
    readme = reader.text(GETTY_README)
    sentence = next((line.strip() for line in readme.splitlines() if line.startswith(GETTY_LICENCE_WORDS)), None)
    if sentence is None:
        raise DocumentsError("the sales catalogues README states no licence")
    terms = {"licence_note": f"{sentence} (sales_catalogs.README.md; the getty folder has no NOTE.md)",
             "source_url": "https://github.com/thegetty/provenance-index-csv"}
    rows = _csv(reader.text(GETTY_DESCRIPTIONS))
    header = next(rows)
    seen: set[str] = set()
    for row in rows:
        counts["getty_description_rows_read"] += 1
        if len(row) != len(header):
            raise DocumentsError(f"a sale description row has {len(row)} cells, not {len(header)}")
        fields = {k: v for k, v in zip(header, row) if v != ""}
        number = fields.get("catalog_number")
        if not number:
            counts["getty_description_left_out_no_catalogue_number"] += 1
            continue
        if number in seen:
            raise DocumentsError(f"a catalogue is described twice: {number}")
        seen.add(number)
        counts["getty_sale_description"] += 1
        counts["held_document"] += 1
        title = ", ".join(p for p in (fields.get("auc_house_name_1"), fields.get("city_of_sale"), fields.get("sale_begin_year"), number) if p)
        urls = [fields[k] for k in header if k.startswith("portal_url_") and k in fields]
        yield version(f"getty-sale:{number}", "description", GETTY_SAVED, "getty_sale_description", title,
                      [DocumentBlock("notes", "text", fields.get("notes", ""), {})],
                      [("description", "sale_description", {**fields, "source": "getty_sales_descriptions",
                                                            "file": GETTY_DESCRIPTIONS, "url": urls[0] if urls else None, **terms})])
    rows = _csv(reader.text(GETTY_COPIES))
    header = next(rows)
    named = header[:GETTY_COPY_COLUMNS]
    if any(h for h in header[GETTY_COPY_COLUMNS:]):
        raise DocumentsError("the catalogue copy table names more columns than expected")
    copies: collections.Counter = collections.Counter()
    for row in rows:
        counts["getty_copy_rows_read"] += 1
        if any(cell.strip() for cell in row[GETTY_COPY_COLUMNS:]):
            raise DocumentsError("a catalogue copy row has text in an unnamed column")
        fields = {k: v for k, v in zip(named, row) if v != ""}
        number = fields.get("catalog_number")
        if not number:
            counts["getty_copy_left_out_no_catalogue_number"] += 1
            continue
        key = (number, fields.get("owner_code", ""), fields.get("copy_number", ""))
        copies[key] += 1
        counts["getty_copy_rows_sharing_owner_and_copy"] += 1 if copies[key] > 1 else 0
        counts["getty_catalogue_copy"] += 1
        counts["held_document"] += 1
        yield version(f"getty-sale:{number}", f"copy:{key[1]}:{key[2]}:{copies[key]}", GETTY_SAVED, "getty_catalogue_copy",
                      f"{number} copy {key[1]} {key[2]}".strip(),
                      [DocumentBlock("notes", "text", fields.get("annotation_info", ""), {})],
                      [("copy", "catalogue_copy", {**fields, "source": "getty_sales_catalogs_info", "file": GETTY_COPIES, **terms})])
    counts["getty_descriptions_with_no_copy_row"] = len(seen - {k[0] for k in copies})


def document_versions(root: Path, hashes: dict[str, str], counts: collections.Counter) -> Iterator[DocumentVersion]:
    """Every document of every held text source, in a fixed order. Its counts go into ``counts``
    under ``COUNT_PREFIX``, so no count another reader keeps can change."""
    own: collections.Counter = collections.Counter()
    try:
        yield from _all_versions(root, hashes, own)
    finally:
        for key, value in own.items():
            counts[COUNT_PREFIX + key] += value


def _all_versions(root: Path, hashes: dict[str, str], counts: collections.Counter) -> Iterator[DocumentVersion]:
    reader = Reader(root, hashes)
    for name in FOLDERS:
        if not (root / RECORDS / name).is_dir():
            counts[f"{name}_folder_missing"] += 1
    for name in PDF_SOURCES:
        if (root / RECORDS / name).is_dir():
            yield from pdf_versions(reader, name, counts)
    if (root / RECORDS / "nl_rc").is_dir():
        yield from nl_rc_versions(reader, counts)
    if (root / RECORDS / "ru_lostart").is_dir():
        yield from ru_versions(reader, counts)
    yield from na_snk_versions(reader, counts)
    yield from nepip_versions(reader, counts)
    yield from oad_versions(reader, counts)
    yield from getty_versions(reader, counts)
