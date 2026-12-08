#!/usr/bin/env python3
"""Export every record a researcher can look up as one read-only SQLite file for Atlas.

    OKG_DSN=... PROVENANCE_SNAPSHOT=... PROVENANCE_DATA_ROOT=... \\
      python export_records.py --folder <the findings folder> --cards <cards.jsonl>

``export_findings.py`` keeps what the checks found. This keeps what a researcher reads: every
property card, French notice, Wikidata item, museum painting, cited ledger entry, confirmed photo
link and auction sale of 1930 to 1945 with its lots, with each field as its source states it. It adds ``records.sqlite`` and any open images to the
findings folder; Atlas reads them with ``services/atlas/workbench.py``. No database is changed.

The rules of ``export_findings.py`` hold here too, and ``check_clean`` refuses a file that breaks them:
no match score, no number a model read from a photo, no image without an allowed right, no photo
link without its label. National Archives images stay at the National Archives, at full size, so a
card image is a link to ``catalog.archives.gov``; open images are copied by their content hash.

A record that names someone on the 1945-46 list shows each name with its sentence, on the record
itself. A name is a lead for a researcher and is never worded as an accusation: the report's title
for its index stays out of the citation, and a person or firm the report records as persecuted
carries that mark, first, in plain words. Where the same entry speaks of wartime dealing, the mark says
both things and gives its source, from the entry's ``persecuted_note``. No mark clears anyone. A ledger entry no museum cites gets a record of its own
when it names someone, so that no mark is lost. ``check_clean`` refuses a file that breaks this.

Every number says how it was read, because a shared number is the main way between records:
``stated`` is a field of the source, ``extracted`` a pattern over a notice's text, ``machine`` the
National Archives' machine reading of a card, ``link`` a confirmed photo link's number.
"""
from __future__ import annotations

import argparse
import collections
import dataclasses
import functools
import gzip
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional
from urllib.parse import quote

import yaml

import export_findings as F
from provenance_sources import sale_records as S

LIST_PATH = Path(__file__).resolve().parent / "reference" / "aliu_biographical_index.yaml"
SCHEMA = 1
NARA_IMAGE_HOST = "https://catalog.archives.gov/"
#: Kinds of record, in the order search groups and compare columns use.
KINDS = {"card": "National Archives card", "notice": "French notice", "wikidata": "Wikidata item",
         "museum": "Museum painting", "ledger": "Dealer ledger entry", "photo": "Munich photo",
         "sale": "Auction sale, 1930 to 1945", "sale_lot": "Auction lot, 1930 to 1945"}
SERIES = {**F.SERIES, "wiesbaden_accessions": "Wiesbaden accession cards", "marburg_1": "Marburg cards",
          "marburg_2": "Marburg cards", "err_card_file": "ERR card file"}
#: Numbers a person can act on. ``other`` is kept for a number a notice names without tying it to a list.
LINKING = ("munich", "mnr", "jdp", "linz", "wikidata")
MNR_NOTICE_FILES = (("records/pop_notices.jsonl.gz", "pop_mnr"), ("records/pop_jdp.jsonl.gz", "pop_jdp"))
#: A notice's own labelled lines: "2225 : numéro du musée de Linz."
LINZ_LINE = re.compile(r"^\s*(\d[\d/  ]*)\s*:\s*num[ée]ro[^\n]*\bLinz\b", re.I | re.M)
#: A Linz number in a sentence: "musée de Linz (numéro 2225)", or "Linz 2837" with three digits or more,
#: since "musée de Linz (1)" is a footnote mark.
LINZ_TEXT = re.compile(r"\bLinz\b[\s,:\"'«]*(?:\(?\s*(?:num[ée]ros?|n°)(?:\s+d'inventaire)?\s*(\d{1,5}(?:/\d{1,5})?)|(\d{3,5}(?:/\d{1,5})?))\b(?![.,]\d)", re.I)
#: The same on a card's machine reading: "Linz 2225/996".
LINZ_MACHINE = re.compile(r"\bLinz\s*[:.]?\s*(\d{2,5}(?:/\d{1,5})?)\b")
NOTICE_YEAR = re.compile(r"\b(19[0-9]{2}|18[0-9]{2})\b")
#: A number the text calls a number is no year: "enregistré sous le numéro 1818".
NOT_A_YEAR = re.compile(r"(?:num[ée]ros?|n°|inv\.?|inventaire)\s*(?:d'inventaire\s*)?\d[\d/ ]*", re.I)
#: A sentence ends at a full stop after a word of three letters or more, so initials ("G. M.") do not end one.
_SENTENCE = re.compile(r"(?<=\w\w\w[.!?])\s+(?=[A-ZÀ-Ý«\"])|(?<=;)\s+|\n+")
_PAIR = re.compile(r"(\d+(?:[.,]\d+)?)\s*[xX×:]\s*(\d+(?:[.,]\d+)?)")
_MEASUREMENTS = re.compile(r"Measurements?\s*:?(.*?)(?:Weight|Depot possessor|Arrival)", re.S)
#: Words of a property card's printed form, in its machine reading. The last two are what the ownership reader reads.
CARD_FORM = re.compile(r"Property\s+Card|History\s+and\s+Ownership|Pres\w*\s+Owner", re.I)
_NOTICE_SIZE = re.compile(r"H\.?\s*([\d,.]+?)\s*(cm|m)?\.?\s*[;,]?\s*L[a-zé]*\.?\s*([\d,.]+?)\s*(cm|m)?\.?(?:\s|$|;)", re.I)
_NOTICE_PAIR = re.compile(r"([\d,.]+)\s*x\s*([\d,.]+)\s*(cm|m)\b", re.I)
DEALER_CHECK = "dealer-named"
#: The mark on a person or firm the report records as persecuted, when the entry says nothing of wartime
#: dealing. It comes before the sentence. It says nothing of what they did or did not do.
PERSECUTED_MARK = "The 1945-46 report describes this person or firm as Jewish, a refugee or persecuted. Being named here is a lead, not a finding about their conduct."
#: The end of a mark from an entry's own ``persecuted_note``, before its source.
NOTE_TAIL = "This is the report's statement, a lead for a researcher."
#: Words that clear someone. No mark may hold them.
CLEARS = re.compile(r"does not mean|took no part|did not take part|no part in|not involved|innocent", re.I)
#: The report's title for its index, left out of a citation: Part V and its pages find the entry.
INDEX_TITLE = ", Biographical Index of Individuals Involved in Art Looting"
#: Words that would turn a name into a charge. No citation or outcome beside a name may hold them.
CHARGE = re.compile(r"involved in art looting|\b(?:looter|accused|culprit|guilty|implicated|perpetrator|suspect)s?\b", re.I)
#: Which record an ownership record reads: ``ownership:<kind>:<ref>`` -> ``<kind>:<ref>``.
OWNERSHIP_KINDS = ("card", "ledger", "museum", "notice")
#: Getty's README asks for this acknowledgement and for a modified dataset to be marked as modified.
SALE_SOURCE = "Getty Provenance Index, Sales Catalogs"
SALE_CREDIT = ("Data from the Getty Provenance Index, Sales Catalogs, Getty Research Institute, CC0. "
               "Modified: a selection of the D catalogues, 1930 to 1945, reshaped into records.")
NO_LOTS = "No lots in the Getty data"
#: Getty's word for a sold lot. Only then is a lot's first price its hammer price: "Verkauft [?]", "Unverkauft", "Zurückgezogen" and "Unbekannt" are not that.
SOLD = "Verkauft"
SALE_NOTE = "A sale record says only what the catalogue says. It does not show who owned a work, why it was sold, or whether a sale was forced."


def norm(kind: str, value: Any) -> str:
    """The form a number is matched in: no spaces, no leading zeros, no sub-number for a Munich number."""
    text = re.sub(r"\s", "", str(value)).casefold()
    if kind == "munich":
        return F.number_base(text)
    if kind in ("mnr", "jdp"):
        text = re.sub(r"^(mnr|rec|jdp)[-.]*", "", text)
    if kind == "linz":
        text = text.split("/")[0]
    return text.lstrip("0") or text


def number(kind: str, value: Any, how: str, verbatim: Any = None, sentence: Optional[str] = None) -> dict[str, Any]:
    return {"kind": kind, "norm": norm(kind, value), "verbatim": str(verbatim if verbatim not in (None, "") else value), "how": how,
            **({"sentence": sentence} if sentence else {})}


def field(label: str, value: Any, *, lang: Optional[str] = None) -> Optional[dict[str, Any]]:
    """One field as the source gives it. An empty or blanked value is no field."""
    if value is None:
        return None
    text = str(value).strip()
    if not text or text == "[Blank]":
        return None
    return {"label": label, "value": text, **({"lang": lang} if lang else {})}


def fields_of(*items: Optional[dict[str, Any]]) -> list[dict[str, Any]]:
    return [f for f in items if f]


def to_cm(text: str) -> Optional[float]:
    try:
        return float(text.replace(",", "."))
    except ValueError:
        return None


def card_size(text: str) -> Optional[list[float]]:
    """A pair of sides from the Measurements field of a machine reading; None if it is not plainly a pair in cm."""
    match = _MEASUREMENTS.search(text)
    if match is None or re.search(r"\b(in|inch|inches|mm|m)\b|\"", match.group(1)):
        return None
    pair = _PAIR.search(" ".join(match.group(1).split()))
    if pair is None:
        return None
    a, b = to_cm(pair.group(1)), to_cm(pair.group(2))
    return [a, b] if a and b and min(a, b) >= 4 else None


def notice_size(text: Optional[str]) -> Optional[list[float]]:
    """Height and width in cm from a notice's Dimensions, or None. A typing slip in the source gives no size, not a wrong one."""
    written = text or ""
    match = _NOTICE_SIZE.search(written)
    if match is not None:
        first, second, unit = match.group(1), match.group(3), match.group(4) or match.group(2) or "m"
    elif (match := _NOTICE_PAIR.search(written)) is not None:
        first, second, unit = match.group(1), match.group(2), match.group(3)
    else:
        return None
    a, b = to_cm(first.rstrip(".,")), to_cm(second.rstrip(".,"))
    if not a or not b:
        return None
    scale = 1.0 if unit.lower() == "cm" else 100.0
    pair = [round(a * scale, 1), round(b * scale, 1)]
    return pair if min(pair) >= 4 and max(pair) <= 1500 and max(pair) <= min(pair) * 8 else None


