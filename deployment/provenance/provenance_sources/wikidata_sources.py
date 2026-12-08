"""Read the held Wikidata painting lists, the Commons licence files and Goupil's stock books. No
database and no network.

Each record is one document version under an entity of its own source, with value names no check,
the owner index, the ownership records, loss matching or the pack reads:

* ``wikidata-item:<Q>`` holds, for one item, its row in the 399,366-item painting list
  (``wd_painting_list_entry``, with the fields of ``wd_meta``), its row in the filtered image list
  (``wd_filter_image``, with its Commons licence and artist credit), each restricted-registry id
  Wikidata states for it (``wd_registry_id``) and, for an item of ``wikidata_rows`` that states no
  Munich number, every field those rows hold (``wd_item_fields``). The rows that state a Munich
  number stay with ``records.munich_versions``: they are counted here as read there.
* ``commons-file:<file name>`` holds each row of the two Commons licence files
  (``commons_file_licence``), one version per file row.
* ``goupil:<key>`` holds one stock-book entry (``goupil_stock_entry``). It is not an ownership
  record: no ownership code reads it.

Values are stored as the source writes them. Lists stay lists. Every input row is counted as used
or left out by a named reason, and each source's rows add up to its ``*_rows_read`` count.
"""
from __future__ import annotations

import collections
import html
import json
import os
import re
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Mapping, Optional

#: The files read, by the key their hash goes under.
WD_FILTER = "wikidata/wikidata_filter.jsonl"  # outside manifests/, which the records source reads whole
WD_FILTER_LICENCES = "records/wd_filter_licences.jsonl"
WD_META = "records/wd_meta.jsonl.gz"
WD_LIST = ("records/wd_paintings_p18.jsonl.gz", "records/wd_paintings_p18_retry.jsonl.gz")
WD_RESTRICTED = "records/wd_restricted_ids.jsonl.gz"
COMMONS_FILES = (("records/commons_licences.jsonl", "commons-licences"),
                 ("records/commons_linz_licences.jsonl", "commons-linz-licences"))
GOUPIL = "laptop/sources-mosaic/out/records/goupil.jsonl"
FILES = (WD_FILTER, WD_FILTER_LICENCES, WD_META, *WD_LIST, WD_RESTRICTED, *(k for k, _ in COMMONS_FILES))

#: When the files were saved.
WD_ISSUED = "2026-11-06T00:00:00Z"
COMMONS_ISSUED = "2026-11-05T00:00:00Z"
GOUPIL_ISSUED = "2026-10-14T00:00:00Z"

#: No NOTE.md or licence file is held beside the Wikidata files, so no terms are stated here.
WD_TERMS = "Wikidata query results saved by lane tools; no NOTE.md or terms file is held beside them (terms unchecked)"
COMMONS_TERMS = "Each file's licence is the Commons extmetadata field stored with it; Commons terms not read here (unchecked)"
GOUPIL_TERMS = ("Getty Provenance Index, Goupil stock books; laptop/sources-mosaic/raw/goupil.LICENSE held beside it "
                "is the CC0 1.0 Universal legal code")

#: Wikidata's fields in wd_meta, by their short name there.
META_FIELDS = ("inception", "coll_country", "creator_death", "creator_country")
#: Columns of a Goupil entry that are made by the parser, not written in the stock book.
GOUPIL_DERIVED = {"normalised_by"}

Lines = Callable[[str], Iterable[Mapping[str, Any]]]
Out = tuple[str, str, str, str, str, dict[str, Any]]  # entity, family, issued, title, kind, payload


class WikidataSourcesError(ValueError):
    """A file that cannot be read as this module expects."""


def item_url(qid: str) -> str:
    return f"https://www.wikidata.org/wiki/{qid}"


def plain(text: Optional[str]) -> Optional[str]:
    """The words of an HTML field, tags removed and entities decoded, for search only; the HTML is kept beside it."""
    if not text:
        return None
    out = " ".join(html.unescape(re.sub(r"(?s)<[^>]+>", " ", text)).split())
    return out or None


def _qid(uri: Any) -> Optional[str]:
    return str(uri).rsplit("/", 1)[-1] if uri else None


def wikidata_meta(rows: Iterable[Mapping[str, Any]], counts: collections.Counter) -> dict[str, dict[str, list[str]]]:
    """Item -> field -> its values, in file order. A field this module does not know stops the read."""
    out: dict[str, dict[str, list[str]]] = collections.defaultdict(dict)
    for row in rows:
        counts["wd_meta_rows_read"] += 1
        field = str(row["f"])
        if field not in META_FIELDS:
            raise WikidataSourcesError(f"a wd_meta field this reader does not know: {field!r}")
        out[str(row["q"])].setdefault(field, []).append(str(row["v"]))
    return out


