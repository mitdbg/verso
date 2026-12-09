#!/usr/bin/env python3
"""Knowledge Base enrichment pipeline for Verso (Sources, Coverage, and Link Structure).

Runs idempotently against PostgreSQL (``verso_serve``):
1. **Sources:** Ingests open-licensed provenance datasets already held in raw staging:
   - Getty Provenance Index — M. Knoedler & Co. Stock Books (CC0 1.0, privacy-filtered)
   - Belgian Looted Art Database (Open Public Info, metadata only, ERR/M-Aktion codes)
   - INHA AGORHA (strictly CC BY 4.0 filtered: RAMA Occupied-Paris art market, Rothschild
     collections in French public institutions, Asian art collectors; strips street addresses & images)
   - Museum für Kunst und Gewerbe Hamburg LIDO XML (CC0 1.0, decorative arts/furniture/Q3)
2. **Coverage:**
   - Resolves geographic stops for 40,835 ERR cards (Jeu de Paume, Neuschwanstein, Buxheim,
     Alt Aussee, Kogl, Nikolsburg, Herrenchiemsee, Munich, etc.)
   - Adds museum holding stops for 46,984 promoted open-museum paintings
   - Expands Getty ULAN authority records from 43,927 source-stated Goupil `Artist ULAN ID` fields
   - Indexes missing ERR / Belgian M-Aktion / LoRA OCR wartime numbers into `verso_serve.numbers`
3. **Link Structure:**
   - Materializes auditable typed cross-source links in `verso_serve.record_links`
   - Safely clusters non-disputed exact cross-source identifier matches (Wikidata QID, MNR,
     non-disputed Munich CCP) into unified multi-record works with explicit `joins.why` provenance
   - Rebuilds the source-attributed Actor / Human Trail graph and refreshes `config_cache`

Usage::

    uv run python scripts/enrich_verso_kb.py --dsn "$VERSO_PG_DSN" \
        --raw-root /srv/almagest/raw/provenance/records --all
"""
from __future__ import annotations

import argparse
import collections
import csv
import glob
import hashlib
import html
import json
import re
import sys
import time
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Iterable, Mapping

import psycopg

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.load_verso_postgres import (
    PRIMARY_ORDER,
    SCHEMA_SQL,
    _UnionFind,
    _refresh_config_cache,
    build_actor_network_and_seed,
)
from services.verso.authorities import normalize_label

_YEAR_RE = re.compile(r"\b(1[4-9]\d{2}|20[0-2]\d)\b")
_ERR_CODE_RE = re.compile(r"\b((?:MA-[A-Z]{1,4}|ERR|R|Ka|Sel|DW|B|G|H|M|P|S|W)\s*[-.]?\s*\d{1,5}(?:[a-zA-Z]|/\d+)?)\b")
_MUNICH_CODE_RE = re.compile(r"\b(?:M[üu]n(?:ich|chen)?\s*(?:CCP\s*)?(?:Nr\.?|No\.?)?|M[üu]\.?\s*Nr\.?)\s*[:#]?\s*(\d{1,5}(?:[a-zA-Z]|/\d+)?)\b", re.I)
_ULAN_NUM_RE = re.compile(r"\b(500\d{6})\b")

# Canonical coordinates for the 11 open-museum providers already in verso_dev
OPEN_MUSEUM_PLACES: dict[str, dict[str, Any]] = {
    "Museum of Modern Art": {"id": "moma-nyc", "name": "Museum of Modern Art, New York", "kind": "museum", "country": "US", "lat": 40.7614, "lon": -73.9776, "qid": "Q188740"},
    "National Gallery of Art": {"id": "nga-dc", "name": "National Gallery of Art, Washington", "kind": "museum", "country": "US", "lat": 38.8913, "lon": -77.0200, "qid": "Q214867"},
    "Minneapolis Institute of Art": {"id": "mia-mn", "name": "Minneapolis Institute of Art", "kind": "museum", "country": "US", "lat": 44.9586, "lon": -93.2741, "qid": "Q1700481"},
    "Tate": {"id": "tate-london", "name": "Tate, London", "kind": "museum", "country": "GB", "lat": 51.4911, "lon": -0.1278, "qid": "Q430682"},
    "Walters Art Museum": {"id": "walters-md", "name": "Walters Art Museum, Baltimore", "kind": "museum", "country": "US", "lat": 39.2964, "lon": -76.6161, "qid": "Q210041"},
    "Smithsonian American Art Museum": {"id": "saam-dc", "name": "Smithsonian American Art Museum, Washington", "kind": "museum", "country": "US", "lat": 38.8979, "lon": -77.0230, "qid": "Q1192305"},
    "National Portrait Gallery (Smithsonian)": {"id": "npg-dc", "name": "National Portrait Gallery, Washington", "kind": "museum", "country": "US", "lat": 38.8979, "lon": -77.0230, "qid": "Q1967614"},
    "National Museum of Asian Art (Smithsonian)": {"id": "nmaa-dc", "name": "National Museum of Asian Art, Washington", "kind": "museum", "country": "US", "lat": 38.8881, "lon": -77.0274, "qid": "Q211882"},
    "Yale University (LUX)": {"id": "yale-lux", "name": "Yale University Art Gallery, New Haven", "kind": "museum", "country": "US", "lat": 41.3084, "lon": -72.9310, "qid": "Q1568434"},
    "Hirshhorn Museum and Sculpture Garden (Smithsonian)": {"id": "hirshhorn-dc", "name": "Hirshhorn Museum, Washington", "kind": "museum", "country": "US", "lat": 38.8882, "lon": -77.0230, "qid": "Q1620587"},
    "National Museum of African Art (Smithsonian)": {"id": "nmafa-dc", "name": "National Museum of African Art, Washington", "kind": "museum", "country": "US", "lat": 38.8880, "lon": -77.0255, "qid": "Q1323125"},
    "Museum für Kunst und Gewerbe Hamburg": {"id": "mkg-hamburg", "name": "Museum für Kunst und Gewerbe Hamburg", "kind": "museum", "country": "DE", "lat": 53.5511, "lon": 10.0094, "qid": "Q571654"},
}

# High-precision alias map for ERR intake & transfer places -> existing verso_serve.places IDs
ERR_PLACE_ALIASES: dict[str, str] = {
    "jeu de paume": "jeu-de-paume",
    "galerie nationale du jeu de paume": "jeu-de-paume",
    "louvre": "louvre",
    "musee du louvre": "louvre",
    "neuschwanstein": "neuschwanstein",
    "schloss neuschwanstein": "neuschwanstein",
    "buxheim": "buxheim",
    "buxheim charterhouse": "buxheim",
    "kloster buxheim": "buxheim",
    "aussee": "aussee",
    "alt aussee": "aussee",
    "altaussee": "aussee",
    "kogl": "kogl",
    "schloss kogl": "kogl",
    "nikolsburg": "nikolsburg",
    "mikulov": "nikolsburg",
    "herrenchiemsee": "herrenchiemsee",
    "chiemsee": "herrenchiemsee",
    "munich": "ccp-munich",
    "munchen": "ccp-munich",
    "muenchen": "ccp-munich",
    "munich central collecting point": "ccp-munich",
    "ccp munich": "ccp-munich",
    "paris": "paris",
    "baden baden": "baden-baden",
    "wiesbaden": "ccp-wiesbaden",
    "marburg": "ccp-marburg",
    "berlin": "berlin",
    "vienna": "vienna",
    "wien": "vienna",
    "linz": "linz",
    "fuessen": "fussen",
    "fussen": "fussen",
    "seisenegg": "seisenegg",
    "lager peter": "neuschwanstein",
    "kogl castle": "kogl",
}