def linz_of_notice(fields: dict[str, list[str]]) -> list[dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for name, texts in fields.items():
        if name == F_WARNING:
            continue
        for text in texts:
            for found in LINZ_LINE.finditer(text):
                value = re.sub(r"\s", "", found.group(1))
                out.setdefault(norm("linz", value), number("linz", value, "stated", sentence=" ".join(found.group(0).split())))
            for found in LINZ_TEXT.finditer(text):
                start, end = max(0, found.start() - 60), min(len(text), found.end() + 30)
                value = found.group(1) or found.group(2)
                out.setdefault(norm("linz", value), number("linz", value, "extracted", sentence=" ".join(text[start:end].split())))
    return list(out.values())


F_WARNING = "Avertissement"
#: Field labels of a saved notice page that are page furniture, not statements.
NOTICE_FURNITURE = ("Contactez-nousEnvoyer un courriel",)


def chain_from_steps(events: list[dict[str, Any]], rests_on: str) -> dict[str, Any]:
    """A museum's steps in order, with a break between two dated steps shown as a gap.

    The source's order stands, since an undated step sits where the museum put it. Dated steps out
    of order are moved to their year, so the chain reads forward; an undated step follows the step
    it came after. A gap says only that this record has no step in those years.
    """
    groups: list[list[dict[str, Any]]] = []
    for event in events:
        year = event.get("start_year") if event.get("start_year") is not None else event.get("end_year")
        if year is None and groups:
            groups[-1].append(event)
        else:
            groups.append([event])
    groups.sort(key=lambda g: (g[0].get("start_year") if g[0].get("start_year") is not None else g[0].get("end_year") if g[0].get("end_year") is not None else -9999))
    entries: list[dict[str, Any]] = []
    last_year: Optional[int] = None
    pending_undated = 0
    for group in groups:
        for event in group:
            start = event.get("start_year") if event.get("start_year") is not None else event.get("end_year")
            if start is None:
                pending_undated += 1
            elif last_year is not None and start - last_year > 1:
                entries.append({"gap": {"from": last_year, "to": start, "years": start - last_year, "undated_between": pending_undated}})
                pending_undated = 0
            else:
                pending_undated = 0
            entries.append({"step": {"date": F.date_words(event), "year": start, "text": event.get("text_verbatim"),
                                     "party": event.get("party_name"), "role": event.get("party_role"), "place": event.get("place_text"),
                                     "event": None if event.get("event_type") in ("unknown", "unread", "holding") else event.get("event_type"),
                                     "dealer": bool(event.get("names_dealer")), "uncertain": bool(event.get("uncertain")), "rests_on": rests_on}})
            end = event.get("end_year") if event.get("end_year") is not None else start
            if end is not None:
                last_year = max(last_year, end) if last_year is not None else end
    return {"kind": "steps", "label": "The museum's ownership steps, in date order", "entries": entries}


def years_in(sentence: str) -> list[int]:
    return [int(y) for y in NOTICE_YEAR.findall(NOT_A_YEAR.sub(" ", sentence))]


def chain_from_history(history: Optional[str], rests_on: str) -> Optional[dict[str, Any]]:
    """A notice's sentences that name a year, by their first year. Holders are not parsed."""
    found: list[tuple[int, int, str]] = []
    for i, sentence in enumerate(s.strip() for s in _SENTENCE.split(history or "")):
        years = years_in(sentence)
        if years and sentence:
            found.append((years[0], i, sentence))
    if not found:
        return None
    found.sort()
    entries: list[dict[str, Any]] = []
    last: Optional[int] = None
    for year, _i, sentence in found:
        if last is not None and year - last > 1:
            entries.append({"gap": {"from": last, "to": year, "years": year - last, "undated_between": 0}})
        years = years_in(sentence)
        entries.append({"step": {"date": str(year) if len(set(years)) == 1 else " to ".join(str(y) for y in (min(years), max(years))), "year": year,
                                 "text": sentence, "party": None, "role": None, "place": None, "event": None, "dealer": False, "uncertain": False,
                                 "rests_on": rests_on, "lang": "fr"}})
        last = max(years + ([last] if last is not None else []))
    return {"kind": "sentences", "label": "Sentences of the notice's history that name a year, ordered by their first year. Holders are not parsed: read each sentence.",
            "lang": "fr", "entries": entries}


def museum_page(entity: str, accession: Optional[str]) -> Optional[str]:
    """The museum's own page, for the museums whose address was tried. The others give no link rather than a guess."""
    _, museum, object_id = entity.split(":", 2)
    if museum == "aic":
        return f"https://www.artic.edu/artworks/{object_id}"
    if museum == "met":
        return f"https://www.metmuseum.org/art/collection/search/{object_id}"
    if museum == "getty":
        return f"https://www.getty.edu/art/collection/object/{object_id}"
    if museum == "cleveland" and accession:
        return f"https://www.clevelandart.org/art/{accession}"
    return None


class Output:
    """Collects the records, then writes them once."""

    def __init__(self) -> None:
        self.records: dict[str, dict[str, Any]] = {}
        self.confirmed: list[tuple[str, str, str, str]] = []

    def add(self, rid: str, kind: str, *, title: Optional[str], artist: Optional[str], source: dict[str, Any], fields: list[dict[str, Any]],
            numbers: list[dict[str, Any]], compare: dict[str, Any], images: Optional[list[dict[str, Any]]] = None, reading: Optional[list[dict[str, Any]]] = None,
            chain: Optional[dict[str, Any]] = None, people: Iterable[str] = (), text: str = "", size: Optional[list[list[float]]] = None,
            image_note: Optional[str] = None, unit: Optional[str] = None) -> dict[str, Any]:
        record = {"id": rid, "kind": kind, "kind_label": KINDS[kind], "title": title or rid, "artist": artist, "source": source, "fields": fields, "numbers": numbers,
                  "compare": {k: [x for x in v if x] for k, v in compare.items() if any(v)}, "images": images or [], "reading": reading or [], "chain": chain, "checks": [],
                  "size": size or [], "image_note": image_note, "people": sorted({p for p in people if p}), "text": text, "unit": unit}
        self.records[rid] = record
        return record


def values_of(doc: dict[str, Any], name: str) -> list[dict[str, Any]]:
    return [v["payload"] for v in doc["values"] if v["name"] == name]


def plain_list(raw: Any) -> list[str]:
    return F.json_list(raw)


def add_card(out: Output, row: dict[str, Any]) -> bool:
    """One card of the card list. A microfilm target is not a card; photographs have their own records.
    The catalogue titles a few real cards "Microfilm target": their reading shows a card's form."""
    series, title = row.get("series"), F.clean(row.get("title_verbatim")) or ""
    target = title.startswith("Microfilm target")
    if series == "munich_photos" or (target and not any(CARD_FORM.search(image.get("extracted_text") or "") for image in row.get("images") or [])):
        return False
    naid = str(row["naid"])
    images, reading = [], []
    frames = row.get("images") or []
    for i, image in enumerate(frames, 1):
        url = image.get("download_url") or ""
        if url.startswith(NARA_IMAGE_HOST):
            images.append({"url": url, "rights": F.NARA_RIGHTS, "source": "National Archives", "caption": f"Card {row.get('card_number_verbatim') or naid}, image {i} of {len(frames)}"})
        text = (image.get("extracted_text") or "").strip()
        if text:
            reading.append({"image": i, "text": text})
    machine = "\n".join(r["text"] for r in reading)
    size = card_size(machine)
    numbers = [number("naid", naid, "stated")]
    verbatim = F.clean(row.get("card_number_verbatim"))
    if row.get("munich_no"):
        numbers.append(number("munich", row["munich_no"], "stated", verbatim))
    elif verbatim and verbatim != "[Blank]":
        numbers.append(number("card", verbatim, "stated"))
    if row.get("depot_no") and row.get("depot_name"):
        numbers.append(number("depot", f"{row['depot_name']} {row['depot_no']}", "stated"))
    if F.clean(row.get("other_no")) not in (None, "[Blank]") and row.get("other_no") != verbatim:
        numbers.append(number("other", row["other_no"], "stated"))
    seen = set()
    for found in LINZ_MACHINE.finditer(machine):
        if norm("linz", found.group(1)) not in seen:
            seen.add(norm("linz", found.group(1)))
            numbers.append(number("linz", found.group(1), "machine", sentence=found.group(0)))
    artist = F.clean(row.get("associated_name_verbatim"))
    subject = F.clean(row.get("subject_verbatim"))
    named = subject if subject and subject != "[Blank]" else f"Card {naid}" if target else title
    fields = fields_of(field("Title in the catalogue", title), field("Subject", row.get("subject_verbatim")), field("Classification", row.get("classification_verbatim")),
                       field("Card number", verbatim), field("Munich number", row.get("munich_no")), field("Sub-number", row.get("munich_sub")),
                       field("Depot", row.get("depot_name")), field("Depot number", row.get("depot_no")), field("Other number", row.get("other_no")),
                       field("Name in the catalogue", row.get("associated_name_verbatim")), field("Series", SERIES.get(series, series)),
                       field("Microfilm publication", row.get("microfilm")), field("Roll", row.get("roll")), field("National Archives identifier", naid))
    label = f"Card {verbatim}" if verbatim and verbatim != "[Blank]" else f"Card {naid}"
    compare = {"title": [named], "artist": [artist] if artist else [], "material": [F.clean(row.get("classification_verbatim"))] if F.clean(row.get("classification_verbatim")) else [],
               "munich": [verbatim] if row.get("munich_no") else [], "depot": [" ".join(filter(None, (F.clean(row.get("depot_name")), F.clean(row.get("depot_no")))))] if F.clean(row.get("depot_name")) else [],
               "linz": [f"{n['verbatim']} (machine reading)" for n in numbers if n["kind"] == "linz"],
               "size": [f"{size[0]:g} × {size[1]:g} (machine reading)"] if size else []}
    out.add(f"card:{naid}", "card", title=named, artist=artist, source={"name": "National Archives", "ref": label, "url": f"https://catalog.archives.gov/id/{naid}", "series": SERIES.get(series, series)},
            fields=fields, numbers=numbers, compare=compare, images=images, reading=reading, people=[artist or ""], text=machine, size=[size] if size else [],
            image_note=None if images else "No image is listed for this card.", unit=label)
    return True


def price(attrs: dict[str, Any], amount: str, currency: str) -> Optional[str]:
    """An amount as the catalogue writes it, with its currency. A currency alone is no price."""
    return " ".join(filter(None, (attrs[amount], attrs.get(currency)))) if attrs.get(amount) else None


def parties(label: str, raw: Any) -> list[Optional[dict[str, Any]]]:
    """One field per seller or buyer, as Getty wrote it, without a street address or telephone number."""
    return [field(label, S.without_address(name) or None) for name in plain_list(raw)]


def add_sale(out: Output, doc: dict[str, Any]) -> None:
    """A sale says only what the catalogue says. Its seller lines and notes stay out, so they are in no field and no search."""
    a = values_of(doc, S.SALE)[0]
    catalog = a["key"]
    lots = int(a["lots_in_getty_data"])
    first, house = S.first_day(a), S.houses(a)
    last = " ".join(filter(None, (S.last_day(a), a.get("end_date_modifier"))))  # "und folgende Tage": the sale ran on
    fields = fields_of(field("Auction house", house), field("City", a.get("city")), field("Country", a.get("country")), field("First day", first), field("Last day", last),
                       field("Catalogue number", catalog), field("Lots in the Getty data", lots or NO_LOTS), field("Source", SALE_CREDIT))
    out.add(f"sale:{catalog}", "sale", title=doc["title"], artist=None, source={"name": SALE_SOURCE, "ref": catalog, "credit": SALE_CREDIT}, fields=fields, numbers=[],
            compare={"date": [first], "location": [a.get("city")]}, text=" ".join(filter(None, (house, a.get("city"), a.get("country"), catalog))), unit=catalog)


def add_lot(out: Output, doc: dict[str, Any]) -> None:
    """A lot's facts as written. Sellers and buyers are shown and searched without a street address or telephone number (Jason, d1417)."""
    a = values_of(doc, S.LOT)[0]
    catalog, title = a["catalog_number"], a.get("title")
    artists = plain_list(a.get("artist_names"))
    written = "; ".join(artists) or None
    day = S.lot_day(a)
    attribution = "; ".join(plain_list(a.get("attribution_qualifiers"))) or None
    sellers, buyers = parties("Seller as stated", a.get("seller_names")), parties("Buyer as stated", a.get("buyer_names"))
    first_price = "Hammer price" if a.get("transaction") == SOLD else "Price as stated"
    fields = fields_of(field("Artist as written", written), field("Attribution as stated", attribution), field("Title as written", title), field("Title note", a.get("title_modifier")), field("Object type", a.get("object_type")), field("Materials", a.get("materials")),
                       field("Size as stated", a.get("dimensions")), field("Lot number", a.get("lot_number")), field("Sale date", day),
                       *sellers, *buyers, field("Outcome as written", a.get("transaction")),
                       field(first_price, price(a, "price_1_amount_verbatim", "price_1_currency")), field("Price note", a.get("price_1_note")),
                       field("Second price as stated", price(a, "price_2_amount_verbatim", "price_2_currency")), field("Second price note", a.get("price_2_note")),
                       field("Third price as stated", price(a, "price_3_amount_verbatim", "price_3_currency")), field("Third price note", a.get("price_3_note")),
                       field("Starting price", price(a, "start_price_amount_verbatim", "start_price_currency")), field("Starting price note", a.get("start_price_note")),
                       field("Estimate", price(a, "estimate_amount_verbatim", "estimate_currency")), field("Estimate note", a.get("estimate_note")), field("Sale", f"sale:{catalog}"), field("Source", SALE_CREDIT))
    out.add(f"sale_lot:{a['key']}", "sale_lot", title=title, artist=written, source={"name": SALE_SOURCE, "ref": f"{catalog}, lot {a.get('lot_number')}", "credit": SALE_CREDIT}, fields=fields, numbers=[],
            compare={"title": [title], "artist": artists, "date": [day], "size": [a.get("dimensions")]}, people=artists,
            text=" ".join(filter(None, (attribution, *(f["value"] for f in (*sellers, *buyers) if f), a.get("title_modifier"), a.get("object_type"), a.get("materials"), catalog, a.get("lot_number")))), unit=catalog)


def auction_records(out: Output, versions: list[dict[str, Any]]) -> None:
    for doc in versions:
        if doc["doc_kind"] == S.SALE:
            add_sale(out, doc)
        elif doc["doc_kind"] == S.LOT:
            add_lot(out, doc)


def wikidata_records(out: Output, versions: list[dict[str, Any]], images: F.Images) -> None:
    items: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for doc in versions:
        if doc["doc_kind"] == "stated_number":
            items[values_of(doc, "stated_number")[0]["qid"]].append(values_of(doc, "stated_number")[0])
    for qid, rows in items.items():
        first = rows[0]
        titles = list(dict.fromkeys(t for r in rows for t in plain_list(r.get("titles_verbatim")) or [r.get("title")]))
        creators = list(dict.fromkeys(c for r in rows for c in plain_list(r.get("creator_name"))))
        numbers = [number("wikidata", qid, "stated")] + [number("munich", r["number_verbatim"], "stated") for r in rows]
        others = json.loads(first.get("other_ids") or "{}")
        # Wikidata's JdP value is the Jeu de Paume database's number, another list from the notices' JDP references.
        numbers += [number("jdp_database" if k == "jdp" else k, v, "stated") for k, v in sorted(others.items())]
        sizes = [s for r in rows for s in F.stated_sizes(r.get("sizes_verbatim"))]
        pairs = [[float(h), float(w)] for r in rows for h in plain_list(r.get("heights_cm"))[:1] for w in plain_list(r.get("widths_cm"))[:1]]
        picture = images.add(first.get("image_path"), first.get("image_licence"), "Wikimedia Commons", first.get("title") or qid)
        note = F.LEFT_OUT_IMAGE if first.get("image_path") and not picture else None
        fields = fields_of(field("Item", qid), *[field("Title", t) for t in titles], *[field("Artist", c) for c in creators], field("Kind of object", first.get("object_type")),
                           *[field("Size as stated", s) for s in dict.fromkeys(sizes)], *[field("Munich number stated", r["number_verbatim"]) for r in rows],
                           *[field(f"{k.upper()} stated", v) for k, v in sorted(others.items())])
        compare = {"title": titles, "artist": creators, "material": [first.get("object_type")], "size": list(dict.fromkeys(sizes)), "munich": [r["number_verbatim"] for r in rows],
                   "mnr": [others["mnr"]] if others.get("mnr") else [], "wikidata": [qid]}
        out.add(f"wikidata:{qid}", "wikidata", title=first.get("title") or qid, artist=", ".join(creators) or None, source={"name": "Wikidata", "ref": qid, "url": F.wikidata_url(qid)},
                fields=fields, numbers=numbers, compare=compare, images=[picture] if picture else [], people=creators, text=" ".join(titles), size=pairs, image_note=note, unit=qid)


def museum_records(out: Output, versions: list[dict[str, Any]], images: F.Images, ledgers: dict[str, list[str]]) -> None:
    for doc in versions:
        if doc["doc_kind"] != "museum_painting":
            continue
        p = values_of(doc, "museum_painting")[0]
        events = F.events_of(doc)
        artists = plain_list(p.get("artist_names"))
        institution = p.get("institution") or "Museum"
        picture = images.add(p.get("image_path"), p.get("image_licence"), institution, p.get("title") or "")
        chain = chain_from_steps(events, f"{institution}: its published ownership history") if events else None
        fields = fields_of(field("Museum", institution), field("Accession number", p.get("accession_number")), field("Title", p.get("title")), field("Artist", ", ".join(artists)),
                           field("Made", p.get("made_year")), field("Acquired", p.get("acquisition_year")), field("Size as stated", p.get("dimensions_verbatim")),
                           field("Ownership history", p.get("provenance_verbatim")))
        pair = [float(p["height_cm"]), float(p["width_cm"])] if p.get("height_cm") and p.get("width_cm") else None
        numbers = [number("inventory", p["accession_number"], "stated")] if p.get("accession_number") else []
        compare = {"title": [p.get("title")], "artist": artists, "date": [str(p["made_year"])] if p.get("made_year") else [], "size": [p.get("dimensions_verbatim")],
                   "inventory": [p.get("accession_number")], "location": [institution]}
        record = out.add(doc["entity"], "museum", title=p.get("title"), artist=", ".join(artists) or None, source={"name": institution, "ref": p.get("accession_number"), "url": museum_page(doc["entity"], p.get("accession_number"))},
                         fields=fields, numbers=numbers, compare=compare, images=[picture] if picture else [], chain=chain,
                         people=[*artists, *(e.get("party_name") or "" for e in events)], text=p.get("provenance_verbatim") or "", size=[pair] if pair else [],
                         unit=" ".join(filter(None, (institution, p.get("accession_number")))))
        record["ledger"] = ledgers.get(doc["entity"], [])


def ledger_records(out: Output, versions: list[dict[str, Any]]) -> dict[str, list[str]]:
    ledgers: dict[str, list[str]] = collections.defaultdict(list)
    for doc in versions:
        if doc["doc_kind"] != "ledger_entry":
            continue
        e = values_of(doc, "ledger_entry")[0]
        rid = f"ledger:{e['entry_key']}"
        ledgers[doc["entity"]].append(rid)
        out.confirmed.append((doc["entity"], rid, "ledger", "The museum cites this entry"))
        if rid not in out.records:
            add_ledger_entry(out, rid, e)
    return ledgers


def add_ledger_entry(out: Output, rid: str, e: dict[str, Any], more: Iterable[Optional[dict[str, Any]]] = (), ref: Optional[str] = None) -> None:
    sale = " ".join(filter(None, (e.get("price_amount"), e.get("price_currency"))))
    bought = " ".join(filter(None, (e.get("purchase_amount"), e.get("purchase_currency"))))
    fields = fields_of(field("Dealer", e.get("dealer")), field("Entry", e.get("entry_key")), field("Title in the ledger", e.get("title")), field("The museum cites", e.get("cited_text")),
                       field("Entered", e.get("entry_year")), field("Sold", e.get("sale_year")), field("Sale price", sale), field("Purchase price", bought), *more)
    out.add(rid, "ledger", title=e.get("title"), artist=None, source={"name": e.get("dealer"), "ref": ref or e.get("entry_key"), "url": F.clean(e.get("page_image_url")), "url_label": "The ledger page"},
            fields=fields, numbers=[number("ledger", e["entry_key"], "stated")], compare={"title": [e.get("title")], "date": [str(e["entry_year"])] if e.get("entry_year") else []},
            people=[e.get("dealer") or ""], text=e.get("cited_text") or "", unit=ref or e.get("entry_key"))


def named_ledger_records(out: Output, rows: list[tuple[str, Any, dict[str, Any]]], entries: dict[str, dict[str, Any]]) -> None:
    """A record for each ledger entry that names someone and that no museum cites, in the same fields.
    An entry sharing its number with another says so, and which book it is in."""
    for view, _subject, row in rows:
        entity = row["s_entity"]
        if view.split(":")[-1] != DEALER_CHECK or row.get("outcome") != "finding" or not entity.startswith("ownership:ledger:"):
            continue
        ref = entity.removeprefix("ownership:ledger:")
        rid = f"ledger:{ref}"
        if rid in out.records:
            continue
        if ref not in entries:
            raise SystemExit(f"a ledger entry that names someone is not in the ledger file: {ref}")
        a = entries[ref]
        number_read = str(a["pi_record_no"])
        where = ", ".join(f"{word} {a[key]}" for word, key in (("stock book", "stock_book_no"), ("page", "page_number"), ("row", "row_number")) if F.clean(a.get(key)))
        shared = f"The Getty index gives the number {number_read} to more than one stock book entry. This is the one with key {ref}{f', in {where}' if where else ''}." if ref != number_read else None
        e = {"entry_key": number_read, "dealer": F.clean(a.get("dealer")), "title": F.clean(a.get("title")), "entry_year": F.clean(a.get("entry_date_year")), "sale_year": F.clean(a.get("sale_date_year")),
             "price_amount": F.clean(a.get("price_amount_verbatim")), "price_currency": F.clean(a.get("price_currency")), "purchase_amount": F.clean(a.get("purchase_amount_verbatim")),
             "purchase_currency": F.clean(a.get("purchase_currency")), "page_image_url": a.get("page_image_url")}
        add_ledger_entry(out, rid, e, [field("Where in the ledger", where), field("Artist in the ledger", ", ".join(a.get("artist_names") or [])), field("Shared number", shared)],
                         ref=", ".join(filter(None, (number_read, where or ref))) if shared else None)


def notice_records(out: Output, versions: list[dict[str, Any]], pages: dict[str, dict[str, list[str]]]) -> None:
    stated: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for doc in versions:
        if doc["doc_kind"] == "mnr_statement":
            stated[doc["entity"]].append(values_of(doc, "mnr_statement")[0])
    for doc in versions:
        if doc["doc_kind"] != "french_notice":
            continue
        notice = values_of(doc, "french_notice")[0]
        ref = notice["ref"]
        page = pages.get(ref) or {}
        fields: list[dict[str, Any]] = []
        for name, texts in page.items():
            if name in NOTICE_FURNITURE:
                continue
            for text in dict.fromkeys(texts):
                made = field(name, text, lang="fr")
                if made:
                    fields.append(made)
        if not page:
            fields = fields_of(field("Titre", notice.get("title"), lang="fr"), field("Auteur / exécutant / collecteur", notice.get("artist_verbatim"), lang="fr"),
                               field("Numéro d'inventaire", notice.get("inventory_number"), lang="fr"), field("Dimensions", notice.get("dimensions_verbatim"), lang="fr"),
                               field("Historique", notice.get("provenance_verbatim"), lang="fr"))
        kind = "jdp" if notice.get("collection") == "jdp" else "mnr"
        numbers = [number(kind, ref, "stated", notice.get("inventory_number") or ref)]
        extracted = values_of(doc, "notice_number")
        for n in extracted:
            numbers.append(number("munich" if n.get("names_depot") else "other", n["number"], "extracted", sentence=n.get("sentence_verbatim")))
        numbers += linz_of_notice(page or {"Historique": [notice.get("provenance_verbatim") or ""]})
        for s in stated.get(doc["entity"], []):
            numbers.append(number("wikidata", s["qid"], "stated", sentence=f"Wikidata states this MNR record and Munich number {s['number_verbatim']}."))
        first = lambda *names: [t for name in names for t in dict.fromkeys(page.get(name) or [])]
        size = notice_size(notice.get("dimensions_verbatim"))
        compare = {"title": [notice.get("title")] + [t for t in first("Ancien titre", "Autre titre") if t != notice.get("title")], "artist": [notice.get("artist_verbatim")],
                   "former": first("Anciennes attributions", "Ancienne attribution"), "size": [notice.get("dimensions_verbatim")], "material": first("Domaine", "Technique"),
                   "date": first("Siècle", "Millénaire"), "munich": [n["verbatim"] for n in numbers if n["kind"] == "munich"], "linz": [n["verbatim"] for n in numbers if n["kind"] == "linz"],
                   "mnr": [notice.get("inventory_number")] if kind == "mnr" else [], "wikidata": [s["qid"] for s in stated.get(doc["entity"], [])],
                   "marks": first("Marques", "Inscriptions"), "location": first("Localisation", "Établissement affectataire")}
        url = f"https://www.pop.culture.gouv.fr/notice/{'mnr' if kind == 'mnr' else 'jdp'}/{ref}"
        out.add(doc["entity"], "notice", title=notice.get("title"), artist=F.clean(notice.get("artist_verbatim")),
                source={"name": "French MNR notice" if kind == "mnr" else "French Jeu de Paume notice", "ref": notice.get("inventory_number") or ref, "url": url},
                fields=fields, numbers=numbers, compare=compare, chain=chain_from_history(notice.get("provenance_verbatim"), "The notice's Historique"),
                people=[notice.get("artist_verbatim") or "", *first("Anciennes attributions", "Ancienne attribution")], text=" ".join(f["value"] for f in fields if f["label"] != F_WARNING),
                size=[size] if size else [], image_note="The notice's photographs are rights-held, so they are not shown here. See them on the notice.", unit=notice.get("inventory_number") or ref)


#: The words the catalogue rows of the Munich photographs carry for their terms; the image rule reads them as the
#: National Archives' "no use restriction stated".
MUNICH_PHOTO_RIGHTS = f"{F.NARA_PREFIX}; use restriction not stated in the row read"
#: What ties a photograph to an object. The catalogue files each photograph under "260-MP-<number>", and that number
#: is the Munich number: it agreed on every one of the 162 photographs a reader had linked to a number before.
MUNICH_PHOTO_NUMBER = "The National Archives files this photograph under reference number 260-MP-{ref}. In this series the reference is the Munich number."


def add_photo_card(out: Output, row: dict[str, Any], images: F.Images) -> bool:
    """One record of the Munich photographs (series 260-MP): the photographs of an object taken at the Munich collecting
    point, filed under its Munich number. Its frames are the copies held here; a record with no held frame is left out,
    and so is a microfilm target. It states its reference number and nothing about the object: the catalogue gives no
    subject, artist or date for a photograph."""
    title = F.clean(row.get("title_verbatim")) or ""
    if row.get("series") != "munich_photos" or title.startswith("Microfilm target"):
        return False
    naid = str(row["naid"])
    refs = [r for r in (F.clean(x) for x in F.json_list(row.get("photo_refs"))) if r]
    words = ", ".join(f"260-MP-{r}" for r in refs) or f"record {naid}"
    frames = row.get("images") or []
    pictures = []
    for i, image in enumerate(frames, 1):
        url = image.get("download_url") or ""
        oid = image.get("object_id") or url.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        roll = image.get("roll") or row.get("roll") or "x"
        shown = images.add(f"nara/munich_photos/{roll}/{oid}.jpg", MUNICH_PHOTO_RIGHTS, "National Archives", f"Munich photograph {words}, image {i} of {len(frames)}")
        if shown:
            pictures.append(shown)
    if not pictures:
        return False
    numbers = [number("naid", naid, "stated"), *(number("munich", r, "stated", sentence=MUNICH_PHOTO_NUMBER.format(ref=r)) for r in refs)]
    out.add(f"photo:naid-{naid}", "photo", title=f"Munich photograph {words}", artist=None,
            source={"name": "National Archives", "ref": f"Munich photograph {words}", "url": f"{NARA_IMAGE_HOST}id/{naid}"},
            fields=fields_of(field("Title in the catalogue", title), field("Reference number", ", ".join(refs) or None), field("Series", "Munich photographs (260-MP)"),
                             field("Microfilm publication", row.get("microfilm")), field("Roll", row.get("roll")), field("National Archives identifier", naid)),
            numbers=numbers, compare={"munich": [f"{r} (the photograph's reference number)" for r in refs]}, images=pictures, unit=f"Munich photograph {words}")
    return True


def photo_records(out: Output, versions: list[dict[str, Any]], images: F.Images) -> None:
    for doc in versions:
        if doc["doc_kind"] != "photo_link":
            continue
        link = values_of(doc, "photo_link")[0]
        if link.get("label") != F.PHOTO_LINK_LABEL:
            raise SystemExit(f"a photo link without its label: {doc['version']}")
        qid, verbatim = link["qid"], link["number_verbatim"]
        rid = f"photo:{qid}-{F.slug(verbatim)}"
        rights = link.get("image_licence")
        pictures = [p for p in (images.add(link.get("front_path"), rights, "National Archives", f"Munich photo for {verbatim}, front"),
                                images.add(link.get("back_path"), rights, "National Archives", f"Munich photo for {verbatim}, back")) if p]
        out.add(rid, "photo", title=f"Munich photo for number {verbatim}", artist=None, source={"name": "National Archives", "ref": f"Munich photo, number {verbatim}", "url": None},
                fields=fields_of(field("Munich number", verbatim), field("Linked Wikidata item", qid), field("How the link was made", link["label"])),
                numbers=[number("munich", verbatim, "link"), number("wikidata", qid, "link")], compare={"munich": [f"{verbatim} (from the confirmed link)"], "wikidata": [f"{qid} (from the confirmed link)"], "link": [link["label"]]}, images=pictures, unit=f"Munich photo {verbatim}")
        out.confirmed.append((rid, f"wikidata:{qid}", "photo", link["label"]))


# Streamed records: the held text sources (in the records snapshot) and the museums and wikidata
# sources (read again from the data root by their own readers). Each record is made, checked and
# written one at a time, so none of these kinds is ever held whole. See NOTES-export-all.md.

#: How a source's records may be shown. OPEN: every field this export shows. REFERENCE ONLY: the title as
#: the source gives it, its identifying numbers, maker and date where those are fields of their own, the
#: source's name and the link; no text, description, provenance, comment or owner, in the record or in search.
#: WITHHELD: nothing.
OPEN, REFERENCE, WITHHELD = "open", "reference only", "withheld"
REFERENCE_NOTE = "The source states no terms for reuse. Only its reference is shown; read the original at the link."
UK_ATTRIBUTION = "Contains public sector information licensed under the Open Government Licence v3.0."
#: Each source's terms, as its NOTE.md on the host or its reader states them (read by the coordinator on
#: 2026-11-10), and what follows from them. The one place this export decides what a source may show.
#: A source not named here is withheld and counted.
TERMS = {
    "uk_sap": (OPEN, "All content is available under the Open Government Licence v3.0, except where otherwise stated"),
    "na_snk": (OPEN, "Nationaal Archief general conditions, article 4: available for reuse unless stated otherwise"),
    # One wording per museum: a record never carries another museum's terms.
    "museums_github": (OPEN, "CC0 per the GitHub licence field (metadata only)"),
    "museums_github_mia": (OPEN, "CC0 per the GitHub licence field, with optional credit; images excluded (metadata only)"),
    "smithsonian_cc0": (OPEN, "CC0, as the record's own usage field states"),
    "getty_descriptions": (OPEN, "The Sales Catalogs dataset is offered under the Creative Commons CC0 1.0 Universal Public Domain Dedication (sales_catalogs.README.md)"),
    "goupil": (OPEN, "CC0 1.0 Universal: the goupil.LICENSE file held beside the stock books is its legal code"),
    "nara_albums": (OPEN, "US National Archives catalogue record; its use restriction field reads Unrestricted"),
    "at_beirat": (REFERENCE, "Impressum names the owner only, no reuse statement."),
    "buehrle": (REFERENCE, "No terms found."),
    "ru_lostart": (REFERENCE, "Footer copyright only, no reuse statement."),
    "yale_lux": (REFERENCE, "Terms silent, label until read"),
    "smithsonian": (REFERENCE, "CC0 wording not read (403); check each record's usage field before reuse; this record has no usage field"),
    "err": (REFERENCE, "The site is silent on reuse"),
    "wikidata": (REFERENCE, "No terms file is held beside the Wikidata query results (terms unchecked)"),
    "nara_albums_unstated": (REFERENCE, "US National Archives catalogue record; its use restriction field is empty or not one the export knows"),
    # A restriction the record itself states is a restriction, not silence.
    "smithsonian_restricted": (WITHHELD, "restricted: the record's own usage field states conditions other than CC0"),
    "nara_albums_restricted": (WITHHELD, "restricted: the record's use restriction field reads Restricted"),
    "nl_rc": (WITHHELD, "reuse limit in the Dutch Restitutions Committee folder note"),
    "de_bk": (WITHHELD, "reuse limit in the German Advisory Commission folder note"),
    "nepip": (WITHHELD, "reuse limit in the NEPIP folder note"),
}
#: The source of each kind of document. Smithsonian records and National Archives albums depend on the record's own usage field.
DOC_SOURCE = {"uk_panel_report": "uk_sap", "at_board_decision": "at_beirat", "de_commission_recommendation": "de_bk", "nl_committee_advice": "nl_rc",
              "buehrle_report": "buehrle", "aliu_report": "aliu", "ru_lostart_page": "ru_lostart", "ru_lostart_object": "ru_lostart",
              "na_snk_inventory": "na_snk", "na_snk_unit": "na_snk", "nepip_row": "nepip", "openartdata_page": "openartdata", "openartdata_name": "openartdata",
              "getty_sale_description": "getty_descriptions", "getty_catalogue_copy": "getty_descriptions",
              "mia_object": "museums_github_mia", "moma_artwork": "museums_github", "nga_object": "museums_github", "tate_artwork": "museums_github",
              "smithsonian_record": None, "yale_object": "yale_lux", "museums_read_summary": "museums_reader",
              "wd_painting_list_entry": "wikidata", "wd_filter_image": "wikidata", "wd_registry_id": "wikidata", "wd_item_fields": "wikidata",
              "commons_file_licence": "commons", "goupil_stock_entry": "goupil", "err_card": "err", "nara_err_album": None,
              "wikidata_read_summary": "wikidata_reader"}
#: Documents left out for a reason other than their terms.
LEFT_OUT = {
    "aliu_report": "names people beside words of accusation; the export shows a 1945-46 name only as a lead, with its mark (see the module docstring); needs a decision",
    "openartdata_page": "a copy of the ALIU red-flag list: names beside words of accusation; needs a decision",
    "openartdata_name": "a name from the ALIU red-flag list beside words of accusation; needs a decision",
    "ru_lostart_page": "a listing page: each object it lists is its own record",
    "getty_catalogue_copy": "a helper row: where a copy of a catalogue is held",
    "wd_painting_list_entry": "no title or maker: only the item's number, image file and four Wikidata fields",
    "wd_filter_image": "a helper row: an image file's Commons licence",
    "commons_file_licence": "a helper row: an image file's Commons licence",
    "museums_read_summary": "the reader's counts, written to the meta as readers.museums",
    "wikidata_read_summary": "the reader's counts, written to the meta as readers.wikidata",
}
MIA_SECOND_COPY = "a second copy of a Mia object; the copy in the folder Mia's readme names is shown, else the first copy read"
ALBUM_AGAIN = "another reading of a National Archives record already shown; the first in the files' fixed order is shown"
NO_TERMS = "no terms are recorded for this source"
#: Kinds of record written as a stream, after ``KINDS``, in the order search groups use.
STREAMED_KINDS = {"ruling": "Restitution panel ruling", "report": "Research report", "lost_object": "Lost object (Russian catalogue)",
                  "archive_unit": "Archive file (Dutch SNK archive, 2.08.42)", "sale_catalogue": "Auction catalogue (Getty description)",
                  "museum_open": "Museum record (open data)", "wikidata_entry": "Wikidata painting record", "wikidata_registry": "Wikidata registry number",
                  "goupil": "Dealer stock book entry (Goupil)", "err_card": "ERR card", "err_album": "ERR or Hitler album (National Archives)"}
HELD_ISSUERS = {"uk_sap": "UK Spoliation Advisory Panel", "at_beirat": "Austrian Art Restitution Advisory Board", "buehrle": "Bührle collection reports"}
RU_SOURCE = "Russian catalogue of lost cultural property (lostart.ru)"
SNK_SOURCE = "Nationaal Archief, inventory 2.08.42 (Stichting Nederlands Kunstbezit)"
GOUPIL_SOURCE = "Getty Provenance Index, Goupil & Cie stock books"
GOUPIL_CREDIT = "Data from the Getty Provenance Index, Goupil & Cie stock books, Getty Research Institute, CC0. Modified: reshaped into records."
DESCRIPTION_CREDIT = ("Data from the Getty Provenance Index, Sales Catalogs, Getty Research Institute, CC0. "
                      "Modified: sale descriptions reshaped into records, without their seller, expert and location columns and notes.")
#: Capital letters, Latin-1 included, without the multiplication sign × (U+00D7) that sits among them.
CAP = "A-ZÀ-ÖØ-Þ"
#: Words of a street address or a telephone number (d1417, d1418): a street word or its abbreviation in French,
#: English, German, Dutch, Italian or Spanish, a street-name ending, a well-known street with no street word, or a
#: telephone word. Dropping a harmless value is accepted; letting an address through is not.
ADDRESS_WORDS = re.compile(
    r"\b(?:rue|boulevard|bd|avenue|ave|av|place|pl|quai|faubourg|fbg|impasse|passage|cours|chemin|chaussée|cité|villa|street|st|road|rd|lane|ln|"
    r"square|sq|terrace|gardens|crescent|mews|strasse|straße|str|gasse|platz|allee|weg|ufer|damm|stieg|straat|gracht|laan|plein|kade|singel|steeg|"
    r"via|viale|piazza|calle|avenida|paseo|plaza)\b\.?"
    r"|\w(?:stra(?:ss|ß)e|gasse|platz|allee|straat|gracht|laan|plein|kade|damm|ufer|weg|stieg)\b|\wstr\."
    r"|\b(?:pall mall|broadway|piccadilly|picadilly|unter den linden|jungfernstieg|kurf(?:ü|ue)rstendamm|ku'damm|champs[- ][ée]lys[ée]es)\b"
    r"|\b(?:t[ée]l[ée]phone|telephone|telefoon|telefon|telephon|phone|fernruf|fernsprecher|t[ée]l|tel)\b", re.I)
ADDRESS_REASON = "may hold a street address or telephone number (d1417, d1418)"
CONTACT_REASON = "a contact or address column (d1417, d1418)"
#: Words before a number that make it a catalogue, folio, lot, page or volume number, not a house number.
TITLE_LABELS = {"fo", "fol", "folio", "no", "nos", "nr", "n°", "nº", "lot", "lots", "vol", "page", "p", "pp", "fig", "cat", "inv", "stock",
                "numéro", "numero", "number", "pl", "plate"}
#: Words before a number that make it a year ("in 1902", "en 1902", "le 3 mai 1902", "c. 1900").
YEAR_LABELS = {"in", "en", "le", "from", "until", "since", "c", "ca", "circa", "vers"}
NUMBER_LABELS = TITLE_LABELS | YEAR_LABELS
MONTHS = {"january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december",
          "janvier", "février", "fevrier", "mars", "avril", "mai", "juin", "juillet", "août", "aout", "septembre", "octobre", "novembre", "décembre",
          "decembre", "januar", "februar", "märz", "maerz", "juni", "juli", "oktober", "dezember", "januari", "februari", "maart", "mei", "augustus",
          "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept", "oct", "okt", "nov", "dec", "dez"}
#: Words and signs that make a number beside them a price.
CURRENCY = {"fr", "frs", "franc", "francs", "f", "fl", "florin", "florins", "gulden", "livre", "livres", "lire", "lira", "mark", "marks", "mk",
            "dollar", "dollars", "pound", "pounds", "guinea", "guineas", "gns", "rouble", "roubles", "ruble", "rubles", "peso", "pesos", "thaler",
            "thalers", "£", "$", "€"}
#: A title of a person: in a note column the house-number rule applies only beside one.
PERSON_TITLE = re.compile(r"(?:^|[\s,(;])(?:M|MM|Mme|Mmes|Mlle|Mr|Mrs|Miss|Sir|Lady|Lord|Herr|Herrn|Frau|Dr)\b\.?|c/o")
#: A house number: 1 to 4 digits, perhaps with a letter, bis or ter ("12a", "7bis", "14ter").
HOUSE_NUMBER = r"\d{1,4}(?:bis|ter|[a-z])?"
#: A capitalised word then a house number ("Saavedra 259"), or a house number then, after an optional comma or dot and
#: an optional "the", a capitalised word ("41, Picadilly", "64 Wexford Gate", "12. Kensington Gore", "5 the Boltons").
WORD_THEN_NUMBER = re.compile(rf"\b([{CAP}][\w'’-]*)\.?\s+({HOUSE_NUMBER})\b(?![/.,]?\d)")
NUMBER_THEN_WORD = re.compile(rf"(?<![\w/.,$£€])({HOUSE_NUMBER})\b(?![/.]\d)[.,]?\s+(?:the\s+)?([{CAP}][\w'’-]*)")


def is_year(number: str) -> bool:
    return len(number) == 4 and number.isdigit() and 1500 <= int(number) <= 2099


def word_before(text: str, at: int) -> str:
    """The word before position ``at``, lowercased, without its trailing dot or comma."""
    return (text[:at].split()[-1:] or [""])[0].lower().strip(".,;:")


def word_after(text: str, at: int) -> str:
    found = re.match(r"[\s.,;:]*([^\s,;:]+)", text[at:])
    return found.group(1).lower().strip(".,;:") if found else ""


def numbered_place(text: str) -> bool:
    """A house number beside a place-like word, in either order. Not a house number: a day before a month name
    ("12 mai 1890"), a year (1500 to 2099) with no street word beside it, a price (beside a currency word or sign),
    a measurement ("36 × 104"), or a number after a catalogue, folio, lot or page label, unless a street word or
    two capitalised words follow ("No. 4 Hyde Park Gate")."""
    for found in WORD_THEN_NUMBER.finditer(text):
        word, number = found.group(1), found.group(2)
        after = word_after(text, found.end())
        if word.lower() in NUMBER_LABELS | MONTHS | CURRENCY or after in MONTHS | CURRENCY or re.match(r"\s*[x×X]\s*\d", text[found.end():]):
            continue
        if is_year(number) and not (ADDRESS_WORDS.fullmatch(word) or ADDRESS_WORDS.match(text[found.end():].lstrip())):
            continue
        return True
    for found in NUMBER_THEN_WORD.finditer(text):
        number, word = found.group(1), found.group(2)
        rest = text[found.start(2):]
        street = bool(ADDRESS_WORDS.match(rest) or ADDRESS_WORDS.search(" ".join(rest.split()[:3])))
        two_names = bool(re.match(rf"[{CAP}][\w'’-]*\s+[{CAP}]", rest))
        before = word_before(text, found.start())
        if word.lower() in MONTHS | CURRENCY or before in CURRENCY or text[max(0, found.start() - 1):found.start()] in ("$", "£", "€"):
            continue
        if is_year(number) and not street:
            continue
        if before in NUMBER_LABELS | MONTHS and not (street or two_names):
            continue
        return True
    return False


def street_or_phone_word(text: str) -> bool:
    """A street or telephone word of ``ADDRESS_WORDS``, except "St" before a capitalised place name in a value with no
    digit ("St Petersbourg", "St. Louis") and "Tel" with no digit after it (the surname in "M. Tel")."""
    digits = any(ch.isdigit() for ch in text)
    for found in ADDRESS_WORDS.finditer(text):
        word = found.group(0).rstrip(".").lower()
        rest = text[found.end():]
        if word == "st" and not digits and re.match(rf"\.?\s*[{CAP}]", rest):
            continue
        if word in ("tel", "tél") and not re.match(r"[.:]?\s*\d", rest):
            continue
        return True
    return False


#: Years in brackets, or one year closing the value: a person's dates beside their name.
LIFE_YEARS = re.compile(r"\(\s*(?:1[5-9]|20)\d\d\s*(?:[-–]\s*(?:1[5-9]|20)\d\d)?\s*\)|,?\s*\b(?:1[5-9]|20)\d\d\s*$")
#: Numbers in a name value that are no house number: an ordinal ("7th Bart.", "2e"), a number after a number word
#: ("voir n°751", "voir n° 571", "No. 12", "numbers 27564a") and a number alone in brackets ("(625)").
NOT_A_HOUSE = re.compile(r"\b\d+(?:st|nd|rd|th|e|er|ère|ème|me)\b\.?|(?:\bn\s?[°º]|\b(?:no|nos|nr|num[ée]ros?|numbers?)\b\.?)\s*\d[\w-]*|\(\s*\d+\s*\)", re.I)
#: A house number before a street with no street word, or with a misspelt or shortened one: "60 de Courcelles",
#: "15 ue du Colisée", "7rue Laffitte", "34 bd Haussmann". The number is no year, and a capitalised name follows the
#: particle (after one word at most that is no count of pictures or of time: "12 ferme des Mathurins" is an address,
#: "2 oeuvres de Millet" is not) or the short word (three letters at most, and not a month, an article or a joining
#: word: "3 tableaux Corot" and "12 mai" are no address).
BARE_STREET = re.compile(r"(?<![\d/.,])\b(?!(?:1[5-9]|20)\d\d\b)\d{1,4}\s*(?:bis|ter)?,?\s*(?:(?:(?!(?:[oœ]e?uvres?|tableaux?|dessins?|aquarelles?|toiles?|pi[èe]ces?|lots?|vues?|[ée]tudes?|sujets?|esquisses?|pastels?|gravures?|panneaux?|pendants?|peintures?|portraits?|paysages?|mois|jours?|ans?|francs?)\b)[a-zà-ÿ]{1,12}\.?\s+)?(?:de la |de l['’]|du |des |de |d['’])|rue\s+|\s(?!(?:mai|the|et|ou|le|la|les|un|une|en|au|aux|and|of|par|sur)\b)[a-zà-ÿ]{1,3}\.?\s+)\s*[A-ZÀ-Þ]")


def name_address(text: Any) -> bool:
    """A name value to withhold: one holding a street or telephone word, or a house number beside a place or before a
    street named with no street word ("60 de Courcelles"); and, where the value names a person by a title (M., Mme,
    Mr, Sir, Herr ...), one holding any number that is not the person's years, an ordinal ("7th Bart.") or a number
    after a number word ("voir n°751"). A value with no such title (a firm, a sale, a date) keeps its numbers."""
    text = str(text)
    if street_or_phone_word(text) or numbered_place(text) or BARE_STREET.search(text):
        return True
    rest = NOT_A_HOUSE.sub(" ", LIFE_YEARS.sub(" ", text))
    return bool(PERSON_TITLE.search(rest)) and bool(re.search(r"\d", rest))


#: After an artist's name: a number that is no year, a capitalised word, another word, and a second capitalised word
#: ("11 Kellenhoff meg Franckfort"). "Rousseau 2 Tableaux" and "Teniers 2 the younger" are not that.
MAKER_THEN_ADDRESS = re.compile(r"(?<![\d/.,])\b(?!(?:1[5-9]|20)\d\d\b)\d{1,4}[a-z]?,?\s+[A-ZÀ-Þ][\w'’-]+\s+[\w'’.-]+\s+[A-ZÀ-Þ]")


def maker_address(text: Any) -> bool:
    """An artist's name value to withhold: one that goes on to a street address ("Ph. R., Kaiserstrasse 11"): a numbered
    street, or a number that is no year followed by a capitalised word and a place after it. A street
    word alone withholds nothing here: "Villa" is a painter's name."""
    text = str(text)
    rest = NOT_A_HOUSE.sub(" ", LIFE_YEARS.sub(" ", text))
    return bool(NUMBERED_STREET.search(text)) or bool(BARE_STREET.search(rest)) or bool(MAKER_THEN_ADDRESS.search(rest))


def note_address(text: Any) -> bool:
    """A note value to withhold: one holding a street or telephone word, or a house number beside a place in a value
    that also names a person by a title (M., Mme, Mr, Sir, Herr, c/o ...). A note's other numbers are dates, prices,
    sizes and counts, so they alone withhold nothing."""
    text = str(text)
    return street_or_phone_word(text) or (bool(PERSON_TITLE.search(text)) and numbered_place(text))


def address_like(text: Any) -> bool:
    """A place value to withhold: any digit (a house or telephone number) or a street or telephone word."""
    text = str(text)
    return any(ch.isdigit() for ch in text) or street_or_phone_word(text)


#: Street words that follow a house number in English ("512 Fifth Avenue", "31 E 72nd St.", "64 Wexford Gate"):
#: at least one name word stands between them, so "27 square ells" is no address.
TRAILING_STREET = (r"(?i:street|st|avenue|ave|road|rd|lane|ln|square|sq|place|pl|terrace|gardens|crescent|mews|row|drive|boulevard|blvd|"
                   r"gate|park|hill|gore|circus)")
#: Street words that come right after the number, before the street's name ("48 Quai de la Fontaine", "6 rue Pavert").
LEADING_WORDS = "rue|quai|boulevard|bd|avenue|av|place|impasse|passage|faubourg|cours|chemin|chaussée|cité|villa|via|viale|piazza|calle|avenida|paseo|plaza"
LEADING_STREET = rf"(?i:{LEADING_WORDS})"
#: The same words with a capital, as a street's name begins ("Via Condotti 61", "Avenue Foch 23").
LEADING_CAPITAL = "(?:" + "|".join(w[0].upper() + w[1:] for w in LEADING_WORDS.split("|")) + ")"
WELL_KNOWN = r"(?i:pall mall|broadway|piccadilly|picadilly|unter den linden|jungfernstieg|kurf(?:ü|ue)rstendamm)"
NAME_TOKEN = rf"(?:[{CAP}][\w'’.-]*|\d{{1,3}}(?i:st|nd|rd|th)?\.?)"
PARTICLE = r"(?i:de|du|des|la|le|les|l'|d'|di|del|della)"
#: A house number that is no part of a larger number or a price ("$25,000").
NUMBER_START = r"(?<![\d,.$£€])\b\d{1,5}(?:bis|ter|[A-Za-z])?"
#: Each form of a numbered street address, by name: the forms that start with the number, then those that end with it.
STREET_FORMS = {
    "trailing": rf"{NUMBER_START},?\s+(?:{NAME_TOKEN}\s+){{1,4}}{TRAILING_STREET}\b\.?",
    "leading": rf"{NUMBER_START},?\s+{LEADING_STREET}\b\.?(?:\s+(?:{PARTICLE}\s*)*[{CAP}][\w'’-]*){{0,3}}",
    "well-known": rf"{NUMBER_START},?\s+{WELL_KNOWN}\b",
    "name-then-number": rf"\b{LEADING_CAPITAL}\b\.?\s+(?:{PARTICLE}\s*)*(?:[{CAP}][\w'’-]*\s+){{1,3}}\d{{1,4}}(?:bis|ter|[a-z])?\b(?![.,]\d)",
    "ending-then-number": rf"\b[{CAP}][\w'’-]*(?:stra(?:ss|ß)e|straat|gracht|gasse|platz|allee|laan|weg|plein|kade|damm|ufer|stieg|str\.)\s*\d{{1,4}}[a-z]?\b",
    "name-str-number": rf"\b[{CAP}][\w'’-]*\s+(?i:str\.|strasse|straße)\s*\d{{1,4}}[a-z]?\b",
    "well-known-then-number": rf"\b{WELL_KNOWN}\s+\d{{1,4}}[a-z]?\b",
}
NUMBERED_STREET = re.compile("|".join(f"(?P<{name.replace('-', '_')}>{form})" for name, form in STREET_FORMS.items()))
#: A telephone word followed by a telephone number.
PHONE_NUMBER = re.compile(r"\b(?i:t[ée]l[ée]phone|telephone|telefoon|telefon|telephon|phone|fernruf|fernsprecher|t[ée]l|tel)\b\.?:?\s*"
                          r"(?:(?i:no|nr|n°)\.?\s*)?\+?\(?\d[\d\s().-]{4,}\d")
#: A telephone number written with no telephone word: a North American number, or one that opens with a country code.
BARE_PHONE = re.compile(r"(?<![\w.-])(?:\(\d{3}\)\s?|\d{3}[\s.-])\d{3}[\s.-]\d{4}(?![\w-])|(?<![\w.])\+\d{1,3}[\s.-]?\(?\d[\d\s().-]{6,}\d")
#: Any e-mail address. Most in the museums' text are an office's, a few are a person's; neither is part of the record.
#: The parts are bounded (a mailbox name is at most 64 characters, a label 63), so a long run of letters or dots with no
#: "@" costs a fixed amount at each position and never the square of its length.
EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){0,6}\.[A-Za-z]{2,24}\b")
#: A telephone number in any of the ways a stamp or a label writes one: after a telephone word ("TEL. 02 11/57 ...",
#: "telefon 61234", "Fernruf 2 34 56"), as a North American number with or without spaces round its dashes
#: ("201 - 865-1234"), with a country code, or under an exchange name ("Plaza 3-4851").
#: "Tel" before "Aviv" is a city and "Ph." before "D" a degree, not a telephone word.
TEL_WORD = r"\b(?i:t[ée]l[ée]phone|telephone|telefoon|tele[fpt]h?on|telef|phone|fernruf|fernspr(?:echer)?|t[ée]l(?!\s+aviv)|ph(?!\.?\s*d\b))\b\.?:?"
MONTH_WORD = r"(?i:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|january|february|march|april|june|july|august|september|october|november|december)"
ANY_PHONE = re.compile(rf"{TEL_WORD}[^\n\d]{{0,15}}\d[\d\s()./-]{{2,24}}\d"
                       r"|(?<![\w.-])(?:\(\d{3}\)\s*|\d{3}\s?[.-]\s?|\d{3}\s)\d{3}\s?[.-]\s?\d{4}(?![\w-])"
                       r"|(?<![\w.])\+\d{1,3}[\s.-]?\(?\d[\d\s().-]{6,}\d"
                       rf"|\b(?!{MONTH_WORD}\b)[A-Z][A-Za-z]{{2,12}} \d-\d{{4}}\b"
                       r"|\b(?!NO\b|NR\b)[A-Z]{2}\.?\s?\d-\d{4}\b")