def painting_list(lists: Iterable[tuple[str, Iterable[Mapping[str, Any]]]], meta: dict[str, dict[str, list[str]]],
                  counts: collections.Counter) -> Iterator[Out]:
    """One version per item of the painting list, with its wd_meta fields. The retry file holds the
    parts the first fetch failed, so an item in both would be an error and stops the read."""
    seen: set[str] = set()
    for key, rows in lists:
        for row in rows:
            counts["wd_list_rows_read"] += 1
            qid = str(row["q"])
            if qid in seen:
                raise WikidataSourcesError(f"an item listed twice in the painting list: {qid}")
            seen.add(qid)
            fields = meta.pop(qid, {})
            counts["wd_meta_rows_used"] += sum(len(v) for v in fields.values())
            counts["wd_painting_list_entry"] += 1
            counts["wd_painting_list_entry_with_meta"] += 1 if fields else 0
            yield (f"wikidata-item:{qid}", "wd-painting-list", WD_ISSUED, qid, "wd_painting_list_entry", {
                "qid": qid, "url": item_url(qid), "image": row.get("image"), "list_file": key,
                **{f: fields[f] for f in META_FIELDS if f in fields}, "terms": WD_TERMS})
    counts["wd_meta_rows_left_out_item_not_in_list"] += sum(len(v) for f in meta.values() for v in f.values())
    counts["wd_meta_items_not_in_list"] += len(meta)


def filter_images(manifest: Iterable[Mapping[str, Any]], licences: Iterable[Mapping[str, Any]], images: Path,
                  counts: collections.Counter) -> Iterator[Out]:
    """One version per item of the filtered image list, joined to its licence row by file name. An
    item whose licence row is missing is still kept and counted; a licence row with no item is left out."""
    by_file: dict[str, Mapping[str, Any]] = {}
    for row in manifest:
        counts["wd_filter_rows_read"] += 1
        if str(row["file"]) in by_file:
            raise WikidataSourcesError(f"a file listed twice in the filter: {row['file']}")
        by_file[str(row["file"])] = row
    for lic in licences:
        counts["wd_filter_licence_rows_read"] += 1
        row = by_file.pop(str(lic["file"]), None)
        if row is None:
            counts["wd_filter_licence_rows_left_out_no_item"] += 1
            continue
        counts["wd_filter_licence_rows_used"] += 1
        yield _filter_version(row, lic, images, counts)
    for row in by_file.values():
        counts["wd_filter_items_without_licence_row"] += 1
        yield _filter_version(row, None, images, counts)


def _filter_version(row: Mapping[str, Any], lic: Optional[Mapping[str, Any]], images: Path,
                    counts: collections.Counter) -> Out:
    qid = str(row["id"]).removeprefix("wikidata:")
    held = os.path.exists(images / str(row["out"]))
    counts["wd_filter_image"] += 1
    counts["wd_filter_image_on_disk"] += 1 if held else 0
    licence = dict((lic or {}).get("licence") or {})
    counts["wd_filter_image_with_artist_credit"] += 1 if licence.get("Artist") else 0
    return (f"wikidata-item:{qid}", "wd-filter-image", WD_ISSUED, str(row["file"]), "wd_filter_image", {
        "qid": qid, "url": item_url(qid), "file": str(row["file"]), "image_url": row.get("url"),
        "image_path": str(row["out"]) if held else None, "image_on_disk": held, "max_px": row.get("max_px"),
        "width": lic.get("w") if lic else None, "height": lic.get("h") if lic else None,
        "licence_short_name": licence.get("LicenseShortName"), "licence_url": licence.get("LicenseUrl"),
        "copyrighted": licence.get("Copyrighted"), "artist_html": licence.get("Artist"),
        "artist_words": plain(licence.get("Artist")), "credit_html": licence.get("Credit"),
        "terms": COMMONS_TERMS})


def registry_ids(rows: Iterable[Mapping[str, Any]], counts: collections.Counter) -> Iterator[Out]:
    """One version per (registry, item, id). Wikidata gives a row per image, so a repeated triple
    adds its image to the first and is counted."""
    found: dict[tuple[str, str, str], dict[str, Any]] = {}
    for row in rows:
        counts["wd_registry_rows_read"] += 1
        kind, qid, ident = str(row["kind"]), str(row["q"]), str(row["id"])
        one = found.get((kind, qid, ident))
        if one is None:
            counts["wd_registry_rows_used"] += 1
            found[(kind, qid, ident)] = {"qid": qid, "url": item_url(qid), "registry": kind, "registry_id": ident,
                                         "images": [row["image"]] if row.get("image") else [], "terms": WD_TERMS}
            continue
        counts["wd_registry_rows_merged_same_id"] += 1
        if row.get("image") and row["image"] not in one["images"]:
            one["images"].append(row["image"])
    for (kind, qid, ident), payload in found.items():
        counts["wd_registry_id"] += 1
        counts[f"wd_registry_id_{kind}"] += 1
        yield (f"wikidata-item:{qid}", f"wd-registry:{kind}:{ident}", WD_ISSUED, f"{qid} {kind} {ident}",
               "wd_registry_id", payload)