DISPUTED_CHECKS = frozenset({
    "notice-munich-number", "mnr-number-agrees", "number-artist", "number-object-kind", "number-size",
})
MERGEABLE_WORK_KINDS = frozenset({
    "notice", "museum", "museum_open", "mkg_hamburg", "agorha_rothschild",
    "card", "err_card", "goering_record", "dhm_linz", "wikidata", "photo",
    "ledger", "belgium_looted",
})


def _strip_html(raw: str) -> str:
    txt = re.sub(r"(?i)<br\s*/?>", "\n", raw or "")
    txt = html.unescape(re.sub(r"(?s)<[^>]+>", " ", txt)).replace("\xa0", " ")
    return re.sub(r"[ \t\r\n]+", " ", txt).strip()


def _years_of(text: str | None) -> tuple[int | None, int | None]:
    if not text:
        return None, None
    ys = [int(y) for y in _YEAR_RE.findall(str(text))]
    return (min(ys), max(ys)) if ys else (None, None)


def _norm_err(raw: str) -> str:
    return re.sub(r"\s+", "", raw).upper().strip(".-")


# ======================================================================================
# 1. Pure Parsers (unit-tested offline without Postgres)
# ======================================================================================

def parse_knoedler_row(row: Mapping[str, str]) -> dict[str, Any] | None:
    """Parse one Getty Knoedler CSV row into a public-safe Verso record dict.

    Enforces privacy invariant: drops ``Buy Auth Addr 1/2`` street addresses.
    """
    pi_no = (row.get("PI Record No.") or row.get("\ufeffPI Record No.") or "").strip()
    if not pi_no:
        return None
    rid = f"knoedler:{pi_no}"
    title = (row.get("Title") or "").strip() or f"Knoedler stock entry {pi_no}"
    artist = (row.get("Artist Name 1") or row.get("Art. Authority 1") or "").strip()
    stock_book = (row.get("Stock Book No.") or "").strip()
    kn_num = (row.get("Knoedler Number") or "").strip()
    entry_y = (row.get("Entry Date-Year") or "").strip()
    sale_y = (row.get("Sale Date-Year") or "").strip()
    entry_date = "-".join(p for p in (entry_y, (row.get("Entry Date-Month") or "").strip(), (row.get("Entry Date-Day") or "").strip()) if p)
    sale_date = "-".join(p for p in (sale_y, (row.get("Sale Date-Month") or "").strip(), (row.get("Sale Date-Day") or "").strip()) if p)

    fields: list[dict[str, str]] = [
        {"label": "PI Record No.", "value": pi_no},
    ]
    if stock_book:
        fields.append({"label": "Stock book", "value": stock_book})
    if kn_num:
        fields.append({"label": "Knoedler no.", "value": kn_num})
    if row.get("Object Type"):
        fields.append({"label": "Object type", "value": row["Object Type"].strip()})
    if row.get("Materials"):
        fields.append({"label": "Materials", "value": row["Materials"].strip()})
    if row.get("Dimensions"):
        fields.append({"label": "Dimensions", "value": row["Dimensions"].strip()})
    if entry_date:
        fields.append({"label": "Entry date", "value": entry_date})
    if sale_date:
        fields.append({"label": "Sale date", "value": sale_date})
    if row.get("Transaction"):
        fields.append({"label": "Transaction", "value": row["Transaction"].strip()})

    # Sellers & Buyers (NEVER include Buy Auth Addr 1/2!)
    for idx in ("1", "2", "3"):
        s = (row.get(f"Sell Auth Name {idx}") or row.get(f"Seller Name {idx}") or "").strip()
        if s:
            fields.append({"label": "Seller", "value": s})
    for idx in ("1", "2"):
        b = (row.get(f"Buy Auth Name {idx}") or row.get(f"Buyer Name {idx}") or "").strip()
        if b:
            fields.append({"label": "Buyer", "value": b})
    for idx in range(1, 10):
        po = (row.get(f"prev own auth{idx}") or row.get(f"prev own {idx}") or "").strip()
        if po:
            fields.append({"label": "Previous owner", "value": po})
    if row.get("post own auth") or row.get("post owner"):
        fields.append({"label": "Post owner", "value": (row.get("post own auth") or row.get("post owner") or "").strip()})
    if row.get("Present Loc Inst"):
        fields.append({"label": "Present institution", "value": row["Present Loc Inst"].strip()})
    if row.get("Present Loc Acc"):
        fields.append({"label": "Accession number", "value": row["Present Loc Acc"].strip()})
    if row.get("Price Amount"):
        price = f"{row['Price Amount'].strip()} {(row.get('Price Currency') or '').strip()}".strip()
        fields.append({"label": "Sale price", "value": price})

    numbers = [{"kind": "other", "norm": pi_no.upper(), "verbatim": pi_no, "how": "stated"}]
    if row.get("Present Loc Acc") and len(row["Present Loc Acc"].strip()) >= 3:
        acc = row["Present Loc Acc"].strip()
        numbers.append({"kind": "inventory", "norm": acc.upper(), "verbatim": acc, "how": "stated"})

    url = (row.get("Rosetta Handle") or "").strip() or None
    source = {
        "name": "Getty Provenance Index, M. Knoedler & Co. Stock Books (1872–1970)",
        "ref": pi_no,
        "url": url,
        "licence": "CC0 1.0 Universal Public Domain Dedication (Getty Research Institute)",
    }
    body = {
        "id": rid,
        "kind": "knoedler",
        "kind_label": "Knoedler stock book entry",
        "title": title,
        "artist": artist,
        "source": source,
        "fields": fields,
        "numbers": numbers,
        "compare": {
            "title": [title],
            **({"artist": [artist]} if artist else {}),
            **({"size": [row["Dimensions"].strip()]} if row.get("Dimensions") else {}),
        },
        "images": [],
        "reading": [],
    }
    ys = [int(y) for y in (entry_y, sale_y) if y.isdigit() and 1500 <= int(y) <= 2025]
    return {
        "id": rid,
        "kind": "knoedler",
        "kind_label": "Knoedler stock book entry",
        "title": title,
        "artist": artist,
        "source": source,
        "body": body,
        "numbers": numbers,
        "min_year": min(ys) if ys else None,
        "max_year": max(ys) if ys else None,
        "held_name": (row.get("Present Loc Inst") or "").strip(),
        "search_text": " ".join([title, artist, pi_no, " ".join(f["value"] for f in fields[:12])]),
    }