#: A local number as a stamp writes it, seven digits with a dash ("865-0142"). Only in the text of an inscription, a
#: marking or a signature, where no accession number or span of years is written that way.
LOCAL_PHONE = re.compile(r"(?<![\w.:(-])\d{3}([- ])(\d{4})(?![\w)-])")
#: A word before a number that makes it a catalogue, negative or inventory number, not a telephone number.
NUMBER_WORD_BEFORE = re.compile(r"(?i)(?:\b(?:no|nos|nr|neg|negative|cat|inv|lot|ref|acc)\b\.?|[#°º])\s*$")
EXCHANGE_FORM = re.compile(r"[A-Za-z]+\.? ?\d-(\d{4})")
#: What a museum's text field shows when it holds a telephone number. The number is a stamp's or a label's, and the
#: person's address is almost always written beside it in a form no rule can list, so the whole value is withheld.
PHONE_VALUE_WITHHELD = "(withheld: this text holds a telephone number, and usually the address written with it)"
#: The fields a museum transcribes from the object (a stamp, a label, a signature), and the fields that are its own
#: numbers, dates and names, where a run of digits is an accession number and never a telephone number.
TRANSCRIBED_LABEL = re.compile(r"(?i)inscri|mark|sign|stamp|label")
NUMBER_LABEL = re.compile(r"(?i)number|accession|date|title|dimension|medium|classif|department|credit|identifier|\bid\b")