#: The fields of wikidata_rows, as the rows name them.
ROW_FIELDS = ("label", "type", "creator", "height", "width", "image", "collection", "inventory", "inception",
              "lostart", "proveana", "mnr", "jdp")


def items_without_number(rows: Iterable[Mapping[str, Any]], counts: collections.Counter) -> Iterator[Out]:
    """One version per item of wikidata_rows that states no Munich number, with every value its rows
    hold, each field a list of distinct values in file order. An item's rows either all state a
    Munich number or none does; an item that mixes them stops the read, since it would be split."""
    items: dict[str, list[Mapping[str, Any]]] = collections.defaultdict(list)
    for row in rows:
        counts["wd_rows_read"] += 1
        items[str(row["item"])].append(row)
    for uri, found in items.items():
        stated = [bool(r.get("munich")) for r in found]
        if any(stated):
            if not all(stated):
                raise WikidataSourcesError(f"an item with rows that state a Munich number and rows that do not: {uri}")
            counts["wd_rows_left_out_munich_item_read_as_stated_number"] += len(found)
            continue
        unknown = {k for r in found for k in r} - {"item", "munich", *ROW_FIELDS}
        if unknown:
            raise WikidataSourcesError(f"a wikidata_rows field this reader does not know: {sorted(unknown)}")
        qid = _qid(uri) or uri
        counts["wd_rows_used"] += len(found)
        counts["wd_item_fields"] += 1
        values: dict[str, list[str]] = {}
        for r in found:
            for field in ROW_FIELDS:
                v = r.get(field)
                if v not in (None, "") and str(v) not in values.setdefault(field, []):
                    values[field].append(str(v))
        labels = values.get("label") or [qid]
        yield (f"wikidata-item:{qid}", "wd-item-fields", WD_ISSUED, labels[0], "wd_item_fields", {
            "qid": qid, "url": item_url(qid), "rows": len(found),
            **{f"{k}_values": v for k, v in values.items() if v}, "terms": WD_TERMS})


def commons_licences(key: str, family: str, rows: Iterable[Mapping[str, Any]], held: Callable[[str], Optional[str]],
                     counts: collections.Counter) -> Iterator[Out]:
    """One version per row of a Commons licence file. ``held`` gives the reduced copy's path when it is on disk."""
    name = family.replace("-", "_")
    seen: set[str] = set()
    for row in rows:
        counts[f"{name}_rows_read"] += 1
        file = str(row["file"])
        if file in seen:
            counts[f"{name}_rows_left_out_repeated_file"] += 1
            continue
        seen.add(file)
        counts[f"{name}_used"] += 1
        counts["commons_file_licence"] += 1
        licence = dict(row.get("licence") or {})
        path = held(file)
        yield (f"commons-file:{file}", family, COMMONS_ISSUED, file, "commons_file_licence", {
            "file": file, "url": "https://commons.wikimedia.org/wiki/File:" + file.replace(" ", "_"),
            "source_file": key, "items": row.get("items"), "category": row.get("category"),
            "width": row.get("w"), "height": row.get("h"), "image_path": path,
            "licence_short_name": licence.get("LicenseShortName"), "licence_url": licence.get("LicenseUrl"),
            "copyrighted": licence.get("Copyrighted"), "artist_html": licence.get("Artist"),
            "artist_words": plain(licence.get("Artist")), "credit_html": licence.get("Credit"),
            "description_html": licence.get("ImageDescription"), "terms": COMMONS_TERMS})


def goupil_kept(attrs: Mapping[str, Any]) -> dict[str, Any]:
    """An entry's columns without those the parser made: identity keys, normalisation notes and date bounds."""
    return {k: v for k, v in attrs.items()
            if k not in GOUPIL_DERIVED and not k.endswith("_identity_keys") and "_earliest_" not in k and "_latest_" not in k}


def goupil_entries(rows: Iterable[Mapping[str, Any]], counts: collections.Counter) -> Iterator[Out]:
    """One version per Goupil stock-book entry. The file's other rows (people, organisations, page
    documents and the events the parser made from entries) are left out, counted by their kind."""
    seen: set[str] = set()
    for row in rows:
        counts["goupil_file_rows_read"] += 1
        subtype = str(row.get("subtype"))
        if subtype != "stock_book_entry":
            counts[f"goupil_rows_left_out_{subtype}"] += 1
            continue
        key = str(row["key"])
        if key in seen:
            raise WikidataSourcesError(f"a Goupil entry key appears twice: {key}")
        seen.add(key)
        attrs = goupil_kept(row.get("attrs") or {})
        counts["goupil_stock_entry"] += 1
        yield (f"goupil:{key}", "goupil-stock-book", GOUPIL_ISSUED, str(attrs.get("title_display") or key),
               "goupil_stock_entry", {**attrs, "key": key, "url": attrs.get("page_image_url"), "terms": GOUPIL_TERMS})