def parse_belgium_html(page_html: str, *, node_id: str) -> dict[str, Any] | None:
    """Parse one Belgian Looted Art (lootedart.belgium.be) HTML page (metadata only, no images)."""
    canon_m = re.search(r'<link[^>]+rel="canonical"[^>]+href="([^"]+)"', page_html, re.I)
    meta_desc_m = re.search(r'<meta[^>]+name="description"[^>]+content="([^"]+)"', page_html, re.I)
    main_m = re.search(r"<main[^>]*>(.*?)</main>", page_html, re.S | re.I)
    body_html = main_m.group(1) if main_m else page_html

    h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", body_html, re.S | re.I)
    h1_text = _strip_html(h1_m.group(1)) if h1_m else ""
    url = html.unescape(canon_m.group(1)).strip() if canon_m else f"https://lootedart.belgium.be/en/node/{node_id}"
    meta_desc = html.unescape(meta_desc_m.group(1)).strip() if meta_desc_m else ""

    fields: list[dict[str, str]] = []
    fmap: dict[str, str] = {}
    for raw_lbl, raw_val in re.findall(
        r'class="[^"]*field__label[^"]*"[^>]*>(.*?)</div>\s*<div[^>]*class="[^"]*field__item[^"]*"[^>]*>(.*?)</div>',
        body_html,
        re.S | re.I,
    ):
        lbl = _strip_html(raw_lbl).rstrip(":").strip()
        val = _strip_html(raw_val)
        if not lbl or not val:
            continue
        fields.append({"label": lbl, "value": val})
        fmap.setdefault(lbl.lower(), val)

    if meta_desc:
        fields.insert(0, {"label": "Inventory / ERR reference", "value": meta_desc})

    title = fmap.get("art title") or h1_text or f"Belgian looted art record {node_id}"
    artist = fmap.get("artist") or ""
    if " - " in title and artist and title.startswith(artist):
        title = title.split(" - ", 1)[1].strip() or title

    rid = f"belgium:{node_id}"
    numbers: list[dict[str, str]] = []
    seen_nums: set[tuple[str, str]] = set()
    ref_hay = " ".join([meta_desc, " ".join(f["value"] for f in fields)])
    for m in _ERR_CODE_RE.finditer(ref_hay):
        norm = _norm_err(m.group(1))
        if len(norm) >= 3 and ("err", norm) not in seen_nums:
            seen_nums.add(("err", norm))
            numbers.append({"kind": "err", "norm": norm, "verbatim": m.group(1).strip(), "how": "stated"})
    for m in _MUNICH_CODE_RE.finditer(ref_hay):
        norm = m.group(1).lstrip("0") or m.group(1)
        if ("munich", norm) not in seen_nums:
            seen_nums.add(("munich", norm))
            numbers.append({"kind": "munich", "norm": norm, "verbatim": m.group(0).strip(), "how": "stated"})

    source = {
        "name": "Belgian Looted Art Database (FPS Economy / ORE)",
        "ref": meta_desc or f"node/{node_id}",
        "url": url,
        "licence": "Belgian public information (unconditional reuse of text/metadata; images & PDFs excluded)",
    }
    body = {
        "id": rid,
        "kind": "belgium_looted",
        "kind_label": "Belgian looted art report",
        "kind_note": (
            "Reported wartime loss / ERR recovery listing from lootedart.belgium.be for researcher verification — "
            "never an automated determination of current ownership."
        ),
        "title": title,
        "artist": artist,
        "source": source,
        "fields": fields,
        "numbers": numbers,
        "compare": {
            "title": [title],
            **({"artist": [artist]} if artist else {}),
            **({"size": [fmap["dimension"]]} if fmap.get("dimension") else {}),
        },
        "images": [],
        "reading": [],
    }
    return {
        "id": rid,
        "kind": "belgium_looted",
        "kind_label": "Belgian looted art report",
        "title": title,
        "artist": artist,
        "source": source,
        "body": body,
        "numbers": numbers,
        "search_text": " ".join([title, artist, meta_desc, " ".join(f["value"] for f in fields[:12])]),
    }


def _agorha_is_cc_by_4(content: Mapping[str, Any]) -> bool:
    mgmt = content.get("recordManagementInformation")
    if not isinstance(mgmt, Mapping):
        return False
    blob = json.dumps(mgmt, ensure_ascii=False)
    return "CC BY 4.0" in blob or "Attribution 4.0" in blob


def parse_agorha_record(rec: Mapping[str, Any], *, folder: str) -> dict[str, Any] | None:
    """Parse one INHA AGORHA notice if and only if it explicitly states CC BY 4.0.

    Strictly strips ``addressInformation`` (street addresses/postal codes) and ``mediaInformation``.
    """
    content = rec.get("content")
    internal = rec.get("internal")
    if not isinstance(content, Mapping) or not isinstance(internal, Mapping):
        return None
    if not _agorha_is_cc_by_4(content):
        return None

    uid = str(internal.get("uniqueKey") or rec.get("id") or "").strip()
    if not uid:
        return None
    permalink = str(internal.get("permalink") or "").strip() or None

    kind_map = {
        "db76_PERSON": ("agorha_rama", "INHA AGORHA Occupied-Paris art market (RAMA)"),
        "db68_ARTWORK": ("agorha_rothschild", "INHA AGORHA Rothschild collection"),
        "db81_PERSON": ("agorha_asian_art", "INHA AGORHA Asian art collectors in France"),
        "db81_COLLECTION": ("agorha_asian_art", "INHA AGORHA Asian art collectors in France"),
    }
    kind, kind_label = kind_map.get(folder, ("agorha_rothschild", "INHA AGORHA record"))
    rid = f"agorha:{folder.lower()}:{uid}"

    ident = content.get("identificationInformation") if isinstance(content.get("identificationInformation"), Mapping) else {}
    fields: list[dict[str, str]] = []
    title = ""
    artist = ""

    # Extract person name (db76 / db81_PERSON) — prefer canonical computedFacetPerson or full surname+forename
    cfp = content.get("computedFacetPerson")
    if isinstance(cfp, list) and cfp and isinstance(cfp[0], str):
        # e.g. "/personne/Schmidt, Heinrich Justus" -> "Schmidt, Heinrich Justus"
        cand = cfp[0].rsplit("/", 1)[-1].strip()
        if cand:
            title = _strip_html(cand)
    if not title:
        names = ident.get("name")
        if isinstance(names, list) and names:
            n0 = names[0] if isinstance(names[0], Mapping) else {}
            fn = (n0.get("firstname") or n0.get("firstName") or {}).get("value", "") if isinstance(n0.get("firstname") or n0.get("firstName"), Mapping) else ""
            ln = (n0.get("lastname") or n0.get("lastName") or n0.get("name") or {}).get("value", "") if isinstance(n0.get("lastname") or n0.get("lastName") or n0.get("name"), Mapping) else ""
            full = (n0.get("fullname") or n0.get("fullName") or {}).get("value", "") if isinstance(n0.get("fullname") or n0.get("fullName"), Mapping) else ""
            title = _strip_html(full or f"{fn} {ln}".strip())

    # Extract documented person-to-person links (e.g. RAMA Occupied-Paris art market collaborations)
    pl_info = content.get("personLinkInformation")
    if isinstance(pl_info, Mapping):
        plinks = pl_info.get("personLink")
        if isinstance(plinks, list):
            for pl in plinks[:12]:
                if not isinstance(pl, Mapping):
                    continue
                p_obj = pl.get("person")
                if not isinstance(p_obj, Mapping):
                    continue
                p_path = str(p_obj.get("conceptPath") or "").rsplit("/", 1)[-1].strip()
                p_val = p_path or _strip_html(str(p_obj.get("value") or "")).split("(", 1)[0].strip()
                if p_val and len(p_val) >= 2:
                    fields.append({"label": "Documented associate", "value": p_val[:180]})

    # Extract collection/artwork title (db68 / db81_COLLECTION)
    if not title:
        for key in ("identification", "title", "designation"):
            val = ident.get(key)
            if isinstance(val, list) and val:
                v0 = val[0]
                if isinstance(v0, Mapping):
                    t_obj = v0.get("title") or v0.get("value") or v0.get("label")
                    if isinstance(t_obj, Mapping) and t_obj.get("value"):
                        title = _strip_html(str(t_obj["value"]))
                        break
                    elif isinstance(t_obj, str) and t_obj.strip():
                        title = _strip_html(t_obj)
                        break
    if not title:
        title = _strip_html(str(internal.get("digest") or f"AGORHA {folder} {uid}"))[:200]

    # Extract clean biographical / historical notes (NEVER touch addressInformation or mediaInformation!)
    for section_key, label in (
        ("identificationInformation", "Note"),
        ("activityInformation", "Activity"),
        ("historicalInformation", "History"),
        ("descriptionInformation", "Description"),
    ):
        sec = content.get(section_key)
        if not isinstance(sec, Mapping):
            continue
        notes = sec.get("note")
        if isinstance(notes, list):
            for n in notes[:3]:
                if isinstance(n, Mapping):
                    for nv in n.values():
                        if isinstance(nv, Mapping) and isinstance(nv.get("value"), str):
                            clean = _strip_html(nv["value"])
                            if clean and len(clean) >= 4:
                                fields.append({"label": label, "value": clean[:1500]})
                                break

    # Extract creator for db68_ARTWORK
    creation = content.get("creationInformation")
    if isinstance(creation, Mapping):
        creators = creation.get("creator")
        if isinstance(creators, list) and creators and isinstance(creators[0], Mapping):
            c_lbl = creators[0].get("person") or creators[0].get("label")
            if isinstance(c_lbl, Mapping) and c_lbl.get("value"):
                artist = _strip_html(str(c_lbl["value"]))

    # Extract inventory / reference numbers
    numbers: list[dict[str, str]] = []
    ref_info = content.get("referenceInformation")
    if isinstance(ref_info, Mapping):
        refs = ref_info.get("reference")
        if isinstance(refs, list):
            for r_item in refs[:4]:
                if isinstance(r_item, Mapping):
                    rv = r_item.get("value") or r_item.get("label")
                    if isinstance(rv, Mapping) and rv.get("value"):
                        txt = _strip_html(str(rv["value"]))
                        if txt:
                            fields.append({"label": "Reference", "value": txt[:300]})

    source = {
        "name": "Institut national d'histoire de l'art (France), AGORHA",
        "ref": str(uid),
        "url": permalink,
        "licence": "Attribution 4.0 International (CC BY 4.0) — text/metadata only; illustrations excluded",
        "credit": "Institut national d'histoire de l'art (France), AGORHA",
    }
    body: dict[str, Any] = {
        "id": rid,
        "kind": kind,
        "kind_label": kind_label,
        "title": title,
        "artist": artist,
        "source": source,
        "fields": fields,
        "numbers": numbers,
        "compare": {"title": [title], **({"artist": [artist]} if artist else {})},
        "images": [],
        "reading": [],
    }
    if kind == "agorha_rama":
        body["kind_note"] = (
            "INHA RAMA biographical notice of a person or firm active in the French art market (1940–1945) — "
            "a scholarly reference, never an accusation."
        )
    return {
        "id": rid,
        "kind": kind,
        "kind_label": kind_label,
        "title": title,
        "artist": artist,
        "source": source,
        "body": body,
        "numbers": numbers,
        "search_text": " ".join([title, artist, uid, " ".join(f["value"] for f in fields[:6])]),
    }