def holds_phone(text: Any, label: str = "") -> bool:
    """Whether a text holds a telephone number: one of the forms of ``ANY_PHONE`` with five digits or more, or four
    that are no year (so "Telephone, 1956" is not one); and, in a transcribed field, a seven-digit local number. A
    field that is the museum's own number, date or title holds none."""
    text = str(text)
    if NUMBER_LABEL.search(label) and not TRANSCRIBED_LABEL.search(label):
        return False
    for found in ANY_PHONE.finditer(text):
        words = found.group(0)
        exchange = EXCHANGE_FORM.fullmatch(words)
        if exchange and is_year(exchange.group(1)):          # "Sold to Dealer 3-1956" is a month and a year
            continue
        digits = "".join(c for c in words if c.isdigit())
        if len(digits) >= 5 or (len(digits) == 4 and not is_year(digits)):
            return True
    if not TRANSCRIBED_LABEL.search(label):
        return False
    for found in LOCAL_PHONE.finditer(text):
        # Not a number after a number word ("Neg. 123-4567"), a span that ends in a round thousand (a silver mark,
        # "925-1000"), or, written with a space, a number and a year ("332 1975").
        if NUMBER_WORD_BEFORE.search(text[max(0, found.start() - 20):found.start()]) or found.group(2) == "1000" or (found.group(1) == " " and is_year(found.group(2))):
            continue
        return True
    return False


STREET_WITHHELD = "[street address withheld]"
PHONE_WITHHELD = "[telephone number withheld]"
EMAIL_WITHHELD = "[e-mail address withheld]"


#: The longest quoted passage taken for a title. A longer one is a quoted letter or note, which may hold an address.
QUOTED_TITLE = 60


#: The words that say a quoted passage is a work's title ('the picture called "12 The Market Place"').
QUOTE_IS_TITLE = re.compile(r"(?i)\b(?:called|titled|entitled|title[d]?|known as|intitul[ée]e?|dite?|betitelt|genannt|getiteld)\s*:?\s*$")


def in_quotes(text: str, at: int) -> bool:
    """Whether position ``at`` is inside a short quoted passage that the text calls a work's title ('the picture called
    "12 The Market Place"'), not an address. Any other quotation counts for nothing: a label or a memorandum quoted in
    a museum's text ('inscribed "46 Chesterfield Rd."') gives a person's address as readily as the text around it."""
    for opening, closing in (('"', '"'), ("“", "”"), ("«", "»")):
        start = text.rfind(opening, 0, at)
        if start < 0 or (opening == closing and text[:at].count(opening) % 2 == 0):
            continue
        if opening != closing and text.rfind(closing, start, at) >= 0:
            continue
        end = text.find(closing, at)
        if end >= 0 and end - start <= QUOTED_TITLE and QUOTE_IS_TITLE.search(text[:start]):
            return True
    return False


def street_span_kept(text: str, found: re.Match) -> bool:
    """Whether a match is no address after all: after a catalogue, lot or page label; a year (except, in the English
    form, a house number such as "1847 K Street" not after a year word or month); a price; or, in the leading form, a
    lowercase street word ("via", "place", "cours") with no capitalised name after it; or inside a quoted passage
    that the text calls a title (``in_quotes``)."""
    if in_quotes(text, found.start()):
        return True
    starts_with_number = found.lastgroup in ("trailing", "leading", "well_known")
    if not starts_with_number:
        number = re.search(r"\d+", found.group(0)).group(0)
        return is_year(number) or word_after(text, found.end()) in CURRENCY
    number = re.match(r"\d+", found.group(0)).group(0)
    before = word_before(text, found.start())
    if before in TITLE_LABELS | CURRENCY:
        return True
    if is_year(number) and (found.lastgroup != "trailing" or before in YEAR_LABELS | MONTHS):
        return True
    if found.lastgroup == "leading":
        word = re.match(rf"\d+\w*,?\s+({LEADING_STREET})", found.group(0)).group(1)
        named = bool(re.search(rf"\b{LEADING_STREET}\b\.?\s+(?:{PARTICLE}\s*)*[{CAP}]", found.group(0)))
        if not (word[0].isupper() or named):
            return True
    return False


def withhold_streets(text: str) -> tuple[str, list[tuple[int, int]]]:
    """The text with each numbered street address (a house number with a street word, in the forms of
    ``STREET_FORMS``) replaced by ``STREET_WITHHELD``, each telephone number (after a telephone word, or written as
    one) by ``PHONE_WITHHELD`` and each e-mail address by ``EMAIL_WITHHELD``, and the spans replaced, in the original
    text. Everything else of the text stays."""
    found = [(m.start(), m.end(), STREET_WITHHELD) for m in NUMBERED_STREET.finditer(text) if not street_span_kept(text, m)]
    found += [(m.start(), m.end(), PHONE_WITHHELD) for m in PHONE_NUMBER.finditer(text)]
    found += [(m.start(), m.end(), PHONE_WITHHELD) for m in BARE_PHONE.finditer(text)]
    if "@" in text:
        found += [(m.start(), m.end(), EMAIL_WITHHELD) for m in EMAIL.finditer(text)]
    chosen: list[tuple[int, int, str]] = []
    for start, end, words in sorted(found):
        if chosen and start < chosen[-1][1]:
            continue
        chosen.append((start, end, words))
    out, at = [], 0
    for start, end, words in chosen:
        out += [text[at:start], words]
        at = end
    return "".join(out) + text[at:], [(start, end) for start, end, _ in chosen]


def record_id(raw: str) -> str:
    """One part of a record id, from a document's own identifier: every character outside letters, digits
    and ``:-._`` is percent-encoded, ``/`` and ``~`` included, so a part never holds the joiner ``~``, a comma
    (the compare and route lists split on them), a space, a bracket or ``#``. The encoding is one to one."""
    return quote(raw, safe=":-._").replace("~", "%7E")  # quote never encodes "~"; "%" is already "%25", so this stays one to one


def joined_id(*parts: str) -> str:
    """A record id from several parts, joined by ``~``, which no encoded part holds."""
    return "~".join(record_id(p) for p in parts)


class StreamTally:
    """What the stream wrote and left out, for the meta."""

    def __init__(self) -> None:
        self.written: collections.Counter = collections.Counter()
        self.left: collections.Counter = collections.Counter()  # (doc_kind, reason)
        self.values: collections.Counter = collections.Counter()  # (record kind, column, reason): values left out of a written record
        self.licences: dict[str, set[str]] = collections.defaultdict(set)
        self.modes: dict[str, set[str]] = collections.defaultdict(set)
        self.not_streamed: collections.Counter = collections.Counter()  # snapshot kinds the older kinds read
        self.readers: dict[str, collections.Counter] = {"museums": collections.Counter(), "wikidata": collections.Counter()}
        # Open records whose free text holds address words: shown, never cut, but counted per (kind, source) here and
        # each written as a row of ``ADDRESS_FILE`` (through ``flag_sink``) for a person to read.
        self.flagged: collections.Counter = collections.Counter()
        self.flag_sink: Optional[Any] = None
        # Numbered street addresses replaced inside museum text, per (kind, source).
        self.streets: collections.Counter = collections.Counter()


#: The side file, next to records.sqlite, that lists every address word in an open record's free text, one row per
#: match: id, source, field, matched word, context. A withheld street address reads "[withheld]" there too.
ADDRESS_FILE = "address-words-in-open-text.tsv"
ADDRESS_FILE_HEADER = "record_id\tsource\tfield\tmatched\tcontext\n"
#: Characters shown on each side of the matched word.
CONTEXT_CHARS = 40
MASK = "[withheld]"


def masked(text: str, spans: list[tuple[int, int]], start: int, end: int) -> str:
    """``text[start:end]`` with each withheld span in it shown as ``MASK``."""
    pieces, at = [], start
    for a, b in spans:
        if b <= start or a >= end:
            continue
        if a > at:
            pieces.append(text[at:a])
        pieces.append(MASK)
        at = max(at, b)
    if at < end:
        pieces.append(text[at:end])
    return "".join(pieces)


def flag_rows(rid: str, source: str, label: str, text: str, spans: list[tuple[int, int]] = ()) -> list[str]:
    """One line of ``ADDRESS_FILE`` per address word in an open text, the withheld spans masked."""
    rows = []
    for found in ADDRESS_WORDS.finditer(text):
        inside = any(a <= found.start() < b for a, b in spans)
        around = masked(text, list(spans), max(0, found.start() - CONTEXT_CHARS), found.end() + CONTEXT_CHARS)
        rows.append("\t".join(" ".join(str(x).split()) for x in (rid, source, label, MASK if inside else found.group(0), around)) + "\n")
    return rows


