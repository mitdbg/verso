#!/usr/bin/env python3
"""Ingest Heidelberg 1933-1945 German forced-liquidation auction catalogue lots
extracted via Qwen2.5-VL-7B + Verso Archival LoRA into PostgreSQL ``verso_serve``.

Each extracted lot becomes:
- an idempotent ``sale_lot:heidelberg:<sale_id>:<lot_no>`` row in ``verso_serve.records``
  with full source attribution, Heidelberg IIIF page scan URL, and ``OCR adapter`` field
  (automatically enrolling it in Triage -> OCR Verification), and
- a searchable row in ``verso_serve.works`` with BM25, trigram, and tsvector indexing.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

import psycopg

SALE_META: dict[str, dict[str, Any]] = {
    "graupe1935_01_25": {
        "house": "Paul Graupe, Berlin",
        "date": "1935-01-25",
        "year": 1935,
        "city": "Berlin",
        "place_id": "place:berlin",
    },
    "graupe1935_03_23": {
        "house": "Paul Graupe, Berlin",
        "date": "1935-03-23",
        "year": 1935,
        "city": "Berlin",
        "place_id": "place:berlin",
    },
    "lange1938_11_18": {
        "house": "Hans W. Lange, Berlin",
        "date": "1938-11-18",
        "year": 1938,
        "city": "Berlin",
        "place_id": "place:berlin",
    },
    "lange1940_04_12": {
        "house": "Hans W. Lange, Berlin",
        "date": "1940-04-12",
        "year": 1940,
        "city": "Berlin",
        "place_id": "place:berlin",
    },
    "lange1942_04_07": {
        "house": "Hans W. Lange, Berlin",
        "date": "1942-04-07",
        "year": 1942,
        "city": "Berlin",
        "place_id": "place:berlin",
    },
    "lempertz1940_05_24": {
        "house": "Math. Lempertz, Köln",
        "date": "1940-05-24",
        "year": 1940,
        "city": "Cologne",
        "place_id": "place:cologne",
    },
}


def _infer_sale_meta(sale_id: str, sale_title: str) -> dict[str, Any]:
    if sale_id in SALE_META:
        return SALE_META[sale_id]
    ym = re.search(r"(19[34]\d)", sale_id) or re.search(r"(19[34]\d)", sale_title)
    yr = int(ym.group(1)) if ym else 1938
    return {
        "house": sale_id,
        "date": f"{yr}",
        "year": yr,
        "city": "Germany",
        "place_id": "",
    }


def _clean(v: Any) -> str:
    return re.sub(r"\s+", " ", str(v or "")).strip()


def load_lots(jsonl_path: Path) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for line in jsonl_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        row = json.loads(line)
        sale_id = _clean(row.get("sale_id"))
        sale_title = _clean(row.get("sale_title"))
        page_label = _clean(row.get("page_label") or row.get("page_idx"))
        img_url = _clean(row.get("image_url"))
        parsed = row.get("parsed") or {}
        lots = parsed.get("lots") if isinstance(parsed, dict) else []
        if not isinstance(lots, list):
            continue
        meta = _infer_sale_meta(sale_id, sale_title)
        for idx, lot in enumerate(lots):
            if not isinstance(lot, dict):
                continue
            raw_no = _clean(lot.get("lot_no"))
            lot_no = re.sub(r"[^A-Za-z0-9._-]+", "", raw_no) or f"p{page_label}_{idx+1}"
            title = _clean(lot.get("title"))
            artist = _clean(lot.get("artist"))
            if not title and not artist:
                continue
            rid = f"sale_lot:heidelberg:{sale_id}:{lot_no}"
            if rid in seen:
                continue
            medium = _clean(lot.get("medium"))
            dims = _clean(lot.get("dimensions"))
            prov = _clean(lot.get("provenance"))
            consignor = _clean(lot.get("consignor"))
            cat_url = f"https://digi.ub.uni-heidelberg.de/diglit/{sale_id}"

            source = {
                "name": "Universitätsbibliothek Heidelberg, German Sales 1930–1945 (VLM-OCR)",
                "ref": f"{sale_id}, lot {lot_no} (p. {page_label})",
                "url": cat_url,
                "credit": (
                    "Digitized auction catalogue via Universitätsbibliothek Heidelberg (German Sales 1930–1945). "
                    "Structured lot fields transcribed by Qwen2.5-VL-7B + Verso Archival LoRA; awaiting human verification."
                ),
            }
            fields = [
                {"label": "Auction house", "value": meta["house"]},
                {"label": "Catalogue", "value": sale_title or sale_id},
                {"label": "Sale date", "value": meta["date"]},
                {"label": "Lot number", "value": raw_no or lot_no},
                {"label": "Catalogue page", "value": page_label},
            ]
            if artist:
                fields.append({"label": "Artist as written", "value": artist})
            if title:
                fields.append({"label": "Title / description (OCR)", "value": title})
            if medium:
                fields.append({"label": "Medium / framing (OCR)", "value": medium})
            if dims:
                fields.append({"label": "Dimensions (OCR)", "value": dims})
            if prov:
                fields.append({"label": "Provenance / notes (OCR)", "value": prov})
            if consignor:
                fields.append({"label": "Consignor / attribution (OCR)", "value": consignor})
            fields.append({"label": "OCR adapter", "value": "Qwen2.5-VL-7B + Verso Archival LoRA (heidelberg_v2)"})
            fields.append({"label": "Source", "value": source["credit"]})

            images = []
            if img_url:
                images.append({
                    "url": img_url,
                    "caption": f"{meta['house']} ({meta['date']}), p. {page_label}, lot {lot_no}",
                    "rights": "UB Heidelberg German Sales 1930–1945 (IIIF)",
                    "source": "Heidelberg UB",
                })

            short_title = title if len(title) <= 220 else (title[:217].rstrip() + "…")
            if not short_title:
                short_title = f"Lot {lot_no} ({sale_id})"

            body = {
                "id": rid,
                "kind": "sale_lot",
                "kind_label": "Auction lot, 1930 to 1945",
                "unit": sale_id,
                "title": short_title,
                "artist": artist,
                "size": [dims] if dims else [],
                "chain": None,
                "checks": [],
                "fields": fields,
                "images": images,
                "source": source,
                "compare": {
                    "date": [meta["date"]],
                    "title": [short_title],
                    "artist": [artist] if artist else [],
                },
                "numbers": [{"kind": "sale_lot", "verbatim": f"{sale_id} lot {lot_no}", "how": "ocr"}],
                "reading": [{"label": "Provenance / catalogue text", "text": prov}] if prov else [],
                "image_note": None,
            }
            search_text = " ".join(x for x in [short_title, artist, medium, dims, prov, consignor, sale_title, meta["house"], lot_no] if x)
            seen[rid] = {
                "id": rid,
                "kind": "sale_lot",
                "kind_label": "Auction lot, 1930 to 1945",
                "title": short_title,
                "artist": artist,
                "source": source,
                "body": body,
                "search_text": search_text,
                "provenance_text": prov,
                "actors_text": " ".join(x for x in [artist, consignor, meta["house"]] if x),
                "numbers_text": f"{sale_id} {lot_no}",
                "year": meta["year"],
                "city": meta["city"],
                "place_id": meta["place_id"],
                "refs": [{"label": "Heidelberg sale", "value": f"{sale_id} · lot {lot_no}"}],
            }
    return list(seen.values())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("jsonl", type=Path)
    ap.add_argument("--dsn", default=os.environ.get("VERSO_PG_DSN", ""))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    lots = load_lots(args.jsonl)
    print(f"Parsed {len(lots)} unique Heidelberg 1933-1945 auction lots from {args.jsonl}")
    if args.dry_run or not lots:
        return 0
    if not args.dsn:
        print("ERROR: VERSO_PG_DSN not set", file=sys.stderr)
        return 2

    with psycopg.connect(args.dsn) as conn:
        with conn.cursor() as cur:
            # Resolve valid place IDs in verso_serve.places so we never insert dangling place refs
            cur.execute("SELECT id, name, kind FROM verso_serve.places WHERE id = ANY(%s)", (["place:berlin", "place:cologne"],))
            known_places = {r[0]: (r[1], r[2]) for r in cur.fetchall()}

            for it in lots:
                p_id = it["place_id"] if it["place_id"] in known_places else ""
                p_name, p_kind = known_places[p_id] if p_id else ("", "")
                place_ids = [p_id] if p_id else []
                place_kinds = [p_kind] if p_kind else []

                cur.execute(
                    """
                    INSERT INTO verso_serve.records
                        (id, kind, kind_label, title, artist, source, thumb, has_image, picture_file, body, search_vec, search_snippet)
                    VALUES
                        (%s, %s, %s, %s, %s, %s::jsonb, NULL, FALSE, '', %s::jsonb,
                         to_tsvector('simple', %s), left(%s, 500))
                    ON CONFLICT (id) DO UPDATE SET
                        title = EXCLUDED.title,
                        artist = EXCLUDED.artist,
                        source = EXCLUDED.source,
                        body = EXCLUDED.body,
                        search_vec = EXCLUDED.search_vec,
                        search_snippet = EXCLUDED.search_snippet
                    """,
                    (
                        it["id"],
                        it["kind"],
                        it["kind_label"],
                        it["title"],
                        it["artist"],
                        json.dumps(it["source"]),
                        json.dumps(it["body"]),
                        it["search_text"],
                        it["search_text"],
                    ),
                )
                cur.execute(
                    """
                    INSERT INTO verso_serve.works
                        (id, is_work, title, artist, artist_note, primary_kind, kind_label,
                         record_ids, source_kinds, place_ids, place_kinds, primary_place_id, primary_place_name,
                         held_now, held_id, held_name, min_year, max_year, has_image, picture_file,
                         has_differs, differs_checks, refs, search_vec, search_text, search_numbers, search_actors, search_provenance)
                    VALUES
                        (%s, FALSE, %s, %s, '', 'sale_lot', %s,
                         ARRAY[%s]::text[], ARRAY['sale_lot']::text[], %s::text[], %s::text[], %s, %s,
                         FALSE, '', '', %s, %s, FALSE, '',
                         FALSE, '{}'::text[], %s::jsonb, to_tsvector('simple', %s), %s, %s, %s, %s)
                    ON CONFLICT (id) DO UPDATE SET
                        title = EXCLUDED.title,
                        artist = EXCLUDED.artist,
                        min_year = EXCLUDED.min_year,
                        max_year = EXCLUDED.max_year,
                        refs = EXCLUDED.refs,
                        search_vec = EXCLUDED.search_vec,
                        search_text = EXCLUDED.search_text,
                        search_numbers = EXCLUDED.search_numbers,
                        search_actors = EXCLUDED.search_actors,
                        search_provenance = EXCLUDED.search_provenance
                    """,
                    (
                        it["id"],
                        it["title"],
                        it["artist"],
                        it["kind_label"],
                        it["id"],
                        place_ids,
                        place_kinds,
                        p_id,
                        p_name,
                        it["year"],
                        it["year"],
                        json.dumps(it["refs"]),
                        it["search_text"],
                        it["search_text"],
                        it["numbers_text"],
                        it["actors_text"],
                        it["provenance_text"],
                    ),
                )
        conn.commit()
    print(f"Upserted {len(lots)} Heidelberg VLM-OCR auction lots into verso_serve.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