def _bulk_upsert_records(pg: psycopg.Connection, recs: list[dict[str, Any]]) -> int:
    """Fast pipelined batched upsert of records + numbers + works via executemany."""
    if not recs:
        return 0
    rec_rows = [
        (
            rec["id"], rec["kind"], rec["kind_label"], rec["title"], rec["artist"],
            json.dumps(rec["source"], ensure_ascii=False),
            json.dumps(rec["body"], ensure_ascii=False),
            rec["search_text"],
        )
        for rec in recs
    ]
    num_rows = [
        (rec["id"], num["kind"], num["norm"], num["verbatim"], num["how"])
        for rec in recs
        for num in (rec.get("numbers") or [])
    ]
    work_rows = []
    for rec in recs:
        refs = [{"kind": n["kind"], "value": n["norm"], "label": n["kind"].capitalize()} for n in (rec.get("numbers") or [])[:3]]
        held_name = rec.get("held_name") or ""
        work_rows.append((
            rec["id"], rec["title"], rec["artist"], rec["kind"], rec["kind_label"],
            rec["id"], rec["kind"], bool(held_name), held_name,
            rec.get("min_year"), rec.get("max_year"),
            json.dumps(refs, ensure_ascii=False), rec["search_text"],
        ))

    with pg.cursor() as cur:
        cur.executemany(
            """
            INSERT INTO verso_serve.records (id, kind, kind_label, title, artist, source, thumb, has_image, picture_file, body, search_vec)
            VALUES (%s, %s, %s, %s, %s, %s::jsonb, NULL, FALSE, '', %s::jsonb, to_tsvector('simple', %s))
            ON CONFLICT (id) DO UPDATE SET
                kind = EXCLUDED.kind, kind_label = EXCLUDED.kind_label,
                title = EXCLUDED.title, artist = EXCLUDED.artist,
                source = EXCLUDED.source, body = EXCLUDED.body, search_vec = EXCLUDED.search_vec
            """,
            rec_rows,
        )
        if num_rows:
            cur.execute("DELETE FROM verso_serve.numbers WHERE record_id = ANY(%s)", ([rec["id"] for rec in recs],))
            cur.executemany(
                """
                INSERT INTO verso_serve.numbers (record_id, kind, norm, verbatim, how)
                VALUES (%s, %s, %s, %s, %s)
                """,
                num_rows,
            )
        cur.executemany(
            """
            INSERT INTO verso_serve.works (
                id, is_work, title, artist, primary_kind, kind_label,
                record_ids, source_kinds, held_now, held_name,
                min_year, max_year, refs, search_vec
            )
            VALUES (%s, TRUE, %s, %s, %s, %s, ARRAY[%s], ARRAY[%s], %s, %s, %s, %s, %s::jsonb, to_tsvector('simple', %s))
            ON CONFLICT (id) DO UPDATE SET
                is_work = TRUE, title = EXCLUDED.title, artist = EXCLUDED.artist,
                refs = EXCLUDED.refs, search_vec = EXCLUDED.search_vec
            """,
            work_rows,
        )
    return len(recs)


# ======================================================================================
# 2. Source Ingestion Runners
# ======================================================================================

def ingest_knoedler(pg: psycopg.Connection, csv_path: Path, *, limit: int = 0) -> int:
    t0 = time.monotonic()
    total = 0
    batch: list[dict[str, Any]] = []
    with csv_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            rec = parse_knoedler_row(row)
            if rec is None:
                continue
            batch.append(rec)
            if len(batch) >= 1000:
                total += _bulk_upsert_records(pg, batch)
                pg.commit()
                batch.clear()
                if limit and total >= limit:
                    break
    if batch:
        total += _bulk_upsert_records(pg, batch)
        pg.commit()
    print(f"[knoedler] Upserted {total:,} Knoedler stock book entries in {time.monotonic()-t0:.1f}s")
    return total


def ingest_belgium(pg: psycopg.Connection, root_dir: Path) -> int:
    t0 = time.monotonic()
    work_dir = root_dir / "work"
    total = 0
    batch: list[dict[str, Any]] = []
    for path in sorted(work_dir.glob("*.html")):
        rec = parse_belgium_html(path.read_text(encoding="utf-8", errors="replace"), node_id=path.stem)
        if rec is None:
            continue
        batch.append(rec)
        if len(batch) >= 500:
            total += _bulk_upsert_records(pg, batch)
            pg.commit()
            batch.clear()
    if batch:
        total += _bulk_upsert_records(pg, batch)
        pg.commit()
    print(f"[belgium] Upserted {total:,} Belgian Looted Art records in {time.monotonic()-t0:.1f}s")
    return total


def ingest_agorha(pg: psycopg.Connection, root_dir: Path) -> int:
    t0 = time.monotonic()
    total = 0
    skipped_licence = 0
    batch: list[dict[str, Any]] = []
    for folder in ("db76_PERSON", "db68_ARTWORK", "db81_PERSON", "db81_COLLECTION"):
        for fpath in sorted(glob.glob(str(root_dir / "exports" / folder / "p*.json"))):
            data = json.loads(Path(fpath).read_text(encoding="utf-8"))
            items = data if isinstance(data, list) else []
            if isinstance(data, dict):
                for v in data.values():
                    if isinstance(v, list) and v and isinstance(v[0], dict):
                        items = v
                        break
            for raw in items:
                rec = parse_agorha_record(raw, folder=folder)
                if rec is None:
                    skipped_licence += 1
                    continue
                batch.append(rec)
                if len(batch) >= 500:
                    total += _bulk_upsert_records(pg, batch)
                    pg.commit()
                    batch.clear()
    if batch:
        total += _bulk_upsert_records(pg, batch)
        pg.commit()
    print(f"[agorha] Upserted {total:,} CC BY 4.0 records ({skipped_licence:,} skipped non-CC-BY) in {time.monotonic()-t0:.1f}s")
    return total