def new_record(rid: str, kind: str, *, title: str, artist: Optional[str], source: dict[str, Any], fields: list[dict[str, Any]],
               numbers: Iterable[dict[str, Any]] = (), compare: Optional[dict[str, Any]] = None, people: Iterable[str] = (), text: str = "",
               unit: Optional[str] = None) -> dict[str, Any]:
    """A record in the shape ``Output.add`` makes, for a streamed kind. It has no image, chain or check."""
    return {"id": rid, "kind": kind, "kind_label": STREAMED_KINDS[kind], "title": title, "artist": artist, "source": source, "fields": fields,
            "numbers": list(numbers), "compare": {k: [x for x in v if x] for k, v in (compare or {}).items() if any(v)}, "images": [], "reading": [], "chain": None,
            "checks": [], "size": [], "image_note": None, "people": sorted({p for p in people if p}), "text": text, "unit": unit}


@dataclasses.dataclass
class Parts:
    """A record before its source's terms are applied. ``ref`` holds only what a reference may show; ``body``
    the rest. ``compare`` keys other than those in ``REFERENCE_COMPARE`` are body."""
    rid: str
    kind: str
    title: str
    source: dict[str, Any]
    ref: list[Optional[dict[str, Any]]]
    body: list[Optional[dict[str, Any]]] = dataclasses.field(default_factory=list)
    artist: Optional[str] = None
    numbers: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    compare: dict[str, Any] = dataclasses.field(default_factory=dict)
    makers: list[str] = dataclasses.field(default_factory=list)
    people: list[str] = dataclasses.field(default_factory=list)
    text: str = ""
    unit: Optional[str] = None
    credit: Optional[str] = None
    #: Free text an open record shows, read for address words only to list the record for a person; never cut.
    watched: Optional[str] = None
    #: The record's kind in words, where the source does not support the kind's own label for this record.
    kind_label: Optional[str] = None


#: What a reference-only row may compare: title, maker, date and numbers.
REFERENCE_COMPARE = ("title", "artist", "date", "munich", "linz", "mnr", "wikidata", "inventory")
#: What a reference-only row's source may say, besides its licence words and the reference note.
REFERENCE_SOURCE = ("name", "ref", "url", "url_label")
#: The field a record gets when its title is made from its identifiers, with the made label kept as its display title.
UNTITLED = "(the source gives no title; this label is made from its identifiers)"
#: Labels under which a source names the person who made the work. A Smithsonian name note under another label is not shown on a reference.
MAKER_LABELS = ("Artist", "Maker", "Painter", "Creator", "Sculptor", "Designer", "Photographer", "Engraver", "Printmaker", "Draftsman", "Illustrator")
#: Smithsonian identifier labels a reference shows.
SMITHSONIAN_ID_LABELS = ("Object number", "Accession Number")
#: Every label a reference-only row of each kind may carry. ``check_record`` refuses any other; the meta lists these.
REFERENCE_LABELS = {
    "ruling": ("Title", "File"), "report": ("Title", "File"),
    "lost_object": ("Title", "Заглавие / Наименование", "Автор", "Датировка", "Инвентарный (учетный) номер", "Контрольный номер", "Card"),
    "museum_open": ("Title", "Accession number", "Artist", "Attribution", "Date", "Wikidata item", "Maker", *MAKER_LABELS, *SMITHSONIAN_ID_LABELS),
    "wikidata_entry": ("Title", "Item", "Label", "Creator", "Creator (identifier only)", "Inception, as Wikidata returns it", "Inventory number",
                       "Lost Art identifier", "Proveana identifier", "MNR", "Jeu de Paume database number", "Type"),
    "wikidata_registry": ("Title", "Item", "Registry", "Registry's Wikidata property (from the fetch's code table)",
                          "Registry, in plain words (named by this export from the registry's Wikidata property)", "Number in the registry"),
    "err_card": ("Title", "Artist", "Inventory No.", "Munich No.", "Linz No.", "Aussee No.", "Card"),
    "err_album": ("Title", "Subtitle", "National Archives identifier"),
}
REFERENCE_DROPPED = "a Smithsonian name or date note not under a maker's label: not shown on a reference"


class Made(str):
    """A display title made from a record's identifiers, because the source gives none."""


def finish(parts: Parts, terms: str, tally: StreamTally) -> dict[str, Any]:
    """The record its source's terms allow."""
    mode, words = TERMS[terms]
    ref = [field("Title", UNTITLED) if isinstance(parts.title, Made) else None, *parts.ref]
    if mode == REFERENCE:
        source = {**{k: parts.source[k] for k in REFERENCE_SOURCE if k in parts.source}, "licence": words, "note": REFERENCE_NOTE}
        fields, compare, people, text = fields_of(*ref), {k: v for k, v in parts.compare.items() if k in REFERENCE_COMPARE}, parts.makers, ""
    else:
        source = {**parts.source, "licence": words, **({"credit": parts.credit} if parts.credit else {})}
        fields, compare, people, text = fields_of(*ref, *parts.body), parts.compare, [*parts.makers, *parts.people], parts.text
        rows = []
        if parts.kind in STREET_KINDS:
            # The museum's own text (its body fields, not its title, maker, date or number) stays, but a numbered
            # street address in it is replaced; every address word in it is listed in the side file.
            kept = []
            for one in fields_of(*parts.body):
                value, spans = withhold_streets(one["value"])
                if holds_phone(one["value"], one["label"]):
                    value, spans = PHONE_VALUE_WITHHELD, [(0, len(one["value"]))]
                rows += flag_rows(parts.rid, source["name"], one["label"], one["value"], spans)
                tally.streets[(parts.kind, source["name"])] += len(spans)
                kept.append({**one, "value": value} if spans else one)
            fields, text = [*fields_of(*ref), *kept], "" if holds_phone(text) else withhold_streets(text)[0]
        elif parts.watched:
            rows = flag_rows(parts.rid, source["name"], "text", parts.watched)
        if rows:
            tally.flagged[(parts.kind, source["name"])] += 1
            if tally.flag_sink is not None:
                tally.flag_sink.writelines(rows)
    tally.written[parts.kind] += 1
    tally.licences[parts.kind].add(words)
    tally.modes[parts.kind].add(mode)
    record = new_record(parts.rid, parts.kind, title=str(parts.title), artist=parts.artist, source=source, fields=fields, numbers=parts.numbers,
                        compare=compare, people=people, text=text, unit=parts.unit)
    if parts.kind_label:
        record["kind_label"] = parts.kind_label
    return record


#: Kinds whose open free text is the museum's own and may hold a historical person's numbered street address.
STREET_KINDS = ("museum_open",)


def check_record(record: dict[str, Any]) -> None:
    """The rules ``check_clean`` holds, on one streamed record, and the reference rule: a reference-only row has no
    text, only its kind's reference labels, no person but its makers, compares only title, maker, date and numbers,
    and its source says nothing but its name, reference, link, licence words and the note."""
    rid = record["id"]
    for key, _value in F.walk(record):
        if key in F.FORBIDDEN_KEYS:
            raise SystemExit(f"refused: the key {key} must not reach the page ({rid})")
    if (fault := F.rights_fault(record)):
        raise SystemExit(f"refused: {fault} on {rid}")
    if record["images"]:
        raise SystemExit(f"refused: a streamed record with an image ({rid})")
    if record["source"].get("note") != REFERENCE_NOTE:
        return
    if record["text"]:
        raise SystemExit(f"refused: text on a reference-only record ({rid})")
    allowed = set(REFERENCE_LABELS.get(record["kind"], ()))
    if (extra := [f["label"] for f in record["fields"] if f["label"] not in allowed]):
        raise SystemExit(f"refused: labels {extra} on a reference-only {record['kind']} record ({rid})")
    if (others := set(record["people"]) - set(record["compare"].get("artist", []))):
        raise SystemExit(f"refused: people other than its makers on a reference-only record ({rid}): {sorted(others)}")
    if (keys := set(record["compare"]) - set(REFERENCE_COMPARE)):
        raise SystemExit(f"refused: compare rows {sorted(keys)} on a reference-only record ({rid})")
    if (keys := set(record["source"]) - {*REFERENCE_SOURCE, "licence", "note"}):
        raise SystemExit(f"refused: source keys {sorted(keys)} on a reference-only record ({rid})")


def words_of(key: str) -> str:
    """A source's column name in plain words: ``sale_date_year`` and ``saleDateYear`` read "Sale date year"."""
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", key).replace("_", " ").split()
    text = " ".join(words).lower()
    return text[:1].upper() + text[1:]


def as_list(value: Any) -> list[Any]:
    """A value that may be a list, JSON text of a list, or one value."""
    if value in (None, ""):
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value[:1] == "[":
        try:
            found = json.loads(value)
        except ValueError:
            return [value]
        return found if isinstance(found, list) else [value]
    return [value]


def joined(value: Any) -> Optional[str]:
    """A list as one line, its items in the source's order; a single value as it is."""
    items = [str(v) for v in as_list(value) if v not in (None, "")]
    return "; ".join(items) or None


def block_text(doc: dict[str, Any]) -> str:
    """A held document's text as written, its pages in order, without the title block."""
    return "\n\n".join(b["text"] for b in doc.get("blocks") or [] if b.get("kind") != "title" and b.get("text"))


def numbers_of(*pairs: tuple[str, Any]) -> list[dict[str, Any]]:
    """Stated numbers, each once, for the kinds of number the site already names."""
    out, seen = [], set()
    for kind, value in pairs:
        for one in as_list(value):
            text = F.clean(one)
            if text and (kind, norm(kind, text)) not in seen:
                seen.add((kind, norm(kind, text)))
                out.append(number(kind, text, "stated"))
    return out


def untitled(what: str, ident: Any) -> Made:
    """The display title of a record whose source gives none, made from its identifiers. ``finish`` then gives the
    record the field Title = ``UNTITLED``, so the made label is never taken for a title the source states."""
    return Made(f"{what} {ident}")


def held_document_parts(doc: dict[str, Any], tally: StreamTally) -> Parts:
    """A ruling or report. Its text is body, so a reference shows only the issuer, file and link."""
    p = values_of(doc, "source_document")[0]
    name = p["source"]
    rid = record_id(doc["entity"]) if doc["family"] in ("report", "de") else joined_id(doc["entity"], doc["family"])
    stem = p["file"].rsplit("/", 1)[-1].removesuffix(".txt")
    text = block_text(doc)
    # No document states a title: the reader made one from the file name and the first line of the text. An open
    # record keeps that as its display label; a reference uses the issuer and file name. Either is marked as made.
    title = Made(doc["title"]) if TERMS[name][0] == OPEN else Made(f"{HELD_ISSUERS[name]}, file {stem}")
    return Parts(rid, "ruling" if name in ("uk_sap", "at_beirat") else "report", title,
                 {"name": HELD_ISSUERS[name], "ref": stem, "url": p.get("url")},
                 ref=[field("File", stem)], body=[field("Language", p.get("language")), field("Pages", p.get("pages")), field("Text as held", text),
                                                  field("Attribution", UK_ATTRIBUTION if name == "uk_sap" else None)],
                 text=text, unit=stem, credit=UK_ATTRIBUTION if name == "uk_sap" else None, watched=text)


#: The Russian catalogue's labels that identify an object: its title, maker, date and numbers.
RU_REFERENCE = ("Заглавие / Наименование", "Автор", "Датировка", "Инвентарный (учетный) номер", "Контрольный номер")


def lost_object_parts(doc: dict[str, Any], tally: StreamTally) -> Parts:
    p = values_of(doc, "lost_object_entry")[0]
    labelled = json.loads(p.get("fields_verbatim") or "{}")
    card = p["card_id"]
    return Parts(joined_id(doc["entity"]), "lost_object", labelled.get("Заглавие / Наименование") or untitled("Catalogue card", card),
                 {"name": RU_SOURCE, "ref": f"Card {card}", "url": p.get("page_url"), "url_label": "The catalogue page that lists it"},
                 ref=[*(field(label, labelled.get(label), lang="ru") for label in RU_REFERENCE), field("Card", card)],
                 body=[*(field(label, value, lang="ru") for label, value in labelled.items() if label not in RU_REFERENCE), field("Position on the page", p.get("position_on_page"))],
                 artist=F.clean(labelled.get("Автор")), numbers=numbers_of(("inventory", p.get("inventory_number"))),
                 compare={"title": [labelled.get("Заглавие / Наименование")], "artist": [labelled.get("Автор")], "inventory": [p.get("inventory_number")]},
                 makers=[labelled.get("Автор") or ""], text=block_text(doc), unit=f"Card {card}")


def archive_unit_parts(doc: dict[str, Any], tally: StreamTally) -> Parts:
    """One description unit of the inventory, or the inventory's own description, under its entity."""
    p = (values_of(doc, "archive_unit") or values_of(doc, "source_document"))[0]
    ref = p.get("path") or doc["entity"]
    # The inventory's title is its own unittitle; a unit's is its title as written (the reader's version title adds the unit number).
    title = doc["title"] if doc["doc_kind"] == "na_snk_inventory" else F.clean(p.get("title_verbatim")) or untitled("Archive unit", ref)
    return Parts(record_id(doc["entity"]), "archive_unit", title, {"name": SNK_SOURCE, "ref": ref, "url": p.get("url")},
                 ref=[field("Unit number", p.get("unit_number")), field("Title as written", p.get("title_verbatim")), field("Date as written", p.get("date_verbatim")),
                      field("Handle", p.get("handle"))],
                 body=[field("Level", p.get("level")), field("Part of", p.get("parent"))],
                 compare={"title": [p.get("title_verbatim")], "date": [p.get("date_verbatim")]}, text=block_text(doc), unit=ref)


#: Getty's sale description columns that are shown, under their own names. The seller columns (title_pg_sell_*,
#: auc_copy_seller_*, other_seller_*, sell_auth_*) and the notes stay out, as a sale's do (d1417); so do the
#: authority forms (*_auth_*, *_ulan_*). Dates are the columns as Getty writes them, not rebuilt.
DESCRIPTION_REF = ("catalog_number", "sale_code", "lugt_number_1", "lugt_number_2", "lugt_number_3", "sale_begin_year", "sale_begin_month", "sale_begin_day",
                   "sale_end_year", "sale_end_month", "sale_end_day", "sale_end_mod")
DESCRIPTION_BODY = ("auc_house_name_1", "auc_house_name_2", "auc_house_name_3", "auc_house_name_4", "city_of_sale", "country_auth", "no_of_ptgs_lots",
                    "page", "photocopies", "heidelberg_link", "art_sales_cats_online", "art_world_in_britain", "hoet_link", "cat_input_status")
#: Columns that hold contact or address details: left out whole and counted.
DESCRIPTION_CONTACT = ("sale_location", "specific_loc", *(f"expert_{i}" for i in (1, 2, 3, 4)), *(f"comm_pr_{i}" for i in (1, 2, 3, 4)))
#: Columns whose value may hold an address: a value that looks like one is left out whole and counted.
DESCRIPTION_CHECKED = ("auc_house_name_1", "auc_house_name_2", "auc_house_name_3", "auc_house_name_4")


#: What a field shows in place of a value withheld for address risk, so the record never reads as if the source were silent.
WITHHELD_VALUE = "(withheld: this value may hold a street address or telephone number)"


#: How each kind of column is guarded: a place column for any digit or street word, a name column by ``name_address``,
#: a note column by ``note_address``.
GUARDS = {"place": address_like, "name": name_address, "note": note_address, "maker": maker_address}


def kept_value(tally: StreamTally, kind: str, column: str, value: Any, *, guard: str = "place") -> Any:
    """The value, or ``WITHHELD_VALUE`` and a count when its column's guard says it may hold an address."""
    if value in (None, ""):
        return value
    if GUARDS[guard](value):
        tally.values[(kind, column, ADDRESS_REASON)] += 1
        return WITHHELD_VALUE
    return value


def sale_catalogue_parts(doc: dict[str, Any], tally: StreamTally, existing: Iterable[str]) -> Parts:
    p = values_of(doc, "sale_description")[0]
    catalog = p["catalog_number"]
    for column in DESCRIPTION_CONTACT:
        if p.get(column):
            tally.values[("sale_catalogue", column, CONTACT_REASON)] += 1
    shown = {k: kept_value(tally, "sale_catalogue", k, p.get(k)) if k in DESCRIPTION_CHECKED else p.get(k) for k in DESCRIPTION_BODY}
    links = [p[k] for k in sorted((k for k in p if k.startswith("portal_url_")), key=lambda k: int(k.rsplit("_", 1)[1]))]
    houses = [shown[f"auc_house_name_{i}"] for i in (1, 2, 3, 4) if shown.get(f"auc_house_name_{i}") not in (None, WITHHELD_VALUE)]
    return Parts(record_id(doc["entity"]), "sale_catalogue", untitled("Getty sale catalogue", catalog),
                 {"name": SALE_SOURCE, "ref": catalog, "url": p.get("url")},
                 ref=[*(field(words_of(k), p.get(k)) for k in DESCRIPTION_REF), *(field("Link", url) for url in links)],
                 body=[*(field(words_of(k), shown[k]) for k in DESCRIPTION_BODY),
                       field("Auction sale record", f"sale:{catalog}" if f"sale:{catalog}" in existing else None), field("Source", DESCRIPTION_CREDIT)],
                 compare={"date": [p.get("sale_begin_year")], "location": [p.get("city_of_sale")]}, people=houses,
                 text=" ".join(filter(None, (*houses, p.get("city_of_sale"), p.get("country_auth"), catalog, p.get("sale_code")))), unit=catalog,
                 credit=DESCRIPTION_CREDIT)


