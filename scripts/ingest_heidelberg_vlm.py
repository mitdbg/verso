#!/usr/bin/env python3
"""Ingest Heidelberg 1933-1945 German forced-liquidation auction catalogue lots
extracted via Qwen2.5-VL-7B + Verso Archival LoRA into PostgreSQL ``verso_serve``.

Each extracted lot becomes:
- an idempotent ``sale_lot:heidelberg:<sale_id>:<lot_no>`` row in ``verso_serve.records``
  with full source attribution, Heidelberg IIIF page scan URL, and ``OCR adapter`` field
  (automatically enrolling it in Triage -> OCR Verification),
- a searchable row in ``verso_serve.works`` with BM25, trigram, and tsvector indexing,
- source-attributed ``actors``, ``claim_evidence``, ``event_claims``, and ``event_parties``
  for the German forced-liquidation auction houses and liquidating firms (e.g. Paul Graupe,
  Hans W. Lange, Math. Lempertz, Galerie van Diemen & Co., Altkunst Antiquitäten, Dr. Otto Burchard),
- unmerged ``candidate_match`` rows in ``verso_serve.record_links`` (tier ``candidate_review``)
  linking matching artist-surname + distinctive title-token lots against Munich CCP, ERR,
  MNR, and museum records for side-by-side human review (zero auto-merges, zero raw scores).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

import psycopg

SALE_META: dict[str, dict[str, Any]] = {
    "graupe1935_01_25": {
        "house": "Paul Graupe, Berlin",
        "house_actor_id": "actor:heidelberg:paul-graupe",
        "house_label": "Paul Graupe (Berlin)",
        "liquidated_firms": [
            ("actor:heidelberg:galerie-van-diemen", "Galerie van Diemen & Co. GmbH (in Liquidation)"),
            ("actor:heidelberg:altkunst-antiquitaeten", "Altkunst Antiquitäten GmbH (in Liquidation)"),
            ("actor:heidelberg:dr-otto-burchard", "Dr. Otto Burchard & Co. GmbH (in Liquidation)"),
        ],
        "duress": "reported",
        "date": "1935-01-25",
        "year": 1935,
        "city": "Berlin",
        "place_id": "place:berlin",
    },
    "graupe1935_03_23": {
        "house": "Paul Graupe, Berlin",
        "house_actor_id": "actor:heidelberg:paul-graupe",
        "house_label": "Paul Graupe (Berlin)",
        "liquidated_firms": [],
        "duress": "unstated",
        "date": "1935-03-23",
        "year": 1935,
        "city": "Berlin",
        "place_id": "place:berlin",
    },
    "graupe1935_05_27": {
        "house": "Paul Graupe, Berlin",
        "house_actor_id": "actor:heidelberg:paul-graupe",
        "house_label": "Paul Graupe (Berlin)",
        "liquidated_firms": [],
        "duress": "unstated",
        "date": "1935-05-27",
        "year": 1935,
        "city": "Berlin",
        "place_id": "place:berlin",
    },
    "lange1938_11_18": {
        "house": "Hans W. Lange, Berlin",
        "house_actor_id": "actor:heidelberg:hans-w-lange",
        "house_label": "Hans W. Lange (Berlin)",
        "liquidated_firms": [],
        "duress": "unstated",
        "date": "1938-11-18",
        "year": 1938,
        "city": "Berlin",
        "place_id": "place:berlin",
    },
    "lange1940_04_12": {
        "house": "Hans W. Lange, Berlin",
        "house_actor_id": "actor:heidelberg:hans-w-lange",
        "house_label": "Hans W. Lange (Berlin)",
        "liquidated_firms": [],
        "duress": "unstated",
        "date": "1940-04-12",
        "year": 1940,
        "city": "Berlin",
        "place_id": "place:berlin",
    },
    "lange1940_12_03": {
        "house": "Hans W. Lange, Berlin",
        "house_actor_id": "actor:heidelberg:hans-w-lange",
        "house_label": "Hans W. Lange (Berlin)",
        "liquidated_firms": [],
        "duress": "unstated",
        "date": "1940-12-03",
        "year": 1940,
        "city": "Berlin",
        "place_id": "place:berlin",
    },
    "lange1941_03_12": {
        "house": "Hans W. Lange, Berlin",
        "house_actor_id": "actor:heidelberg:hans-w-lange",
        "house_label": "Hans W. Lange (Berlin)",
        "liquidated_firms": [],
        "duress": "unstated",
        "date": "1941-03-12",
        "year": 1941,
        "city": "Berlin",
        "place_id": "place:berlin",
    },
    "lange1942_04_07": {
        "house": "Hans W. Lange, Berlin",
        "house_actor_id": "actor:heidelberg:hans-w-lange",
        "house_label": "Hans W. Lange (Berlin)",
        "liquidated_firms": [],
        "duress": "unstated",
        "date": "1942-04-07",
        "year": 1942,
        "city": "Berlin",
        "place_id": "place:berlin",
    },
    "lange1942_05_12": {
        "house": "Hans W. Lange, Berlin",
        "house_actor_id": "actor:heidelberg:hans-w-lange",
        "house_label": "Hans W. Lange (Berlin)",
        "liquidated_firms": [],
        "duress": "unstated",
        "date": "1942-05-12",
        "year": 1942,
        "city": "Berlin",
        "place_id": "place:berlin",
    },
    "lempertz1940_05_24": {
        "house": "Math. Lempertz, Köln",
        "house_actor_id": "actor:heidelberg:math-lempertz",
        "house_label": "Kunsthaus Math. Lempertz (Köln)",
        "liquidated_firms": [],
        "duress": "unstated",
        "date": "1940-05-24",
        "year": 1940,
        "city": "Cologne",
        "place_id": "place:cologne",
    },
    "lempertz1940_11_26": {
        "house": "Math. Lempertz, Köln",
        "house_actor_id": "actor:heidelberg:math-lempertz",
        "house_label": "Kunsthaus Math. Lempertz (Köln)",
        "liquidated_firms": [],
        "duress": "unstated",
        "date": "1940-11-26",
        "year": 1940,
        "city": "Cologne",
        "place_id": "place:cologne",
    },
    "lempertz1941_05_07": {
        "house": "Math. Lempertz, Köln",
        "house_actor_id": "actor:heidelberg:math-lempertz",
        "house_label": "Kunsthaus Math. Lempertz (Köln)",
        "liquidated_firms": [],
        "duress": "unstated",
        "date": "1941-05-07",
        "year": 1941,
        "city": "Cologne",
        "place_id": "place:cologne",
    },
}

STOPWORDS = frozenset({
    "the", "and", "with", "from", "for", "of", "in", "on", "at", "to", "a", "an", "by", "or",
    "der", "die", "das", "und", "mit", "von", "zu", "im", "am", "ein", "eine", "einer", "eines",
    "des", "dem", "den", "auf", "aus", "vor", "nach", "ueber", "uber", "unter", "bei", "zum", "zur",
    "le", "la", "les", "du", "de", "et", "un", "une", "au", "aux", "dans", "sur", "par", "avec",
    "portrait", "study", "sketch", "painting", "untitled", "unknown", "anonymous", "school", "manner",
    "circle", "follower", "after", "style", "workshop", "bildnis", "landschaft", "stilleben", "landscape",
    "holz", "leinwand", "goldrahmen", "rahmen", "tafel", "links", "rechts", "vordergrund", "hintergrund",
    "mannes", "frau", "herren", "dame", "kind", "meister", "schule", "art", "werk", "bild", "gemalde",
})


def _fold(text: str) -> str:
    nfd = unicodedata.normalize("NFKD", text or "")
    plain = "".join(ch for ch in nfd if not unicodedata.combining(ch)).lower()
    return re.sub(r"[^a-z0-9]+", " ", plain).strip()


def _surname(artist: str) -> str:
    cleaned = re.sub(r"\b(?:um|bis|nach|vor|tatig|tätig|schule|art|werkstatt|meister|monogrammist)\b.*", "", artist or "", flags=re.I)
    cleaned = re.sub(r"\d{3,4}.*", "", cleaned)
    cleaned = re.sub(r"\([^)]*\)", " ", cleaned)
    if "," in cleaned:
        parts = [p for p in _fold(cleaned.split(",")[0]).split() if len(p) >= 3 and p not in STOPWORDS]
        return parts[-1] if parts else ""
    parts = [p for p in _fold(cleaned).split() if len(p) >= 4 and p not in STOPWORDS]
    # Usually first 2-3 words are artist name before city (e.g. "Osias Beert Amsterdam" -> "beert")
    if len(parts) >= 2:
        return parts[1]
    return parts[0] if parts else ""


def _title_tokens(title: str) -> set[str]:
    # Take the first sentence (actual title before long visual description)
    head = (title or "").split(".")[0][:120]
    return {t for t in _fold(head).split() if len(t) >= 4 and t not in STOPWORDS and not t.isdigit()}


def _infer_sale_meta(sale_id: str, sale_title: str) -> dict[str, Any]:
    if sale_id in SALE_META:
        return SALE_META[sale_id]
    ym = re.search(r"(19[34]\d)", sale_id) or re.search(r"(19[34]\d)", sale_title)
    yr = int(ym.group(1)) if ym else 1938
    return {
        "house": sale_id,
        "house_actor_id": f"actor:heidelberg:{re.sub(r'[^a-z0-9]+', '-', sale_id.lower()).strip('-')}",
        "house_label": sale_id,
        "liquidated_firms": [],
        "duress": "unstated",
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
        lots = row.get("lots") if isinstance(row.get("lots"), list) else (parsed.get("lots") if isinstance(parsed, dict) else [])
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
                "sale_id": sale_id,
                "sale_title": sale_title,
                "lot_no": lot_no,
                "page_label": page_label,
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
                "meta": meta,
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
    ap.add_argument("--skip-links", action="store_true")
    args = ap.parse_args()

    lots = load_lots(args.jsonl)
    print(f"Parsed {len(lots)} unique Heidelberg 1933-1945 auction lots from {args.jsonl}")
    if args.dry_run or not lots:
        return 0
    if not args.dsn:
        print("ERROR: VERSO_PG_DSN not set", file=sys.stderr)
        return 2

    actors_upserted: set[str] = set()
    claims_upserted = 0
    cand_links_upserted = 0

    with psycopg.connect(args.dsn) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id, name, kind FROM verso_serve.places WHERE id = ANY(%s)", (["place:berlin", "place:cologne"],))
            known_places = {r[0]: (r[1], r[2]) for r in cur.fetchall()}

            for it in lots:
                meta = it["meta"]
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

                # Promote auction house + liquidated firms into actors & event_claims
                house_aid = meta["house_actor_id"]
                house_lbl = meta["house_label"]
                for aid, albl in [(house_aid, house_lbl), *meta.get("liquidated_firms", [])]:
                    if aid not in actors_upserted:
                        cur.execute(
                            """
                            INSERT INTO verso_serve.actors (id, label, entity_kind)
                            VALUES (%s, %s, 'organization')
                            ON CONFLICT (id) DO UPDATE SET label = EXCLUDED.label
                            """,
                            (aid, albl),
                        )
                        actors_upserted.add(aid)

                reading = f"{meta['house']} ({meta['date']}), lot {it['lot_no']}: {it['artist']} — {it['title']}"[:600]
                r_sha = hashlib.sha256(reading.encode("utf-8")).hexdigest()
                ev_id = f"evid:heidelberg:{it['sale_id']}:{it['lot_no']}"
                ec_id = f"evclaim:heidelberg:{it['sale_id']}:{it['lot_no']}"
                cur.execute(
                    """
                    INSERT INTO verso_serve.claim_evidence
                        (id, record_id, source_family, source_revision, locator, reader, reading, reading_sha256, graph_public, public_excerpt)
                    VALUES (%s, %s, 'sale_lot', 'heidelberg_v2', %s, 'qwen25-vl-7b-lora:v2', %s, %s, TRUE, %s)
                    ON CONFLICT (id) DO UPDATE SET reading = EXCLUDED.reading, public_excerpt = EXCLUDED.public_excerpt
                    """,
                    (ev_id, it["id"], f"p.{it['page_label']} lot {it['lot_no']}", reading, r_sha, reading[:280]),
                )
                cur.execute(
                    """
                    INSERT INTO verso_serve.event_claims
                        (id, evidence_id, kind, stance, duress, attributed_to, date_words, y0, y1, source_order)
                    VALUES (%s, %s, 'consignment', 'stated', %s, %s, %s, %s, %s, 1)
                    ON CONFLICT (id) DO UPDATE SET duress = EXCLUDED.duress, date_words = EXCLUDED.date_words
                    """,
                    (ec_id, ev_id, meta.get("duress", "unstated"), "UB Heidelberg German Sales 1930–1945", meta["date"], it["year"], it["year"]),
                )
                claims_upserted += 1

                cur.execute(
                    """
                    INSERT INTO verso_serve.event_parties
                        (id, event_id, actor_id, role, written, stance, evidence_id)
                    VALUES (%s, %s, %s, 'intermediary', %s, 'stated', %s)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (f"ep:heidelberg:{it['sale_id']}:{it['lot_no']}:house", ec_id, house_aid, meta["house"], ev_id),
                )
                for f_idx, (f_aid, f_lbl) in enumerate(meta.get("liquidated_firms", [])):
                    cur.execute(
                        """
                        INSERT INTO verso_serve.event_parties
                            (id, event_id, actor_id, role, written, stance, evidence_id)
                        VALUES (%s, %s, %s, 'seller', %s, 'stated', %s)
                        ON CONFLICT (id) DO NOTHING
                        """,
                        (f"ep:heidelberg:{it['sale_id']}:{it['lot_no']}:firm{f_idx}", ec_id, f_aid, f_lbl, ev_id),
                    )

            # Cross-archive candidate matching (strictly unmerged candidate_match leads!)
            if not args.skip_links:
                TARGET_KINDS = ("card", "notice", "err_card", "museum", "wikidata", "cleveland_open", "aic_open", "met_open", "nga_open")
                for it in lots:
                    sn = _surname(it["artist"])
                    ttoks = _title_tokens(it["title"])
                    if len(sn) < 4 or not ttoks:
                        continue
                    top_toks = sorted(ttoks, key=len, reverse=True)[:2]
                    tsq = " & ".join([sn, *top_toks])
                    cur.execute(
                        """
                        SELECT id, kind, title, artist
                        FROM verso_serve.records
                        WHERE kind = ANY(%s)
                          AND search_vec @@ to_tsquery('simple', %s)
                        LIMIT 8
                        """,
                        (list(TARGET_KINDS), tsq),
                    )
                    for cid, ckind, ctitle, cartist in cur.fetchall():
                        if sn not in _fold(cartist):
                            continue
                        overlap = ttoks & _title_tokens(ctitle)
                        if not overlap:
                            continue
                        a_id, b_id = sorted([it["id"], cid])
                        link_id = f"cand:heidelberg:{hashlib.sha1(f'{a_id}|{b_id}'.encode()).hexdigest()[:16]}"
                        why = (
                            f"Cross-archive candidate lead ({it['meta']['house']} {it['year']} lot {it['lot_no']} <-> {ckind}): "
                            f"matching artist ({sn.title()}) and title terms ({', '.join(sorted(overlap)[:4])}) — awaiting human review"
                        )
                        cur.execute(
                            """
                            INSERT INTO verso_serve.record_links
                                (id, a, b, link_type, identifier_kind, identifier_value, tier, disputed, why)
                            VALUES (%s, %s, %s, 'candidate_match', 'artist_title', %s, 'candidate_review', FALSE, %s)
                            ON CONFLICT (a, b, link_type, identifier_value) DO NOTHING
                            """,
                            (link_id, a_id, b_id, f"{sn}:{'+'.join(sorted(overlap)[:2])}", why),
                        )
                        if cur.rowcount:
                            cand_links_upserted += 1

        conn.commit()
    print(
        f"Upserted {len(lots)} Heidelberg lots, {len(actors_upserted)} actors, "
        f"{claims_upserted} event claims, and {cand_links_upserted} new unmerged cross-archive candidate leads."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