def ingest_mkg(pg: psycopg.Connection, root_dir: Path) -> int:
    """Stream CC0 1.0 Museum für Kunst und Gewerbe Hamburg LIDO XML (decorative arts/furniture/Q3)."""
    t0 = time.monotonic()
    total = 0
    batch: list[dict[str, Any]] = []
    for xml_path in sorted(root_dir.glob("mkg_lido*.xml")):
        for _event, elem in ET.iterparse(str(xml_path), events=("end",)):
            if not elem.tag.endswith("}lido") and elem.tag != "lido":
                continue
            rec_id = ""
            title = ""
            artist = ""
            obj_type = ""
            date_str = ""
            meas = ""
            credit = ""
            inv_no = ""
            for child in elem.iter():
                tag = child.tag.split("}")[-1]
                txt = (child.text or "").strip()
                if not txt:
                    continue
                if tag == "lidoRecID" and not rec_id:
                    rec_id = txt
                elif tag == "appellationValue" and not title:
                    title = txt
                elif tag == "nameActorSet" and not artist:
                    artist = txt
                elif tag == "term" and not obj_type:
                    obj_type = txt
                elif tag == "displayDate" and not date_str:
                    date_str = txt
                elif tag == "displayObjectMeasurements" and not meas:
                    meas = txt
                elif tag == "creditLine" and not credit:
                    credit = txt
                elif tag == "workID" and not inv_no:
                    inv_no = txt
            elem.clear()
            if not rec_id:
                continue
            y0, y1 = _years_of(date_str)
            # Keep pre-1946 objects or objects with explicit acquisition credit line
            if y1 is not None and y1 > 1945 and not credit:
                continue
            rid = f"mkg:{rec_id}"
            fields = [
                {"label": "Inventory number", "value": inv_no or rec_id},
                *([{"label": "Object type", "value": obj_type}] if obj_type else []),
                *([{"label": "Date", "value": date_str}] if date_str else []),
                *([{"label": "Dimensions", "value": meas}] if meas else []),
                *([{"label": "Credit line", "value": credit}] if credit else []),
            ]
            source = {
                "name": "Museum für Kunst und Gewerbe Hamburg",
                "ref": inv_no or rec_id,
                "url": None,
                "licence": "CC0 1.0 Universal Public Domain Dedication (MKG Hamburg)",
            }
            numbers = [{"kind": "inventory", "norm": (inv_no or rec_id).upper(), "verbatim": inv_no or rec_id, "how": "stated"}]
            body = {
                "id": rid,
                "kind": "mkg_hamburg",
                "kind_label": "MKG Hamburg collection (CC0)",
                "title": title or f"MKG Hamburg {inv_no or rec_id}",
                "artist": artist,
                "source": source,
                "fields": fields,
                "numbers": numbers,
                "compare": {"title": [title or rec_id], **({"artist": [artist]} if artist else {})},
                "images": [],
                "reading": [],
            }
            batch.append({
                "id": rid,
                "kind": "mkg_hamburg",
                "kind_label": "MKG Hamburg collection (CC0)",
                "title": body["title"],
                "artist": artist,
                "source": source,
                "body": body,
                "numbers": numbers,
                "min_year": y0,
                "max_year": y1,
                "held_name": "Museum für Kunst und Gewerbe Hamburg",
                "search_text": " ".join([body["title"], artist, obj_type, credit, inv_no]),
            })
            if len(batch) >= 1000:
                total += _bulk_upsert_records(pg, batch)
                pg.commit()
                batch.clear()
    if batch:
        total += _bulk_upsert_records(pg, batch)
        pg.commit()
    print(f"[mkg] Upserted {total:,} MKG Hamburg CC0 records in {time.monotonic()-t0:.1f}s")
    return total


# ======================================================================================
# 3. Coverage Backfill (ERR stops, Open-Museum stops, Goupil ULAN authorities, numbers)
# ======================================================================================