#: Each museum's name, the columns its title, maker, date, accession number, ownership history and address come
#: from, and the columns shown, with their words. Other columns stay in the graph. The column names are those of
#: the real files (Mia's JSON, MoMA's Artworks.csv, NGA's objects.csv, Tate's artwork_data.csv).
MUSEUM_COLUMNS = {
    "mia_object": ("Minneapolis Institute of Art", dict(title="title", artist="artist", date="dated", accession="accession_number", history="provenance", url="id"), (
        ("life_date", "Artist's life dates (life_date)"), ("nationality", "Nationality"), ("role", "Role"), ("medium", "Medium"), ("dimension", "Dimension"),
        ("inscription", "Inscription"), ("signed", "Signed"), ("markings", "Markings"), ("creditline", "Credit line"), ("department", "Department"),
        ("classification", "Classification"), ("object_name", "Object name"), ("culture", "Culture"), ("country", "Country"), ("continent", "Continent"),
        ("style", "Style"), ("portfolio", "Portfolio"), ("room", "Room"), ("description", "Description"), ("text", "Text"), ("provenance", "Provenance"),
        ("image_copyright", "Image copyright"), ("rights_type", "Rights type"))),
    "moma_artwork": ("Museum of Modern Art", dict(title="Title", artist="Artist", date="Date", accession="AccessionNumber", history=None, url="URL"), (
        ("ArtistBio", "About the artist"), ("BeginDate", "BeginDate (artist life dates, as MoMA gives them)"), ("EndDate", "EndDate (artist life dates, as MoMA gives them)"),
        ("Nationality", "Nationality"), ("Medium", "Medium"), ("Dimensions", "Size as stated"),
        *((c, c) for c in ("Circumference (cm)", "Depth (cm)", "Diameter (cm)", "Height (cm)", "Length (cm)", "Width (cm)", "Seat Height (cm)", "Weight (kg)")),
        ("CreditLine", "Credit line"), ("Classification", "Classification"), ("Department", "Department"), ("DateAcquired", "Date acquired"))),
    "nga_object": ("National Gallery of Art", dict(title="title", artist="attribution", date="displaydate", accession="accessionnum", history="provenancetext", url=None), (
        ("medium", "Medium"), ("dimensions", "Size as stated"), ("inscription", "Inscription"), ("markings", "Markings"), ("creditline", "Credit line"),
        ("classification", "Classification"), ("subclassification", "Subclassification"), ("departmentabbr", "Department"), ("series", "Series"),
        ("portfolio", "Portfolio"), ("provenancetext", "Ownership history"))),
    "tate_artwork": ("Tate", dict(title="title", artist="artist", date="dateText", accession="accession_number", history=None, url="url"), (
        ("artistRole", "Artist's role"), ("medium", "Medium"), ("dimensions", "Size as stated"), ("width", "Width"), ("height", "Height"), ("depth", "Depth"),
        ("units", "Units"), ("creditLine", "Credit line"), ("acquisitionYear", "Year acquired"), ("inscription", "Inscription"), ("thumbnailCopyright", "Image rights"))),
}
#: The words each museum gives its title, maker, date and accession columns.
MUSEUM_REF_WORDS = {"title": "Title", "artist": "Artist", "date": "Date", "accession": "Accession number"}
NGA_REF_WORDS = {"artist": "Attribution"}
SMITHSONIAN_UNITS = {"fsg": "National Museum of Asian Art (Smithsonian)", "hmsg": "Hirshhorn Museum and Sculpture Garden (Smithsonian)",
                     "nmafa": "National Museum of African Art (Smithsonian)", "npg": "National Portrait Gallery (Smithsonian)",
                     "saam": "Smithsonian American Art Museum"}
YALE_SOURCE = "Yale University (LUX)"
#: NGA's columns of a person's link to an object, shown after the person under their own names.
NGA_LINK_COLUMNS = ("displaydate", "beginyear", "endyear")
#: Role words in Mia's ``artist`` column that name the person who made the work. A part with another role word
#: (Printer, Publisher, ...) stays in the column as shown but is not the record's maker.
MIA_MAKER_ROLES = {"artist", "maker", "painter", "photographer", "sculptor", "designer", "draftsman", "draughtsman", "engraver", "printmaker",
                   "illustrator", "creator", "author", "attributed to", "etcher", "lithographer", "potter", "weaver", "carver"}


def mia_makers(text: Optional[str]) -> list[str]:
    """The parts of Mia's ``artist`` column that name a maker, with their role words as written: a part with no role
    ("Bruce Nauman") or a maker's role ("Photographer: Robert Gene Wilcox"). "Printer: ..." and "Publisher: ..." are not."""
    out = []
    for part in (s.strip() for s in str(text or "").split(";")):
        role, sep, _name = part.partition(":")
        if part and (not sep or role.strip().lower() in MIA_MAKER_ROLES):
            out.append(part)
    return out


def museum_parts(doc: dict[str, Any], tally: StreamTally) -> Parts:
    kind = doc["doc_kind"]
    p = values_of(doc, kind)[0]
    museum, keys, columns = MUSEUM_COLUMNS[kind]
    words = {**MUSEUM_REF_WORDS, **(NGA_REF_WORDS if kind == "nga_object" else {})}
    constituents, names = [], []
    for step in as_list(p.get("constituents")):  # NGA's people, in the file's order, each under the role NGA gives
        role = F.clean(step.get("role"))
        label = f"Constituent ({role})" if role else "Constituent"
        name = (step.get("constituent") or {}).get("preferreddisplayname")
        names.append(name or "")
        constituents += [field(label, name), *(field(f"{label}, {column}", step.get(column)) for column in NGA_LINK_COLUMNS)]
    accession, url = p.get(keys["accession"]), (p.get(keys["url"]) if keys["url"] else None)
    title, written = F.clean(p.get(keys["title"])), F.clean(p.get(keys["artist"]))
    makers = mia_makers(written) if kind == "mia_object" else [written] if written else []
    others = [part.strip() for part in str(written or "").split(";") if part.strip() and part.strip() not in makers] if kind == "mia_object" else []
    history = p.get(keys["history"]) if keys["history"] else None
    return Parts(record_id(doc["entity"]), "museum_open", title or untitled(f"{museum} record", p["record_id"]),
                 {"name": museum, "ref": accession or p["record_id"], "url": url if str(url or "").startswith("http") else None},
                 ref=[*(field(words[k], p.get(keys[k])) for k in ("accession", "title", "artist", "date")), field("Wikidata item", p.get("wikidataid"))],
                 body=[*(field(label, p.get(key)) for key, label in columns), *constituents],
                 artist="; ".join(makers) or None, numbers=numbers_of(("inventory", accession), ("wikidata", p.get("wikidataid"))),
                 compare={"title": [title], "artist": makers, "date": [p.get(keys["date"])], "inventory": [accession]},
                 makers=makers, people=[*others, *names],
                 text=" ".join(filter(None, (history, p.get("creditline") or p.get("CreditLine") or p.get("creditLine")))),
                 unit=" ".join(filter(None, (museum, accession))), watched=history)


def smithsonian_terms(doc: dict[str, Any]) -> str:
    """Open when the record's own usage field says CC0; withheld when it says anything else, which is a stated
    condition, not silence; reference only when the record has no usage field."""
    usage = values_of(doc, "smithsonian_record")[0].get("metadata_usage")
    if usage in (None, "", "{}", "null"):
        return "smithsonian"
    try:
        access = (json.loads(usage) or {}).get("access") if str(usage).startswith("{") else usage
    except ValueError:
        access = usage
    if access in (None, ""):
        return "smithsonian"
    return "smithsonian_cc0" if access == "CC0" else "smithsonian_restricted"


def smithsonian_parts(doc: dict[str, Any], tally: StreamTally) -> Parts:
    """A Smithsonian record: each labelled note of its free text under the museum's own label. A reference shows its
    object number and the name notes under a maker's label (``MAKER_LABELS``); its other name notes and its date
    notes are left off a reference and counted by label. The record's artist is the name notes the museum labels with
    a maker's label (Artist, Maker, ...), as written; no date note is made its date."""
    p = values_of(doc, "smithsonian_record")[0]
    content = json.loads(p.get("content") or "{}")
    notes = [(key, n) for key, found in (content.get("freetext") or {}).items() for n in found or [] if isinstance(n, dict)]
    museum = SMITHSONIAN_UNITS[p["unit"]]

    def is_ref(key: str, n: dict[str, Any]) -> bool:
        return (key == "identifier" and n.get("label") in SMITHSONIAN_ID_LABELS) or (key == "name" and n.get("label") in MAKER_LABELS)

    if TERMS[smithsonian_terms(doc)][0] == REFERENCE:
        for key, n in notes:
            if key in ("name", "date") and not is_ref(key, n):
                tally.values[("museum_open", f"smithsonian {key}: {n.get('label')}", REFERENCE_DROPPED)] += 1
    accession = next((str(n["content"]) for key, n in notes if key == "identifier" and n.get("label") in SMITHSONIAN_ID_LABELS and n.get("content")), None)
    makers = [str(n["content"]) for key, n in notes if key == "name" and n.get("label") in MAKER_LABELS and n.get("content")]
    title = F.clean(p.get("title"))
    history = p.get("provenance_verbatim")
    return Parts(record_id(doc["entity"]), "museum_open", title or untitled("Smithsonian record", p["record_id"]),
                 {"name": museum, "ref": accession or p["record_id"], "url": p.get("record_link")},
                 ref=[field(n.get("label"), n.get("content")) for key, n in notes if is_ref(key, n)],
                 body=[field(n.get("label") or words_of(key), n.get("content")) for key, n in notes if not is_ref(key, n)],
                 artist="; ".join(makers) or None,
                 numbers=numbers_of(("inventory", accession)), compare={"title": [title], "artist": makers, "inventory": [accession]}, makers=makers,
                 text=" ".join(filter(None, (history, " ".join(json.loads(p.get("previous_owners_verbatim") or "[]"))))),
                 unit=" ".join(filter(None, (museum, accession))), watched=history)


def yale_parts(doc: dict[str, Any], tally: StreamTally) -> Parts:
    """A Yale object: its accession number and the people of its production are its reference; its other names,
    the roles in its production, its statements, classes and holder are body."""
    p = values_of(doc, "yale_object")[0]
    names, statements, makers = as_list(p.get("names")), as_list(p.get("statements")), as_list(p.get("makers"))
    accession = next((n.get("content") for n in names if any("Accession" in c for c in n.get("classified_as") or [])), None)
    people = [who for m in makers for who in m.get("carried_out_by") or []]
    pages = as_list(p.get("pages"))
    title = F.clean(p.get("label"))
    return Parts(record_id(doc["entity"]), "museum_open", title or untitled("Yale record", p["record_id"]),
                 {"name": YALE_SOURCE, "ref": accession or p["record_id"], "url": pages[0] if pages else p.get("object_url")},
                 ref=[field("Accession number", accession), *(field("Maker", who) for who in people)],
                 body=[*(field(", ".join(n.get("classified_as") or []) or n.get("type") or "Name", n.get("content")) for n in names if n.get("content") != accession),
                       *(field("Role in the making", ", ".join(m["role"])) for m in makers if m.get("role")),
                       *(field(", ".join(s.get("classified_as") or []) or "Statement", s.get("content")) for s in statements),
                       field("Classified as", joined(p.get("classified_as"))), field("Made of", joined(p.get("made_of"))),
                       field("Member of", joined(p.get("member_of"))), field("Current owner (as Yale states)", joined(p.get("current_owner")))],
                 artist="; ".join(people) or None, numbers=numbers_of(("inventory", accession)),
                 compare={"title": [title], "artist": people, "inventory": [accession]}, makers=people,
                 text=p.get("provenance_verbatim") or "", unit=" ".join(filter(None, ("Yale", accession))))


#: wikidata_rows fields, by their name there, and their words. ``jdp`` is the Jeu de Paume database's number (see
#: ``wikidata_records``). ``creator`` and ``inception`` are read apart (``creator_fields``, ``inception_fields``).
ITEM_REF = (("label", "Label"), ("inventory", "Inventory number"), ("lostart", "Lost Art identifier"), ("proveana", "Proveana identifier"),
            ("mnr", "MNR"), ("jdp", "Jeu de Paume database number"))
ITEM_BODY = (("type", "Kind of object"), ("collection", "Collection"), ("height", "Height"), ("width", "Width"), ("image", "Image"))
WD_ENTITY = "http://www.wikidata.org/entity/"
#: Wikidata's "unknown value": a blank node, not a person.
WD_UNKNOWN = "/.well-known/genid/"
PAINTING, HUMAN = WD_ENTITY + "Q3305213", WD_ENTITY + "Q5"
UNKNOWN_CREATOR = "Wikidata's unknown-value placeholder: no creator is shown"
#: The registries of wd_restricted_ids.jsonl.gz, by the code the fetch gave each. The fetch (lane m1,
#: host/wd_ids.py) queried these Wikidata properties, and its docstring names them "Lost Art, Proveana, ERR and
#: Munich database IDs"; this repository names P10760 the stated Munich number (packs/wartime_provenance.yaml).
#: The fetch's code table names no registry for P10039 (code "mnr"), so that code gets its property and no name.
REGISTRY_PROPERTIES = {"lostart": "P1428", "proveana": "P9434", "err": "P10750", "mccp": "P10760", "mnr": "P10039"}
REGISTRY_NAMES = {"lostart": "Lost Art database identifier", "proveana": "Proveana identifier", "err": "ERR database identifier",
                  "mccp": "Munich Central Collecting Point number"}
#: Labels that say these values are this export's, not the row's.
REGISTRY_PROPERTY_LABEL = "Registry's Wikidata property (from the fetch's code table)"
REGISTRY_NAME_LABEL = "Registry, in plain words (named by this export from the registry's Wikidata property)"


def item_not_a_painting(doc: dict[str, Any]) -> Optional[str]:
    """An item that the row's own type field says is a person, or is not a painting, is not a painting record."""
    types = [str(t) for t in values_of(doc, "wd_item_fields")[0].get("type_values") or []]
    if HUMAN in types:
        return "the row's type is a person (Q5), not a painting"
    if types and PAINTING not in types:
        return "the row's type is not painting (Q3305213)"
    return None


def creator_fields(values: Iterable[Any], tally: StreamTally) -> tuple[list[Optional[dict[str, Any]]], list[str]]:
    """(fields, makers) of the creator values: a label is shown as the creator; an item address only as its
    identifier, and never as a maker; Wikidata's unknown value not at all, and counted."""
    fields, makers = [], []
    for value in (str(v) for v in values):
        if WD_UNKNOWN in value:
            tally.values[("wikidata_entry", "creator", UNKNOWN_CREATOR)] += 1
        elif value.startswith(WD_ENTITY):
            fields.append(field("Creator (identifier only)", f"Wikidata item {value[len(WD_ENTITY):]}"))
        elif value.startswith("http") or re.fullmatch(r"Q\d+", value):
            fields.append(field("Creator (identifier only)", value))
        else:
            fields.append(field("Creator", value))
            makers.append(value)
    return fields, makers


UNKNOWN_VALUE = "Wikidata's unknown-value placeholder: not shown"
NO_TYPE = "(the source row gives no type)"
UNTYPED_LABEL = "Wikidata item (the source row gives no type)"


def known_values(p: dict[str, Any], key: str, tally: StreamTally) -> list[str]:
    """A field's values, without Wikidata's unknown-value placeholder, which is counted wherever it appears."""
    out = []
    for value in (str(v) for v in p.get(f"{key}_values") or []):
        if WD_UNKNOWN in value:
            tally.values[("wikidata_entry", key, UNKNOWN_VALUE)] += 1
        else:
            out.append(value)
    return out


def wikidata_entry_parts(doc: dict[str, Any], tally: StreamTally) -> Parts:
    """An item of wikidata_rows. The query returns an inception as a timestamp, and nothing in the reader says at what
    precision, so it is shown as returned, under a label that says so, and is no date to compare. Wikidata's
    unknown-value placeholder is shown nowhere. An item whose row states no type is not called a painting."""
    p = values_of(doc, "wd_item_fields")[0]
    qid = p["qid"]
    values = {key: known_values(p, key, tally) for key, _ in (*ITEM_REF, *ITEM_BODY, ("inception", ""))}
    titles = values["label"]
    creators, makers = creator_fields(p.get("creator_values") or [], tally)
    typed = bool(values["type"])
    return Parts(record_id(doc["entity"]), "wikidata_entry", titles[0] if titles else untitled("Wikidata item", qid),
                 {"name": "Wikidata", "ref": qid, "url": p.get("url")},
                 ref=[field("Item", qid), *(field(label, v) for key, label in ITEM_REF[:1] for v in values[key]), *creators,
                      *(field("Inception, as Wikidata returns it", v) for v in values["inception"]),
                      *(field(label, v) for key, label in ITEM_REF[1:] for v in values[key]),
                      None if typed else field("Type", NO_TYPE)],
                 body=[field(label, v) for key, label in ITEM_BODY for v in values[key]],
                 artist="; ".join(makers) or None,
                 numbers=numbers_of(("wikidata", qid), ("inventory", values["inventory"]), ("mnr", values["mnr"]), ("jdp_database", values["jdp"])),
                 compare={"title": titles, "artist": makers, "inventory": values["inventory"], "mnr": values["mnr"], "wikidata": [qid]},
                 makers=makers, unit=qid, kind_label=None if typed else UNTYPED_LABEL)


def wikidata_registry_parts(doc: dict[str, Any], tally: StreamTally) -> Parts:
    """One number of a restricted registry that Wikidata states for an item, with the registry's code, the Wikidata
    property the fetch read it from, and, where that property is named in the repository, its name in plain words."""
    p = values_of(doc, "wd_registry_id")[0]
    qid, registry, ident = p["qid"], p["registry"], p["registry_id"]
    prop = REGISTRY_PROPERTIES.get(registry)
    return Parts(joined_id(doc["entity"], doc["family"]), "wikidata_registry", Made(f"Wikidata item {qid}, {registry} number {ident}"),
                 {"name": "Wikidata", "ref": f"{qid}, {registry} {ident}", "url": p.get("url")},
                 ref=[field("Item", qid), field("Registry", registry), field(REGISTRY_PROPERTY_LABEL, f"Wikidata property {prop}" if prop else None),
                      field(REGISTRY_NAME_LABEL, REGISTRY_NAMES.get(registry)), field("Number in the registry", ident)],
                 body=[field("Image", i) for i in p.get("images") or []],
                 numbers=numbers_of(("wikidata", qid), *((("mnr", ident),) if registry == "mnr" else ())), compare={"wikidata": [qid]}, unit=qid)


#: Goupil columns shown, in this order: (the parser's attribute, the label, the address guard). Each label is Getty's
#: own column (goupil.csv, with goupil.README.md's data dictionary where the name alone would mislead). The guard:
#: ``GUARDS``: "name" withholds a value with a street or telephone word or a house number beside a place; "note" the
#: same, but the house-number rule only beside a person's title; "place" any digit or street word. Parser-made attributes (identity keys, earliest and latest dates, normalisation notes, "_clean" copies,
#: parsed amounts, date qualifiers, the title and dimensions "editorial" flags, the repeat and uncertainty flags,
#: the composed display title) are not shown. The dealer is the source (``GOUPIL_SOURCE``), not a column.
GOUPIL_COLUMNS = (
    ("pi_record_no", "PI Record No.", None), ("stock_book_no", "Stock book number (stock_book_no_1)", None),
    ("stock_number", "Goupil's stock number (stock_book_gno_1)", None), ("page_number", "Stock book page (stock_book_pg_1)", None),
    ("row_number", "Stock book row (stock_book_row_1)", None),
    ("stock_references", "Stock book entry (book : stock number : page : row, joined by this export)", None),
    ("goupil_object_id", "goupil_object_ID (groups the entries of one work)", None), ("goupil_event_order", "goupil_event_ord", None),
    ("title", "Title", None), ("artist_names", "Artist Name", "maker"), ("artist_authority_names", "Art. Authority", "maker"),
    ("artist_nationalities", "Nationality", None), ("attribution_qualifiers", "Attrib Mod", None), ("attribution_qualifiers_authority", "Attrib Mod Auth", None),
    ("artist_star_record_numbers", "STAR Rec No", None), ("artist_ulan_ids", "Artist ULAN ID", None),
    ("description", "Description", "note"), ("subject", "Subject", None), ("genre", "Genre", None), ("object_type", "Object Type", None),
    ("materials", "Materials", None), ("dimensions", "Dimensions", None),
    ("entry_date_year", "Entry Date-Year", None), ("entry_date_month", "Entry Date-Month", None), ("entry_date_day", "Entry Date-Day", None),
    ("purchase_amount_verbatim", "Purch. Amount", None), ("purchase_code", "Purch. Code", None), ("purchase_currency", "Purch. Currency", None),
    ("purchase_frame", "Purch. Frame", None), ("purchase_note", "Purch. Note", "note"), ("purchase_location", "Purch. Location", "place"),
    ("purchase_location_note", "Purch. Loc. Note", "note"),
    ("seller_names", "Seller Name", "name"), ("seller_locations", "Seller Loc", "place"), ("seller_authority_names", "Sell Auth Name", "name"),
    ("seller_authority_locations", "Sell Auth Loc", "place"), ("seller_modifiers", "Sell Auth Mod", "note"),
    ("joint_owner_names", "Joint Own", "name"), ("joint_owner_modifiers", "Joint Own Sh (share owned)", None),
    ("cost_code", "Cost Code", None), ("cost_amount_verbatim", "Cost, as Getty decodes the price code (Cost Translation)", None),
    ("cost_currency", "Cost Currency", None), ("cost_frame", "Cost Frame", None), ("cost_note", "Cost Description", "note"), ("cost_number", "Cost Number", None),
    ("transaction", "Transaction", None), ("sale_date_year", "Sale Date-Year", None), ("sale_date_month", "Sale Date-Month", None),
    ("sale_date_day", "Sale Date-Day", None), ("sale_location", "Sale Location", "place"),
    ("buyer_names", "Buyer Name", "name"), ("buyer_locations", "Buyer Loc", "place"), ("buyer_authority_names", "Buy Auth Name", "name"),
    ("buyer_authority_locations", "Buy Auth Addr", "place"), ("buyer_modifiers", "Buyer Mod", "note"),
    ("price_1_code", "Price Code 1", None), ("price_1_amount_verbatim", "Price Amount 1", None), ("price_1_currency", "Price Currency 1", None),
    ("price_1_note", "Price Note 1", "note"), ("price_2_code", "Price Code 2", None), ("price_2_amount_verbatim", "Price Amount 2", None),
    ("price_2_currency", "Price Currency 2", None),
    ("previous_owner_text", "Previous Owner", "note"), ("previous_sales_text", "Previous Sales", "note"), ("post_sales_text", "Post Sales", "note"),
    ("post_owner_text", "Post Owner", "note"), ("verbatim_notes", "Verbatim Notes", "note"), ("editor_notes", "Editor's Notes", "note"),
    ("no_name_notes", "No Name Notes", "note"))
GOUPIL_PEOPLE = ("seller_names", "seller_authority_names", "buyer_names", "buyer_authority_names", "joint_owner_names")


def goupil_parts(doc: dict[str, Any], tally: StreamTally) -> Parts:
    """A Goupil stock book entry, each shown column under Getty's own name. A value that may hold an address keeps
    its field, with ``WITHHELD_VALUE`` in place of the value, and is counted: a researcher never reads "no buyer"
    where the stock book names one. A name stays when only its location column holds the address."""
    p = values_of(doc, "goupil_stock_entry")[0]
    values: dict[str, list[Any]] = {}
    for key, _label, guard in GOUPIL_COLUMNS:
        raw = p.get(key) if isinstance(p.get(key), list) else [p.get(key)]
        found = [json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v for v in raw]
        values[key] = [kept_value(tally, "goupil", key, v, guard=guard) if guard else v for v in found]
    artists = [str(a) for a in values["artist_names"] if a not in (None, "", WITHHELD_VALUE)]
    people = [str(v) for k in GOUPIL_PEOPLE for v in values[k] if v and v != WITHHELD_VALUE]
    record_no = p.get("pi_record_no")
    ref_keys = {"pi_record_no", "stock_book_no", "stock_number", "page_number", "row_number", "title", "artist_names",
                "entry_date_year", "entry_date_month", "entry_date_day"}
    return Parts(record_id(doc["entity"]), "goupil", F.clean(p.get("title")) or untitled("Goupil record", record_no or p["key"]),
                 {"name": GOUPIL_SOURCE, "ref": record_no or p["key"], "url": F.clean(p.get("page_image_url")), "url_label": "The stock book page"},
                 ref=[field(label, v) for key, label, _ in GOUPIL_COLUMNS if key in ref_keys for v in values[key]],
                 body=[*(field(label, v) for key, label, _ in GOUPIL_COLUMNS if key not in ref_keys for v in values[key]), field("Source", GOUPIL_CREDIT)],
                 # Its own number kind: Knoedler's ledger entries share Getty's record numbers, so "ledger" would join them.
                 artist="; ".join(artists) or None, numbers=numbers_of(("goupil", record_no)), compare={"title": [p.get("title")], "artist": artists},
                 makers=artists, people=people, text=" ".join(people), unit=record_no or p["key"], credit=GOUPIL_CREDIT)


#: The ERR card fields that identify a work: its title, maker and numbers. The rest (owners, collections,
#: transfers, repatriations, descriptions, comments) is body, and the reader's pairing of a transfer place with
#: the next transfer date by row order is not shown at all.
ERR_REFERENCE = ("title", "artist", "inventory_number", "munich_no", "linz_no", "aussee_no")
ERR_BODY = ("medium", "measurements", "description", "literature", "provenance_comments", "archival_sources", "framed", "signed", "slated_for_destruction",
            "intake_place", "intake_date", "restituted", "restitution_date")


def err_card_parts(doc: dict[str, Any], tally: StreamTally) -> Parts:
    from provenance_sources import err_records as E
    p = values_of(doc, "err_card")[0]
    labels = {name: label for label, name in E.SIMPLE.items()}
    card = p["card_id"]
    return Parts(record_id(doc["entity"]), "err_card", F.clean(p.get("title")) or untitled("ERR card", card),
                 {"name": "ERR Jeu de Paume database", "ref": f"Card {card}", "url": p.get("url"), "disclaimer": p.get("disclaimer")},  # a reference keeps no disclaimer
                 ref=[*(field(labels[k], p.get(k)) for k in ERR_REFERENCE), field("Card", card)],
                 body=[*(field(labels[k], p.get(k)) for k in ERR_BODY), *(field("Owner", o) for o in p.get("owners") or []),
                       *(field("Collection", c) for c in p.get("collections") or []), *(field(label, words) for label, words in p.get("other_fields") or []),
                       *(field("Image credit", c) for c in p.get("image_credits") or [])],
                 artist=F.clean(p.get("artist")), numbers=numbers_of(("munich", p.get("munich_no")), ("linz", p.get("linz_no")), ("inventory", p.get("inventory_number"))),
                 compare={"title": [p.get("title")], "artist": [p.get("artist")], "munich": [p.get("munich_no")], "linz": [p.get("linz_no")],
                          "inventory": [p.get("inventory_number")], "material": [p.get("medium")], "size": [p.get("measurements")]},
                 makers=[p.get("artist") or ""], people=list(p.get("owners") or []),
                 text=" ".join(filter(None, (*(p.get("owners") or []), *(p.get("collections") or []), p.get("description"), p.get("provenance_comments")))),
                 unit=f"ERR card {card}")


def album_terms(doc: dict[str, Any]) -> str:
    """Open when the use restriction reads Unrestricted (an inference from that catalogue field, not a stated
    licence); withheld when it reads Restricted (Fully or Partly); reference only otherwise."""
    restriction = str(values_of(doc, "nara_err_album")[0].get("use_restriction") or "")
    if restriction == "Unrestricted":
        return "nara_albums"
    return "nara_albums_restricted" if restriction.startswith("Restricted") else "nara_albums_unstated"


#: Words by which the National Archives' own description names the ERR (a title or a creator of an ancestor).
ERR_WORDS = ("Einsatzstab Reichsleiter Rosenberg", "(ERR)")
NOT_AN_ALBUM = "not an ERR or Hitler album: "


def album_record(doc: dict[str, Any]) -> dict[str, Any]:
    """The catalogue record as the National Archives serves it (the reader keeps it whole)."""
    return json.loads(values_of(doc, "nara_err_album")[0].get("record_verbatim") or "{}")


def album_parent(record: dict[str, Any]) -> Optional[str]:
    """The title of the description the record sits in (its nearest ancestor), as the catalogue gives it."""
    ancestors = sorted((a for a in record.get("ancestors") or [] if isinstance(a, dict)), key=lambda a: a.get("distance", 99))
    return ancestors[0].get("title") if ancestors else None


def is_album(record: dict[str, Any]) -> bool:
    """Whether the catalogue itself places the record in an ERR album or a Hitler album: an ancestor (or the record)
    titled as an album, with the ERR named in a title or creator of the record or its ancestors; or the catalogue's
    own search identifier "Hitler Albums". Everything else in the album files (such as the Stroop Report
    photographs of USA Exhibit 275) is not an album record."""
    ancestors = [a for a in record.get("ancestors") or [] if isinstance(a, dict)]
    titles = [str(t) for t in (record.get("title"), *(a.get("title") for a in ancestors)) if t]
    creators = [str(c.get("heading")) for a in ancestors for c in a.get("creators") or [] if isinstance(c, dict) and c.get("heading")]
    variants = [str(v.get("number")) for v in record.get("variantControlNumbers") or [] if isinstance(v, dict) and v.get("number")]
    named_err = any(word in text for text in (*titles, *creators) for word in ERR_WORDS)
    album = any("album" in t.lower() for t in titles)
    return (album and named_err) or any(v.startswith("Hitler Albums") for v in variants)


def err_album_parts(doc: dict[str, Any], tally: StreamTally) -> Parts:
    """A National Archives catalogue record within an ERR or Hitler album, one record per National Archives identifier,
    with the album it sits in and the Archives' own scope and general notes as the catalogue gives them. The number of
    digital objects is a count of the objects the record lists (its ``digitalObjects``), not a stated value."""
    p = values_of(doc, "nara_err_album")[0]
    record = album_record(doc)
    notes = [str(n) for n in record.get("generalNotes") or [] if n]
    scope = F.clean(record.get("scopeAndContentNote"))
    listed = len(record.get("digitalObjects") or [])
    return Parts(record_id(doc["entity"]), "err_album", F.clean(p.get("title")) or untitled("National Archives record", p["na_id"]),
                 {"name": "National Archives", "ref": f"NAID {p['na_id']}", "url": p.get("url")},
                 ref=[field("Title", p.get("title")), field("Subtitle", record.get("subtitle")), field("National Archives identifier", p.get("na_id"))],
                 body=[field("Part of", album_parent(record)), field("Level of description", p.get("level")), field("Scope and content note", scope),
                       *(field("General note", n) for n in notes), field("Use restriction", p.get("use_restriction")),
                       field("Access restriction", p.get("access_restriction")), field("Number of digital objects listed (counted by this export)", listed or None)],
                 numbers=[number("naid", p["na_id"], "stated")], compare={"title": [p.get("title")]},
                 text=" ".join(filter(None, (p.get("title"), album_parent(record), scope, *notes))), unit=f"NAID {p['na_id']}")


#: doc_kind -> how its record is made. ``getty_sale_description`` is also given the ids already written.
STREAMED = {"uk_panel_report": held_document_parts, "at_board_decision": held_document_parts, "buehrle_report": held_document_parts,
            "ru_lostart_object": lost_object_parts, "na_snk_inventory": archive_unit_parts, "na_snk_unit": archive_unit_parts,
            "getty_sale_description": sale_catalogue_parts,
            "mia_object": museum_parts, "moma_artwork": museum_parts, "nga_object": museum_parts, "tate_artwork": museum_parts,
            "smithsonian_record": smithsonian_parts, "yale_object": yale_parts,
            "wd_item_fields": wikidata_entry_parts, "wd_registry_id": wikidata_registry_parts, "goupil_stock_entry": goupil_parts,
            "err_card": err_card_parts, "nara_err_album": err_album_parts}


def album_not_this_kind(doc: dict[str, Any]) -> Optional[str]:
    record = album_record(doc)
    return None if is_album(record) else NOT_AN_ALBUM + (album_parent(record) or "the record names no parent")


#: doc_kind -> the reason a document is not a record of its kind, by the source's own words, or None.
NOT_THIS_KIND = {"nara_err_album": album_not_this_kind, "wd_item_fields": item_not_a_painting}


def source_file(doc: dict[str, Any]) -> str:
    """The file a document was read from, as its values name it."""
    for value in doc.get("values") or []:
        for key in ("file", "source_file", "list_file"):
            if (value.get("payload") or {}).get(key):
                return str(value["payload"][key])
    return "an unnamed file"


def terms_of(doc: dict[str, Any]) -> Optional[str]:
    kind = doc["doc_kind"]
    if kind == "smithsonian_record":
        return smithsonian_terms(doc)
    if kind == "nara_err_album":
        return album_terms(doc)
    return DOC_SOURCE[kind]


def stream_records(docs: Iterable[dict[str, Any]], existing: Iterable[str], tally: StreamTally, *, every: bool) -> Iterator[dict[str, Any]]:
    """The record of each document its source's terms allow. Nothing is dropped without a count: a document
    withheld by its terms, left out for a named reason, or of a source with no terms is counted by kind and
    reason. With ``every``, a kind of document this export does not know stops the export, naming it; the
    records snapshot also holds the kinds the older functions read, so it is read without ``every`` and those
    are counted as ``not_streamed``. Mia's copies of one object give one record: the copy in the folder Mia's
    readme names, or else the first copy read. An album read twice gives one record, the first."""
    mia_own: set[str] = set()
    mia_other: dict[str, dict[str, Any]] = {}
    albums: set[str] = set()
    for doc in docs:
        kind = doc["doc_kind"]
        if kind not in DOC_SOURCE:
            if every:
                raise SystemExit(f"a kind of document the export has no rule for: {kind}, {doc['entity']} from {source_file(doc)}")
            tally.not_streamed[kind] += 1
            continue
        terms = terms_of(doc)
        mode, words = TERMS.get(terms, (None, None))
        if mode == WITHHELD:
            tally.left[(kind, words)] += 1
            continue
        if kind in LEFT_OUT:
            tally.left[(kind, LEFT_OUT[kind])] += 1
            continue
        if mode is None:
            tally.left[(kind, f"{NO_TERMS}: {terms}")] += 1
            continue
        try:
            if kind in NOT_THIS_KIND and (reason := NOT_THIS_KIND[kind](doc)):
                tally.left[(kind, reason)] += 1
                continue
            parts = sale_catalogue_parts(doc, tally, existing) if kind == "getty_sale_description" else STREAMED[kind](doc, tally)
        except Exception as error:
            raise SystemExit(f"could not make a record of {doc['entity']} ({kind}) from {source_file(doc)}: {error!r}") from error
        if kind == "nara_err_album":
            if parts.rid in albums:
                tally.left[(kind, ALBUM_AGAIN)] += 1
                continue
            albums.add(parts.rid)
        if kind == "mia_object":
            if values_of(doc, kind)[0].get("copy_place") != "own_folder":
                if parts.rid not in mia_own and parts.rid not in mia_other:
                    mia_other[parts.rid] = parts
                tally.left[(kind, MIA_SECOND_COPY)] += 1
                continue
            mia_own.add(parts.rid)
            mia_other.pop(parts.rid, None)
        yield finish(parts, terms, tally)
    for parts in mia_other.values():
        tally.left[("mia_object", MIA_SECOND_COPY)] -= 1
        yield finish(parts, "museums_github_mia", tally)


def held_documents(versions: list[dict[str, Any]], existing: Iterable[str], tally: StreamTally) -> Iterator[dict[str, Any]]:
    """The held text sources' records, from the records snapshot."""
    yield from stream_records(versions, existing, tally, every=False)


def museum_documents(root: Path, counts: collections.Counter) -> Iterator[dict[str, Any]]:
    """The museums source's documents, read by its own reader, one at a time; its skip counts go into ``counts``."""
    from provenance_sources import museum_source
    files = museum_source.MuseumFiles(root)
    files.seal()
    for version in museum_source.museum_versions(files, counts):
        yield dataclasses.asdict(version)


def wikidata_documents(root: Path, counts: collections.Counter) -> Iterator[dict[str, Any]]:
    """The wikidata source's documents, read by its own reader, one at a time, its read summary last; its skip counts go into ``counts``."""
    from provenance_sources import wikidata_source
    hashes = {key: wikidata_source.file_hash(path) for key, path in wikidata_source.files(root)}
    for version in wikidata_source.versions(root, hashes, counts):
        yield dataclasses.asdict(version)


def streamed(versions: list[dict[str, Any]], root: Path, existing: Iterable[str], tally: StreamTally) -> Iterator[dict[str, Any]]:
    yield from held_documents(versions, existing, tally)
    yield from stream_records(museum_documents(root, tally.readers["museums"]), existing, tally, every=True)
    yield from stream_records(wikidata_documents(root, tally.readers["wikidata"]), existing, tally, every=True)


def attach_checks(out: Output, rows: list[tuple[str, Any, dict[str, Any]]], versions: list[dict[str, Any]], findings: dict[str, Any]) -> dict[str, int]:
    """Every outcome on the records it touched. A row names its subject; the cards a finding rests on are touched too."""
    docs = {(d["entity"], d["version"]): d for d in versions}
    names = {**{key: spec["name"] for key, spec in F.CHECKS.items()}, **F.RECORD_ONLY}
    artifact_of = {F.artifact_id_museum(rid): rid for rid in out.records if rid.startswith("museum:")}
    by_key = {(f["check"], record_of_artifact(f["artifact"], artifact_of)): f["id"] for f in findings.get("findings", [])}
    tally: collections.Counter = collections.Counter()
    for view, _subject, row in rows:
        check = view.split(":")[-1]
        if check not in names:
            raise SystemExit(f"a check with no plain words: {check}")
        outcome, words = F.outcome_words(row)
        tally[outcome] += 1
        entity, version = row["s_entity"], row.get("s_version") or ""
        if entity.startswith("munich:") and version.startswith("wikidata:"):
            subject = "wikidata:" + version.split(":")[1]
        elif entity.startswith("ownership:"):
            subject = record_of_ownership(entity)
        else:
            subject = entity
        if check == DEALER_CHECK and outcome == "finding":
            attach_names(out, subject, row, docs, names[check], words, tally)
            continue
        touched = [subject]
        for found_entity, found_version, _pos, kind in (row.get("plug", {}).get("rests_at") or {}).values():
            doc = docs.get((found_entity, found_version))
            if doc is not None and doc["doc_kind"] == "property_card":
                touched.append("card:" + str(values_of(doc, "property_card")[0]["naid"]))
        entry = {"check": check, "name": names[check], "outcome": outcome, "reason": words, "finding": by_key.get((check, subject)) if outcome == "finding" else None}
        for rid in dict.fromkeys(touched):
            record = out.records.get(rid)
            if record is None:
                tally["not_on_a_record"] += 1
            else:
                record["checks"].append({**entry, "on": None if rid == subject else subject})
    for record in out.records.values():
        sort_checks(record["checks"])
    return dict(tally)