def backfill_coverage(pg: psycopg.Connection) -> dict[str, int]:
    """Close major geographic, authority, and identifier holes across existing records."""
    t0 = time.monotonic()
    stats = {"err_stops_added": 0, "err_works_placed": 0, "museum_stops_added": 0, "ulan_authorities_added": 0, "numbers_added": 0}

    # Ensure open-museum places exist in verso_serve.places
    for p in OPEN_MUSEUM_PLACES.values():
        pg.execute(
            """
            INSERT INTO verso_serve.places (id, name, kind, country, lat, lon, qid, note)
            VALUES (%s, %s, %s, %s, %s, %s, %s, '')
            ON CONFLICT (id) DO NOTHING
            """,
            (p["id"], p["name"], p["kind"], p["country"], p["lat"], p["lon"], p["qid"]),
        )
    pg.commit()

    # Load full place lookup map (normalized name -> (place_id, place_kind, place_name))
    place_by_id: dict[str, tuple[str, str, str]] = {}
    place_lookup: dict[str, str] = {}
    for pid, pname, pkind in pg.execute("SELECT id, name, kind FROM verso_serve.places").fetchall():
        place_by_id[pid] = (pid, pkind, pname)
        norm = normalize_label(pname)
        if norm:
            place_lookup.setdefault(norm, pid)
    for alias, target_pid in ERR_PLACE_ALIASES.items():
        if target_pid in place_by_id:
            place_lookup[normalize_label(alias)] = target_pid

    def resolve_place(raw: str) -> str | None:
        norm = normalize_label(raw)
        if not norm:
            return None
        if norm in place_lookup:
            return place_lookup[norm]
        # Check prefix / token match against key ERR depots
        for alias, pid in ERR_PLACE_ALIASES.items():
            if pid in place_by_id and alias in norm:
                return pid
        return None

    # ---- 3a. Backfill ERR card stops + ERR/Munich/Linz numbers ----
    err_stops_batch: list[tuple[Any, ...]] = []
    err_work_updates: list[tuple[Any, ...]] = []
    err_nums_batch: list[tuple[Any, ...]] = []

    with pg.cursor(name="backfill_err_cur") as cur:
        cur.itersize = 5000
        cur.execute("SELECT id, body FROM verso_serve.records WHERE kind = 'err_card'")
        for rid, body_raw in cur:
            body = body_raw if isinstance(body_raw, dict) else json.loads(body_raw)
            fields = body.get("fields") or []
            fmap: dict[str, list[str]] = collections.defaultdict(list)
            for f in fields:
                if isinstance(f, dict) and f.get("label") and f.get("value"):
                    fmap[str(f["label"]).strip().lower()].append(str(f["value"]).strip())

            # Index ERR inventory, Munich, and Linz numbers cleanly
            for inv in fmap.get("inventory no.", []):
                first_line = inv.splitlines()[0].strip()
                m = _ERR_CODE_RE.search(first_line)
                if m:
                    err_nums_batch.append((rid, "err", _norm_err(m.group(1)), m.group(1).strip(), "stated"))
            for mn in fmap.get("munich no.", []):
                clean_m = re.sub(r"\s+", "", mn).lstrip("0")
                if clean_m and re.match(r"^\d+", clean_m):
                    err_nums_batch.append((rid, "munich", clean_m.split("/")[0], mn, "stated"))
            for ln in fmap.get("linz no.", []):
                clean_l = re.sub(r"\s+", "", ln).lstrip("0")
                if clean_l and re.match(r"^\d+", clean_l):
                    err_nums_batch.append((rid, "linz", clean_l.split("/")[0], ln, "stated"))

            # Build ordered geographic stops: Intake place -> Transfer places -> Repatriation
            step = 0
            placed_pids: list[str] = []
            placed_pkinds: list[str] = []
            years: list[int] = []

            intake_date = (fmap.get("intake date") or [None])[0]
            for raw_in in fmap.get("intake place", []):
                pid = resolve_place(raw_in)
                y0, y1 = _years_of(intake_date)
                if y0:
                    years.append(y0)
                if pid:
                    err_stops_batch.append((rid, step, "depot", "placed", pid, raw_in[:200], raw_in[:200], "Intake place", "field", None, intake_date, "exact" if y0 else None, y0, y1))
                    placed_pids.append(pid)
                    placed_pkinds.append(place_by_id[pid][1])
                else:
                    err_stops_batch.append((rid, step, "depot", "unresolved", None, raw_in[:200], raw_in[:200], "Intake place", "field", None, intake_date, None, y0, y1))
                step += 1

            for raw_tr in fmap.get("transfer places and dates, in the card's order", []):
                for seg in [s.strip() for s in re.split(r"\n|;", raw_tr) if s.strip()][:8]:
                    place_txt = re.split(r"\s*[\(\[]|\s*,\s*\d{2,4}", seg, maxsplit=1)[0].strip(" :-,;")
                    pid = resolve_place(place_txt)
                    y0, y1 = _years_of(seg)
                    if y0:
                        years.append(y0)
                    if pid:
                        err_stops_batch.append((rid, step, "depot", "placed", pid, place_txt[:200], seg[:240], "Transfer", "field", None, seg[:120], "exact" if y0 else None, y0, y1))
                        placed_pids.append(pid)
                        placed_pkinds.append(place_by_id[pid][1])
                    else:
                        # Explicitly preserve unresolved stop so gap-safe LEAD() never fabricates an edge!
                        err_stops_batch.append((rid, step, "depot", "unresolved", None, place_txt[:200], seg[:240], "Transfer", "field", None, seg[:120], None, y0, y1))
                    step += 1

            if placed_pids:
                uniq_pids = list(dict.fromkeys(placed_pids))
                uniq_pkinds = list(dict.fromkeys(placed_pkinds))
                primary_pid = uniq_pids[-1]
                primary_pname = place_by_id[primary_pid][2]
                err_work_updates.append((
                    uniq_pids, uniq_pkinds, primary_pid, primary_pname,
                    min(years) if years else None, max(years) if years else None, rid,
                ))

    # Delete previous ERR stops idempotently then bulk COPY new stops with explicit BIGINT ids
    pg.execute("DELETE FROM verso_serve.stops WHERE record_id LIKE 'err-card:%'")
    next_stop_id = int(pg.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM verso_serve.stops").fetchone()[0])
    with pg.cursor().copy(
        "COPY verso_serve.stops (id, record_id, step, layer, status, place_id, written, words, field, how, lang, date_words, date_how, y0, y1) FROM STDIN"
    ) as cp:
        for row in err_stops_batch:
            cp.write_row((next_stop_id, *row))
            next_stop_id += 1
    stats["err_stops_added"] = len(err_stops_batch)

    with pg.cursor() as cur:
        cur.executemany(
            """
            UPDATE verso_serve.works
            SET is_work = TRUE,
                place_ids = %s,
                place_kinds = %s,
                primary_place_id = %s,
                primary_place_name = %s,
                min_year = COALESCE(min_year, %s),
                max_year = COALESCE(max_year, %s)
            WHERE id = %s
            """,
            err_work_updates,
        )
    stats["err_works_placed"] = len(err_work_updates)

    existing_err_nums: set[tuple[str, str, str]] = {
        (r[0], r[1], r[2])
        for r in pg.execute("SELECT record_id, kind, norm FROM verso_serve.numbers WHERE record_id LIKE 'err-card:%'").fetchall()
    }
    fresh_err_nums: list[tuple[Any, ...]] = []
    for row in err_nums_batch:
        key = (row[0], row[1], row[2])
        if key not in existing_err_nums:
            existing_err_nums.add(key)
            fresh_err_nums.append(row)
    if fresh_err_nums:
        with pg.cursor().copy("COPY verso_serve.numbers (record_id, kind, norm, verbatim, how) FROM STDIN") as cp:
            for row in fresh_err_nums:
                cp.write_row(row)
    stats["numbers_added"] += len(fresh_err_nums)
    pg.commit()
    print(f"[coverage] ERR backfill: {stats['err_stops_added']:,} stops, {stats['err_works_placed']:,} placed ERR works, {len(fresh_err_nums):,} numbers ({time.monotonic()-t0:.1f}s)")

    # ---- 3b. Holding museum stops for promoted open-museum paintings & MKG Hamburg ----
    t1 = time.monotonic()
    mus_stops: list[tuple[Any, ...]] = []
    mus_work_updates: list[tuple[Any, ...]] = []
    for rid, held_name in pg.execute(
        """
        SELECT id, held_name
        FROM verso_serve.works
        WHERE is_work = TRUE AND primary_kind IN ('museum_open', 'mkg_hamburg')
          AND held_name <> '' AND (place_ids IS NULL OR array_length(place_ids, 1) IS NULL)
        """
    ).fetchall():
        pinfo = OPEN_MUSEUM_PLACES.get(held_name)
        if not pinfo:
            continue
        pid = pinfo["id"]
        mus_stops.append((rid, 0, "museum", "placed", pid, pinfo["name"], held_name, "Holding institution", "museum", None, None, None, None, None))
        mus_work_updates.append(([pid], ["museum"], pid, pinfo["name"], pid, rid))

    if mus_stops:
        pg.execute("DELETE FROM verso_serve.stops WHERE record_id = ANY(%s)", ([r[0] for r in mus_stops],))
        next_stop_id = int(pg.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM verso_serve.stops").fetchone()[0])
        with pg.cursor().copy(
            "COPY verso_serve.stops (id, record_id, step, layer, status, place_id, written, words, field, how, lang, date_words, date_how, y0, y1) FROM STDIN"
        ) as cp:
            for row in mus_stops:
                cp.write_row((next_stop_id, *row))
                next_stop_id += 1
        with pg.cursor() as cur:
            cur.executemany(
                """
                UPDATE verso_serve.works
                SET place_ids = %s, place_kinds = %s, primary_place_id = %s,
                    primary_place_name = %s, held_id = %s, held_now = TRUE
                WHERE id = %s
                """,
                mus_work_updates,
            )
    stats["museum_stops_added"] = len(mus_stops)
    pg.commit()
    print(f"[coverage] Open-museum holding stops: {stats['museum_stops_added']:,} placed ({time.monotonic()-t1:.1f}s)")

    # ---- 3c. Expand Getty ULAN authorities from 43,927 source-stated Goupil Artist ULAN IDs ----
    t2 = time.monotonic()
    ulan_rows = pg.execute(
        """
        SELECT DISTINCT ON (u_id) u_id, artist
        FROM (
            SELECT trim(f->>'value') AS u_id, trim(r.artist) AS artist
            FROM verso_serve.records r, jsonb_array_elements(r.body->'fields') f
            WHERE r.kind = 'goupil' AND f->>'label' = 'Artist ULAN ID'
              AND r.artist <> '' AND trim(f->>'value') ~ '^[0-9]{6,10}$'
        ) sub
        ORDER BY u_id, length(artist) DESC
        """
    ).fetchall()
    for u_id, artist_name in ulan_rows:
        uri = f"http://vocab.getty.edu/ulan/{u_id}"
        pg.execute(
            """
            INSERT INTO verso_serve.authorities (
                scheme, external_id, entity_class, preferred_label, canonical_uri, release_id, source_uri, rights
            )
            VALUES ('ulan', %s, 'person', %s, %s, 'goupil-source-stated', %s, 'Getty ULAN, ODC-By 1.0 (stated in Getty Goupil stock books)')
            ON CONFLICT (scheme, external_id) DO NOTHING
            """,
            (u_id, artist_name, uri, uri),
        )
        norm = normalize_label(artist_name)
        if norm:
            pg.execute(
                """
                INSERT INTO verso_serve.authority_labels (scheme, external_id, language, label, normalized_label, label_kind)
                VALUES ('ulan', %s, 'en', %s, %s, 'preferred')
                ON CONFLICT (scheme, external_id, language, normalized_label) DO NOTHING
                """,
                (u_id, artist_name, norm),
            )
    stats["ulan_authorities_added"] = len(ulan_rows)
    pg.commit()
    print(f"[coverage] Expanded Getty ULAN authorities from Goupil: +{stats['ulan_authorities_added']:,} ULAN IDs ({time.monotonic()-t2:.1f}s)")
    return stats


# ======================================================================================
# 4. Link Structure Builder (Typed record_links + Safe Cross-Source Work Clustering)
# ======================================================================================

def build_links_and_cluster_works(pg: psycopg.Connection) -> dict[str, int]:
    """Materialize auditable cross-source ``verso_serve.record_links`` and safely cluster
    non-disputed exact cross-source matches into unified multi-record ``verso_serve.works``."""
    t0 = time.monotonic()
    stats = {"record_links": 0, "disputed_links": 0, "joins_added": 0, "works_merged": 0}

    # Identify all record IDs involved in Concord discrepancy findings so disputed pairs NEVER auto-merge!
    disputed_recs: set[str] = {
        r[0]
        for r in pg.execute(
            """
            SELECT DISTINCT fr.record_id
            FROM verso_serve.finding_records fr
            JOIN verso_serve.findings f ON f.id = fr.finding
            WHERE f.check_key = ANY(%s)
            """,
            (list(DISPUTED_CHECKS),),
        ).fetchall()
    }

    link_specs = (
        ("wikidata", "same_wikidata_qid", "exact_authority", 12, "Shared stated Wikidata QID"),
        ("mnr", "same_mnr_number", "exact_wartime_number", 10, "Shared MNR number"),
        ("munich", "same_munich_number", "exact_wartime_number", 10, "Shared Munich CCP number"),
        ("linz", "same_linz_number", "exact_wartime_number", 10, "Shared Sonderauftrag Linz number"),
        ("nk", "same_nk_number", "exact_wartime_number", 10, "Shared Dutch NK number"),
        ("err", "same_err_number", "exact_wartime_number", 10, "Shared ERR / M-Aktion inventory number"),
        ("goering", "same_goering_number", "exact_wartime_number", 10, "Shared Göring RM inventory number"),
    )

    pg.execute("TRUNCATE verso_serve.record_links")
    link_rows: dict[tuple[str, str, str, str], tuple[Any, ...]] = {}
    safe_merge_edges: list[tuple[str, str, str]] = []

    for nkind, link_type, tier, max_bucket, why_prefix in link_specs:
        buckets = pg.execute(
            """
            SELECT n.norm, array_agg(DISTINCT n.record_id ORDER BY n.record_id) AS rids,
                   array_agg(DISTINCT r.kind) AS rkinds
            FROM verso_serve.numbers n
            JOIN verso_serve.records r ON r.id = n.record_id
            WHERE n.kind = %s AND n.norm <> ''
            GROUP BY n.norm
            HAVING count(DISTINCT r.kind) > 1 AND count(DISTINCT n.record_id) BETWEEN 2 AND %s
            """,
            (nkind, max_bucket),
        ).fetchall()

        # Fetch kind per record ID in these buckets
        all_rids = list({rid for _norm, rids, _rk in buckets for rid in rids})
        rec_kind_map: dict[str, str] = {}
        if all_rids:
            for rid, rk in pg.execute("SELECT id, kind FROM verso_serve.records WHERE id = ANY(%s)", (all_rids,)).fetchall():
                rec_kind_map[rid] = rk

        for norm, rids, _rkinds in buckets:
            # Link cross-source pairs (star from canonical primary record to avoid quadratic blowup)
            sorted_rids = sorted(rids, key=lambda x: (PRIMARY_ORDER.get(rec_kind_map.get(x, ""), 99), x))
            anchor = sorted_rids[0]
            for other in sorted_rids[1:]:
                a, b = (anchor, other) if anchor < other else (other, anchor)
                is_disputed = (nkind in ("munich", "linz") and (a in disputed_recs or b in disputed_recs))
                why = f"{why_prefix} {norm}" + (" (flagged discrepancy — kept unmerged)" if is_disputed else "")
                lid = f"lnk:{hashlib.sha256(f'{a}|{b}|{link_type}|{norm}'.encode()).hexdigest()[:20]}"
                key = (a, b, link_type, norm)
                if key not in link_rows:
                    link_rows[key] = (lid, a, b, link_type, nkind, norm, tier, is_disputed, why)
                    if is_disputed:
                        stats["disputed_links"] += 1
                # Safe auto-merge rules: exact non-disputed Wikidata QID, MNR, or Munich/Linz/ERR between object records
                if (
                    not is_disputed
                    and link_type in ("same_wikidata_qid", "same_mnr_number", "same_munich_number", "same_linz_number", "same_err_number")
                    and rec_kind_map.get(a) in MERGEABLE_WORK_KINDS
                    and rec_kind_map.get(b) in MERGEABLE_WORK_KINDS
                ):
                    safe_merge_edges.append((a, b, why))

    with pg.cursor().copy(
        "COPY verso_serve.record_links (id, a, b, link_type, identifier_kind, identifier_value, tier, disputed, why) FROM STDIN"
    ) as cp:
        for row in link_rows.values():
            cp.write_row(row)
    stats["record_links"] = len(link_rows)
    pg.commit()
    print(f"[links] Materialized {stats['record_links']:,} typed cross-source record_links ({stats['disputed_links']:,} marked disputed) in {time.monotonic()-t0:.1f}s")

    # ---- Safe Cross-Source Work Clustering ----
    t1 = time.monotonic()
    uf = _UnionFind()
    # Include existing joins so we strictly enrich rather than break existing clusters
    existing_joins: set[tuple[str, str, str]] = set()
    for a, b, jkind in pg.execute("SELECT a, b, kind FROM verso_serve.joins").fetchall():
        uf.union(a, b)
        existing_joins.add((a, b, jkind))

    new_joins: list[tuple[str, str, str, str]] = []
    for a, b, why in safe_merge_edges:
        uf.union(a, b)
        key = (a, b, "identifier_link")
        if key not in existing_joins:
            existing_joins.add(key)
            new_joins.append((a, b, "identifier_link", why))

    if new_joins:
        with pg.cursor().copy("COPY verso_serve.joins (a, b, kind, why) FROM STDIN") as cp:
            for row in new_joins:
                cp.write_row(row)
    stats["joins_added"] = len(new_joins)
    pg.commit()

    # Build multi-record clusters from Union-Find (bounded <= 12 members per cluster for precision)
    clusters: dict[str, list[str]] = collections.defaultdict(list)
    for node in list(uf.parent.keys()):
        clusters[uf.find(node)].append(node)
    multi_clusters = [sorted(set(members)) for members in clusters.values() if 2 <= len(set(members)) <= 12]

    # Merge existing verso_serve.works rows for each multi-record cluster
    all_cluster_ids = list({rid for members in multi_clusters for rid in members})
    if all_cluster_ids:
        existing_works: dict[str, dict[str, Any]] = {}
        work_cols = """
            SELECT id, is_work, title, artist, artist_note, primary_kind, kind_label,
                   record_ids, source_kinds, place_ids, place_kinds,
                   primary_place_id, primary_place_name, held_now, held_id, held_name,
                   min_year, max_year, has_image, picture_file, has_differs, differs_checks, refs
            FROM verso_serve.works
        """
        fetched_rows: list[Any] = []
        # Fast indexed primary-key lookup in chunks + small scan of existing multi-record works
        for i in range(0, len(all_cluster_ids), 5000):
            fetched_rows.extend(
                pg.execute(work_cols + " WHERE id = ANY(%s)", (all_cluster_ids[i : i + 5000],)).fetchall()
            )
        fetched_rows.extend(
            pg.execute(work_cols + " WHERE array_length(record_ids, 1) > 1").fetchall()
        )
        for row in fetched_rows:
            w = {
                "id": row[0], "is_work": row[1], "title": row[2], "artist": row[3], "artist_note": row[4],
                "primary_kind": row[5], "kind_label": row[6], "record_ids": list(row[7] or [row[0]]),
                "source_kinds": list(row[8] or [row[5]]), "place_ids": list(row[9] or []),
                "place_kinds": list(row[10] or []), "primary_place_id": row[11] or "",
                "primary_place_name": row[12] or "", "held_now": bool(row[13]), "held_id": row[14] or "",
                "held_name": row[15] or "", "min_year": row[16], "max_year": row[17],
                "has_image": bool(row[18]), "picture_file": row[19] or "", "has_differs": bool(row[20]),
                "differs_checks": list(row[21] or []), "refs": row[22] if isinstance(row[22], list) else [],
            }
            existing_works[w["id"]] = w
            for mid in w["record_ids"]:
                existing_works[mid] = w

        to_delete: list[str] = []
        work_updates: list[tuple[Any, ...]] = []
        for members in multi_clusters:
            member_works = list({existing_works[m]["id"]: existing_works[m] for m in members if m in existing_works}.values())
            if len(member_works) < 2:
                continue
            member_works.sort(key=lambda w: (PRIMARY_ORDER.get(w["primary_kind"], 99), w["id"]))
            primary = member_works[0]
            all_rids = sorted({r for w in member_works for r in w["record_ids"]})
            all_skinds = sorted({sk for w in member_works for sk in w["source_kinds"]})
            all_pids = sorted({p for w in member_works for p in w["place_ids"]})
            all_pkinds = sorted({pk for w in member_works for pk in w["place_kinds"]})
            mins = [w["min_year"] for w in member_works if w["min_year"] is not None]
            maxs = [w["max_year"] for w in member_works if w["max_year"] is not None]
            has_img = any(w["has_image"] for w in member_works)
            pic = next((w["picture_file"] for w in member_works if w["picture_file"]), "")
            held_w = next((w for w in member_works if w["held_id"]), None)
            pplace_w = held_w or next((w for w in member_works if w["primary_place_id"]), primary)
            dchecks = sorted({d for w in member_works for d in w["differs_checks"]})
            title = next((w["title"] for w in member_works if w["title"] and w["title"] != w["id"]), primary["title"])
            artist = next((w["artist"] for w in member_works if w["artist"]), primary["artist"])
            refs: list[dict[str, Any]] = []
            seen_r: set[tuple[str, str]] = set()
            for w in member_works:
                for rf in w["refs"]:
                    rk = (str(rf.get("kind", "")), str(rf.get("value", "")))
                    if rk not in seen_r and len(refs) < 4:
                        seen_r.add(rk)
                        refs.append(rf)

            absorbed = [w["id"] for w in member_works[1:] if w["id"] != primary["id"]]
            to_delete.extend(absorbed)
            search_txt = " ".join([
                title, artist, pplace_w["primary_place_name"],
                (held_w["held_name"] if held_w else ""),
                " ".join(all_rids),
                " ".join(str(rf.get("value", "")) for rf in refs),
            ])
            work_updates.append((
                title, artist, all_rids, all_skinds, all_pids, all_pkinds,
                pplace_w["primary_place_id"], pplace_w["primary_place_name"],
                bool(held_w), held_w["held_id"] if held_w else "", held_w["held_name"] if held_w else "",
                min(mins) if mins else None, max(maxs) if maxs else None,
                has_img, pic, bool(dchecks), dchecks,
                json.dumps(refs, ensure_ascii=False), search_txt, primary["id"],
            ))
            stats["works_merged"] += 1

        if work_updates:
            with pg.cursor() as cur:
                for i in range(0, len(work_updates), 2000):
                    cur.executemany(
                        """
                        UPDATE verso_serve.works
                        SET is_work = TRUE, title = %s, artist = %s,
                            record_ids = %s, source_kinds = %s,
                            place_ids = %s, place_kinds = %s,
                            primary_place_id = %s, primary_place_name = %s,
                            held_now = %s, held_id = %s, held_name = %s,
                            min_year = %s, max_year = %s,
                            has_image = %s, picture_file = %s,
                            has_differs = %s, differs_checks = %s,
                            refs = %s::jsonb,
                            search_vec = to_tsvector('simple', %s)
                        WHERE id = %s
                        """,
                        work_updates[i : i + 2000],
                    )

        if to_delete:
            for i in range(0, len(to_delete), 2000):
                pg.execute("DELETE FROM verso_serve.works WHERE id = ANY(%s)", (to_delete[i : i + 2000],))

    pg.commit()
    print(f"[links] Safely clustered {stats['works_merged']:,} cross-source multi-record works ({len(to_delete) if all_cluster_ids else 0:,} absorbed) in {time.monotonic()-t1:.1f}s")
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="Enrich Verso KB: ingest open sources, backfill coverage, and build typed links.")
    parser.add_argument("--dsn", required=True, help="PostgreSQL DSN")
    parser.add_argument("--raw-root", type=Path, help="Path to raw provenance records directory (e.g. /srv/almagest/raw/provenance/records)")
    parser.add_argument("--all", action="store_true", help="Run source ingest + coverage backfill + typed links + actor network + cache refresh")
    parser.add_argument("--ingest-sources", action="store_true", help="Ingest Knoedler, Belgium, AGORHA, MKG Hamburg")
    parser.add_argument("--backfill-coverage", action="store_true", help="Backfill ERR stops, open-museum stops, Goupil ULAN authorities, numbers")
    parser.add_argument("--build-links", action="store_true", help="Materialize record_links and safely cluster cross-source works")
    parser.add_argument("--rebuild-actors", action="store_true", help="Rebuild actor network & refresh config_cache")
    args = parser.parse_args()

    t0 = time.monotonic()
    with psycopg.connect(args.dsn, autocommit=False) as pg:
        pg.execute(SCHEMA_SQL.read_text(encoding="utf-8"))
        pg.commit()

        if (args.all or args.ingest_sources) and args.raw_root:
            kn = args.raw_root / "getty_knoedler" / "knoedler.csv"
            if kn.is_file():
                ingest_knoedler(pg, kn)
            be = args.raw_root / "belgium_lootedart"
            if (be / "work").is_dir():
                ingest_belgium(pg, be)
            ag = args.raw_root / "agorha_market"
            if (ag / "exports").is_dir():
                ingest_agorha(pg, ag)
            mkg = args.raw_root / "mkg_hamburg"
            if mkg.is_dir():
                ingest_mkg(pg, mkg)

        if args.all or args.backfill_coverage:
            backfill_coverage(pg)

        if args.all or args.build_links:
            build_links_and_cluster_works(pg)

        _refresh_config_cache(pg)
        pg.commit()

    if args.all or args.rebuild_actors:
        build_actor_network_and_seed(args.dsn)
        with psycopg.connect(args.dsn, autocommit=False) as pg:
            _refresh_config_cache(pg)
            pg.commit()
            pg.autocommit = True
            pg.execute("ANALYZE verso_serve.records, verso_serve.numbers, verso_serve.stops, verso_serve.works, verso_serve.joins, verso_serve.record_links, verso_serve.authorities")

    print(f"[enrich-kb] ALL DONE in {time.monotonic()-t0:.1f}s")


if __name__ == "__main__":
    main()