def sort_checks(checks: list[dict[str, Any]]) -> None:
    """Checks in the order of the check list; entries of one check in the order of their own words,
    so the same inputs give the same body whatever order the rows arrived in."""
    order = {key: i for i, key in enumerate((*F.CHECKS, *F.RECORD_ONLY))}
    checks.sort(key=lambda c: (order[c["check"]], json.dumps(c, sort_keys=True, ensure_ascii=False, default=str)))


def record_of_ownership(entity: str) -> str:
    _, kind, ref = entity.split(":", 2)
    if kind not in OWNERSHIP_KINDS:
        raise SystemExit(f"an ownership record of an unknown kind: {entity}")
    return f"{kind}:{ref}"


@functools.lru_cache(maxsize=1)
def persecuted_marks() -> dict[str, str]:
    """Each persecuted entry's mark, by its id on the list. The list decides, not the run, so a corrected
    entry takes effect at the next export. An entry that speaks of wartime dealing has its own note."""
    listed = yaml.safe_load(LIST_PATH.read_text(encoding="utf-8"))
    source = listed["source"].replace(INDEX_TITLE, "")
    marks = {}
    for entry in listed["entries"]:
        if entry.get("persecuted"):
            note = entry.get("persecuted_note")
            marks[entry["id"]] = f"The 1945-46 report {note} {NOTE_TAIL} Source: {source}, {entry['section']}, pp. {entry['pages']}." if note else PERSECUTED_MARK
    return marks


@functools.lru_cache(maxsize=1)
def listed_ids() -> frozenset[str]:
    return frozenset(entry["id"] for entry in yaml.safe_load(LIST_PATH.read_text(encoding="utf-8"))["entries"])


def mention_view(payload: dict[str, Any]) -> dict[str, Any]:
    """One name as the record gives it. The sentence is the record's own; the rest is the list's.
    A name the list does not hold stops the export, since nothing could say whether it needs a mark."""
    if str(payload.get("name_id")) not in listed_ids():
        raise SystemExit(f"a name that is not on the list: {payload.get('name_id')}")
    mark = persecuted_marks().get(str(payload.get("name_id")))
    return {"name": payload["listed_name"], "as_written": payload.get("matched_text"), "role": payload.get("role"), "sentence": payload.get("sentence_verbatim"),
            "found_in": payload.get("found_in"), "period": payload.get("period"), "citation": str(payload.get("citation") or "").replace(INDEX_TITLE, ""),
            "uncertain_entry": bool(payload.get("uncertain_entry")), "persecuted": mark is not None, **({"mark": mark} if mark else {})}


def attach_names(out: Output, rid: str, row: dict[str, Any], docs: dict[tuple[str, str], dict[str, Any]], name: str, words: str, tally: collections.Counter) -> None:
    """A record that names someone: each name with its sentence, the persecuted first. A name the
    record cannot carry stops the export, because a lost mark cannot be seen to be lost."""
    record = out.records.get(rid)
    if record is None:
        raise SystemExit(f"a record that names someone is not in this file: {rid}")
    mentions = []
    for entity, version, position, _kind in (row.get("plug", {}).get("rests_at") or {}).values():
        doc = docs.get((entity, version))
        payload = next((v["payload"] for v in doc["values"] if v["key"] == position), None) if doc else None
        if payload is None:
            raise SystemExit(f"a name this run did not read: {entity} {position}")
        mentions.append(mention_view(payload))
    if not mentions:
        raise SystemExit(f"a record said to name someone, with no name: {rid}")
    mentions.sort(key=lambda m: (not m["persecuted"], m["name"]))
    tally["records_naming_someone"] += 1
    tally["names_marked_persecuted"] += sum(m["persecuted"] for m in mentions)
    tally["records_with_a_persecuted_mark"] += 1 if mentions[0]["persecuted"] else 0
    # Search shows the name as indexed, away from the record and its mark, so a marked name sends the reader there.
    record["people"] = sorted({*record["people"], *(f"{m['name']} (see the mark on this record)" if m["persecuted"] else m["name"] for m in mentions)})
    record["checks"].append({"check": DEALER_CHECK, "name": name, "outcome": "finding", "reason": words, "finding": None, "on": None, "mentions": mentions})


def record_of_artifact(artifact: str, museums: dict[str, str]) -> str:
    if artifact in museums:
        return museums[artifact]
    return f"wikidata:{artifact}" if re.fullmatch(r"Q\d+", artifact) else f"notice:{artifact}"


def finding_records(out: Output, findings: dict[str, Any]) -> list[tuple[str, str, int]]:
    """The records a finding's sides stand on, in the order the finding shows them."""
    museums = {F.artifact_id_museum(rid): rid for rid in out.records if rid.startswith("museum:")}
    rows: list[tuple[str, str, int]] = []
    for finding in findings.get("findings", []):
        wanted = [record_of_artifact(finding["artifact"], museums)]
        for side in finding.get("sides", []):
            if side.get("label") == "Wikidata" and side.get("ref"):
                wanted.append(f"wikidata:{side['ref']}")
            wanted += [f"card:{c['naid']}" for c in side.get("cards", [])]
            wanted += [f"wikidata:{o['ref']}" for o in side.get("others", [])]
            if side.get("label") == "Dealer ledger":
                wanted += [rid for rid in out.records.get(wanted[0], {}).get("ledger", [])]
        for i, rid in enumerate(r for r in dict.fromkeys(wanted) if r in out.records):
            rows.append((finding["id"], rid, i))
    return rows


def check_clean(out: Output) -> None:
    """Refuse a file that breaks the rules at the top of this module."""
    for record in out.records.values():
        for key, value in F.walk(record):
            if key in F.FORBIDDEN_KEYS:
                raise SystemExit(f"refused: the key {key} must not reach the page ({record['id']})")
        if (fault := F.rights_fault(record)):
            raise SystemExit(f"refused: {fault} on {record['id']}")
        for check in record["checks"]:
            if check["check"] != DEALER_CHECK or check["outcome"] != "finding":
                continue
            if "not evidence of wrongdoing or looting" not in check["reason"]:
                raise SystemExit(f"refused: a name without the words that it is a lead, on {record['id']}")
            for mention in check["mentions"]:
                if mention["persecuted"] and mention.get("mark") not in persecuted_marks().values():
                    raise SystemExit(f"refused: a persecuted name without its mark, on {record['id']}")
                if CLEARS.search(str(mention.get("mark") or "")):
                    raise SystemExit(f"refused: a mark that clears someone, on {record['id']}")
                # A note repeats the report's own words, under its source, so it is not read here.
                if CHARGE.search(" ".join(str(mention.get(k) or "") for k in ("name", "role", "citation", "period", "found_in"))):
                    raise SystemExit(f"refused: words of accusation beside a name, on {record['id']}")
        for image in record["images"]:
            if "url" in image and not image["url"].startswith(NARA_IMAGE_HOST):
                raise SystemExit(f"refused: an image from elsewhere on {record['id']}")
            if "url" not in image and "file" not in image:
                raise SystemExit(f"refused: an image with nothing to show on {record['id']}")
    for rid, _other, kind, label in out.confirmed:
        if kind == "photo" and label != F.PHOTO_LINK_LABEL:
            raise SystemExit(f"refused: a link without its label on {rid}")


def insert_record(db: sqlite3.Connection, record: dict[str, Any]) -> None:
    text, people = record.pop("text"), record.pop("people")
    numbers = record["numbers"]
    # A list row has no room for a credit, so an image that needs one is not its thumbnail.
    first = next((image for image in record["images"] if "credit" not in image), None)
    thumb = json.dumps(first, ensure_ascii=False) if first else None
    db.execute("insert into records values(?,?,?,?,?,?,?)", (record["id"], record["kind"], record["title"], record["artist"], json.dumps(record["source"], ensure_ascii=False),
                                                             thumb, json.dumps(record, ensure_ascii=False, separators=(",", ":"))))
    db.executemany("insert into numbers values(?,?,?,?,?,?)", [(n["kind"], n["norm"], n["verbatim"], n["how"], record["id"], n.get("sentence")) for n in numbers])
    db.execute("insert into search values(?,?,?,?,?)", (record["id"], record["title"], " ".join(people), " ".join(n["verbatim"] for n in numbers), text))


def add_streamed_counts(counts: dict[str, Any], tally: StreamTally) -> None:
    """The streamed kinds after the others in ``kinds``; and under ``streamed``, per kind, the records written,
    how they were shown, their distinct licence words and any values left out, then every document left out by
    kind and reason, the readers' own counts, and the snapshot's kinds that the older kinds read."""
    counts["kinds"] = [*counts.get("kinds", []), *({"kind": k, "label": STREAMED_KINDS[k], "count": tally.written[k]} for k in STREAMED_KINDS)]
    counts["streamed"] = {
        "kinds": [{"kind": k, "label": STREAMED_KINDS[k], "written": tally.written[k], "shown_as": sorted(tally.modes[k]), "licences": sorted(tally.licences[k]),
                   "values_left_out": [{"column": c, "reason": r, "count": n} for (kind, c, r), n in sorted(tally.values.items()) if kind == k]}
                  for k in STREAMED_KINDS],
        "left_out": [{"doc_kind": d, "reason": r, "count": n} for (d, r), n in sorted(tally.left.items()) if n],
        "readers": {name: dict(sorted(c.items())) for name, c in tally.readers.items()},
        "snapshot_kinds_not_streamed": dict(sorted(tally.not_streamed.items())),
        "reference_labels": {k: list(v) for k, v in REFERENCE_LABELS.items()},
        "reference_compare": list(REFERENCE_COMPARE),
        # Counts only; every record is a row of ADDRESS_FILE beside this file.
        "address_words_in_open_text": {"file": ADDRESS_FILE, "records": [{"kind": k, "source": s, "count": n} for (k, s), n in sorted(tally.flagged.items())]},
        "street_addresses_withheld_in_text": [{"kind": k, "source": s, "count": n} for (k, s), n in sorted(tally.streets.items()) if n],
    }


def not_streamed_table(tally: StreamTally) -> str:
    """The snapshot's document kinds the stream did not read, with their counts, for the end of a run."""
    lines = ["Snapshot document kinds not streamed (the older kinds read these; any other kind is new and unread):"]
    lines += [f"  {kind}\t{n}" for kind, n in sorted(tally.not_streamed.items())] or ["  none"]
    return "\n".join(lines)


def write(out: Output, path: Path, *, generation: str, code: Optional[str], counts: dict[str, Any], finding_rows: list[tuple[str, str, int]],
          streamed_records: Optional[Iterable[dict[str, Any]]] = None, tally: Optional[StreamTally] = None, side_path: Optional[Path] = None) -> None:
    """Write the records. ``streamed_records`` are checked and written one at a time after the others, and
    ``counts`` (in the file and in the caller's dict) then gains their kinds from ``tally``. With ``side_path``,
    every open record whose free text holds address words is a row of that file (``ADDRESS_FILE``)."""
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    db.executescript("""
        pragma journal_mode=off; pragma synchronous=off;
        create table meta(key text primary key, value text not null);
        create table records(id text primary key, kind text not null, title text not null, artist text, source text not null, thumb text, body text not null);
        create table numbers(kind text not null, norm text not null, verbatim text not null, how text not null, record_id text not null, sentence text);
        create index numbers_norm on numbers(norm, kind);
        create index numbers_record on numbers(record_id);
        create table confirmed(a text not null, b text not null, kind text not null, label text not null);
        create index confirmed_a on confirmed(a);
        create index confirmed_b on confirmed(b);
        create table finding_records(finding text not null, record_id text not null, position integer not null);
        create index finding_records_f on finding_records(finding);
        create index finding_records_r on finding_records(record_id);
        create virtual table search using fts5(record_id unindexed, title, people, numbers, text, tokenize="unicode61 remove_diacritics 2");
    """)
    for key, value in (("schema", SCHEMA), ("generation", generation), ("code", code or ""), ("exported_at", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
                       ("counts", json.dumps(counts, ensure_ascii=False)), ("photo_link_label", F.PHOTO_LINK_LABEL), ("lead", F.LEAD), ("machine_reading", F.MACHINE_READING), ("sale_note", SALE_NOTE)):
        db.execute("insert into meta values(?,?)", (key, str(value)))
    for record in out.records.values():
        insert_record(db, record)
    if streamed_records is not None:
        tally = tally if tally is not None else StreamTally()
        sink = side_path.open("w", encoding="utf-8") if side_path is not None else None
        if sink is not None:
            sink.write(ADDRESS_FILE_HEADER)
        tally.flag_sink = sink
        try:
            for record in streamed_records:
                check_record(record)
                try:
                    insert_record(db, record)
                except sqlite3.IntegrityError as error:
                    raise SystemExit(f"two records share the id {record['id']}") from error
        except BaseException:
            db.close()
            raise
        finally:
            tally.flag_sink = None
            if sink is not None:
                sink.close()
        add_streamed_counts(counts, tally)
        db.execute("update meta set value=? where key='counts'", (json.dumps(counts, ensure_ascii=False),))
    db.executemany("insert into confirmed values(?,?,?,?)", out.confirmed)
    db.executemany("insert into finding_records values(?,?,?)", finding_rows)
    db.commit()
    db.execute("insert into search(search) values('optimize')")
    db.commit()
    db.close()


def write_or_remove(out: Output, part: Path, **kwargs: Any) -> None:
    """``write``; a run that fails removes its part files, so none is left to be taken for a result."""
    try:
        write(out, part, **kwargs)
    except BaseException:
        part.unlink(missing_ok=True)
        if kwargs.get("side_path") is not None:
            kwargs["side_path"].unlink(missing_ok=True)
        raise


def build(rows: list[tuple[str, Any, dict[str, Any]]], versions: list[dict[str, Any]], cards: Iterable[dict[str, Any]], pages: dict[str, dict[str, list[str]]], images: F.Images,
          findings: dict[str, Any], ledger: Optional[dict[str, dict[str, Any]]] = None) -> tuple[Output, dict[str, Any], list[tuple[str, str, int]]]:
    out = Output()
    counts: collections.Counter = collections.Counter()
    for row in cards:
        counts["cards_kept" if add_card(out, row) else "photographs_kept" if add_photo_card(out, row, images) else "cards_left_out"] += 1
    wikidata_records(out, versions, images)
    ledgers = ledger_records(out, versions)
    museum_records(out, versions, images, ledgers)
    notice_records(out, versions, pages)
    photo_records(out, versions, images)
    auction_records(out, versions)
    named_ledger_records(out, rows, ledger or {})
    tally = attach_checks(out, rows, versions, findings)
    finding_rows = finding_records(out, findings)
    check_clean(out)
    kinds = collections.Counter(r["kind"] for r in out.records.values())
    summary = {"kinds": [{"kind": k, "label": KINDS[k], "count": kinds[k]} for k in KINDS], "checks": tally, "cards": dict(counts),
               "images_left_out": dict(images.left_out), "notices_without_a_saved_page": sum(1 for r in out.records.values() if r["kind"] == "notice" and r["id"].removeprefix("notice:") not in pages)}
    return out, summary, finding_rows


def read_cards(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as lines:
        for line in lines:
            yield json.loads(line)


def read_pages(root: Path) -> dict[str, dict[str, list[str]]]:
    """All labelled fields of each real saved notice page."""
    from provenance_sources import pop_notices
    pages: dict[str, dict[str, list[str]]] = {}
    counts: collections.Counter = collections.Counter()
    for key, name in MNR_NOTICE_FILES:
        for row in pop_notices.read_lines((root / key).read_bytes(), counts, name):
            page = str(row.get("html") or "")
            if pop_notices.is_real(page):
                pages.setdefault(str(row["ref"]), pop_notices.read_notice(str(row["ref"]), page)["fields"])
    return pages


def read_ledger(root: Path) -> dict[str, dict[str, Any]]:
    """Each Knoedler stock book entry by its reference, the one the ownership records use."""
    from provenance_sources import ledger
    with (root / ledger.KNOEDLER).open(encoding="utf-8") as lines:
        rows = (json.loads(line) for line in lines)
        return {ledger.ledger_ref(row): row["attrs"] for row in rows if row.get("subtype") == "stock_book_entry"}


def read_rows(dsn: str, store: str) -> list[tuple[str, Any, dict[str, Any]]]:
    import psycopg
    wanted = "jsonb_build_object('outcome',finding->'outcome','reason',finding->'reason','s_entity',finding->'s_entity','s_version',finding->'s_version','plug',jsonb_build_object('rests_at',finding->'plug'->'rests_at'))"
    with psycopg.connect(dsn, autocommit=True) as connection:
        connection.execute("set default_transaction_read_only=on")
        rows = connection.execute(f"select view_id, subject, {wanted} from okg.concord_findings where store_id=%s", (store,)).fetchall()
    if not rows:
        raise SystemExit(f"no findings in store {store}")
    return rows


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--folder", required=True, type=Path, help="The findings folder: holds findings.json; gets records.sqlite and images.")
    parser.add_argument("--cards", required=True, type=Path, help="The card list the run read.")
    parser.add_argument("--store", default=F.STORE)
    parser.add_argument("--code", help="The deployment commit that ran the checks; recorded in the file.")
    args = parser.parse_args(argv)
    findings = json.loads((args.folder / "findings.json").read_text(encoding="utf-8"))
    root = Path(os.environ["PROVENANCE_DATA_ROOT"])
    snapshot = json.loads(gzip.decompress(Path(os.environ["PROVENANCE_SNAPSHOT"]).read_bytes()))
    rows = read_rows(os.environ["OKG_DSN"], args.store)
    images = F.Images(root, args.folder)
    out, summary, finding_rows = build(rows, snapshot["versions"], read_cards(args.cards), read_pages(root), images, findings, read_ledger(root))
    part = args.folder / "records.sqlite.part"
    tally = StreamTally()
    existing = set(out.records)
    side = args.folder / (ADDRESS_FILE + ".part")
    write_or_remove(out, part, generation=findings["generation"], code=args.code or findings.get("code"), counts=summary, finding_rows=finding_rows,
                    streamed_records=streamed(snapshot["versions"], root, existing, tally), tally=tally, side_path=side)
    os.replace(side, args.folder / ADDRESS_FILE)
    os.replace(part, args.folder / "records.sqlite")
    print(json.dumps({**summary, "bytes": (args.folder / "records.sqlite").stat().st_size}, indent=1, ensure_ascii=False))
    print(not_streamed_table(tally))
    return 0


if __name__ == "__main__":
    sys.exit(main())
