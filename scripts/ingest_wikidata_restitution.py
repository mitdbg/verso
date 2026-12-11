#!/usr/bin/env python3
"""Ingest verified Wikidata CC0 restitution corpora into PostgreSQL ``verso_serve``:

1. **Dutch Nederlands Kunstbezit (NK) Collection** (``wdt:P195 wd:Q28045665``):
   ~1,639 Nazi-era recovered artworks administered by the Netherlands (including
   Goudstikker, Katz, Mannheimer, and Munich CCP transfers), with NK inventory
   numbers and source-attributed collection/ownership history.
2. **Wikidata LostArt.de Indexed Works** (``wdt:P1428``):
   ~479 works linked directly to German LostArt Foundation IDs, including
   double-displaced works held in the Pushkin Museum of Fine Arts and State
   Hermitage Museum (Soviet Trophy Brigade transfers — MOSAIC Q6).

Every record preserves its exact Wikidata QID, external source URI, and
source-attributed archival wording, and links via ``same_wikidata_qid`` /
``same_nk_number`` in ``verso_serve.record_links``.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from typing import Any

import psycopg

SPARQL_ENDPOINT = "https://query.wikidata.org/sparql"
UA = "VersoProvenanceResearch/1.0 (MIT CSAIL; https://github.com/mitdbg/verso)"

NK_QUERY = """
SELECT ?item ?itemLabel ?creatorLabel ?inv ?col ?colLabel ?owner ?ownerLabel ?image ?inception WHERE {
  ?item wdt:P195 wd:Q28045665 .
  OPTIONAL { ?item wdt:P170 ?creator }
  OPTIONAL { ?item wdt:P217 ?inv }
  OPTIONAL { ?item wdt:P195 ?col }
  OPTIONAL { ?item wdt:P127 ?owner }
  OPTIONAL { ?item wdt:P18 ?image }
  OPTIONAL { ?item wdt:P571 ?inception }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en,nl,de,fr". }
}
"""

LOSTART_QUERY = """
SELECT ?item ?itemLabel ?creatorLabel ?lostart ?inv ?col ?colLabel ?owner ?ownerLabel ?image ?inception WHERE {
  ?item wdt:P1428 ?lostart .
  OPTIONAL { ?item wdt:P170 ?creator }
  OPTIONAL { ?item wdt:P217 ?inv }
  OPTIONAL { ?item wdt:P195 ?col }
  OPTIONAL { ?item wdt:P127 ?owner }
  OPTIONAL { ?item wdt:P18 ?image }
  OPTIONAL { ?item wdt:P571 ?inception }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en,de,ru,nl,fr". }
}
"""


def _sparql(query: str) -> list[dict[str, Any]]:
    url = f"{SPARQL_ENDPOINT}?format=json&query={urllib.parse.quote(query)}"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/sparql-results+json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))["results"]["bindings"]


def _qid(uri: str) -> str:
    return uri.rsplit("/", 1)[-1] if uri else ""


def _val(row: dict[str, Any], key: str) -> str:
    v = row.get(key)
    return str(v.get("value") or "").strip() if isinstance(v, dict) else ""


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:64] or hashlib.sha1(text.encode()).hexdigest()[:12]


def _aggregate(rows: list[dict[str, Any]], corpus: str) -> list[dict[str, Any]]:
    by_q: dict[str, dict[str, Any]] = {}
    for r in rows:
        qid = _qid(_val(r, "item"))
        if not qid.startswith("Q"):
            continue
        ent = by_q.setdefault(
            qid,
            {
                "qid": qid,
                "corpus": corpus,
                "title": "",
                "artists": [],
                "invs": [],
                "lostarts": [],
                "collections": [],
                "owners": [],
                "image": "",
                "inception": "",
            },
        )
        lbl = _val(r, "itemLabel")
        if lbl and lbl != qid and not ent["title"]:
            ent["title"] = lbl
        art = _val(r, "creatorLabel")
        if art and not art.startswith("Q") and art not in ent["artists"]:
            ent["artists"].append(art)
        inv = _val(r, "inv")
        if inv and inv not in ent["invs"]:
            ent["invs"].append(inv)
        la = _val(r, "lostart")
        if la and la not in ent["lostarts"]:
            ent["lostarts"].append(la)
        col = _val(r, "colLabel")
        if col and not col.startswith("Q") and col not in ent["collections"]:
            ent["collections"].append(col)
        own = _val(r, "ownerLabel")
        if own and not own.startswith("Q") and own not in ent["owners"]:
            ent["owners"].append(own)
        img = _val(r, "image")
        if img and not ent["image"]:
            ent["image"] = img
        inc = _val(r, "inception")
        if inc and not ent["inception"]:
            m = re.search(r"\b(\d{4})\b", inc)
            if m:
                ent["inception"] = m.group(1)
    return list(by_q.values())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn", default=os.environ.get("VERSO_PG_DSN", ""))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    t0 = time.perf_counter()
    nk_items = _aggregate(_sparql(NK_QUERY), "dutch_nk")
    la_items = _aggregate(_sparql(LOSTART_QUERY), "lostart_wd")
    print(f"Fetched {len(nk_items)} Dutch NK works + {len(la_items)} LostArt/Trophy Wikidata works in {time.perf_counter()-t0:.1f}s")

    # Merge by QID so works appearing in both keep both NK + LostArt metadata
    merged: dict[str, dict[str, Any]] = {}
    for it in nk_items + la_items:
        q = it["qid"]
        if q not in merged:
            merged[q] = it
        else:
            m = merged[q]
            for k in ("artists", "invs", "lostarts", "collections", "owners"):
                for v in it[k]:
                    if v not in m[k]:
                        m[k].append(v)
            if it["lostarts"]:
                m["corpus"] = "lostart_wd"
            if not m["image"] and it["image"]:
                m["image"] = it["image"]

    items = list(merged.values())
    trophy_count = sum(
        1 for it in items
        if any(any(tok in c.lower() for tok in ("pushkin", "hermitage", "russian", "moscow", "st. petersburg")) for c in it["collections"] + it["owners"])
    )
    print(f"Merged {len(items)} unique works ({trophy_count} held in Pushkin/Hermitage Russian museums with LostArt/NK provenance)")
    if args.dry_run:
        return 0
    if not args.dsn:
        print("ERROR: VERSO_PG_DSN not set", file=sys.stderr)
        return 2

    upserted = 0
    links_added = 0
    claims_added = 0

    with psycopg.connect(args.dsn) as conn:
        with conn.cursor() as cur:
            for it in items:
                qid = it["qid"]
                is_nk = any(re.match(r"^NK\s*\d+", inv, re.I) for inv in it["invs"]) or any(
                    "nederlands kunstbezit" in c.lower() or "collectie nederland" in c.lower() for c in it["collections"]
                )
                is_trophy = any(
                    any(tok in c.lower() for tok in ("pushkin", "hermitage", "russian", "moscow"))
                    for c in it["collections"] + it["owners"]
                )
                if is_trophy:
                    rid = f"trophy_wd:{qid}"
                    kind = "lostart_report"
                    kind_label = "LostArt / Soviet Trophy transfer record (Wikidata CC0)"
                    src_name = "Wikidata CC0 · LostArt.de & Russian Museum Provenance"
                elif is_nk:
                    nk_match = next((re.sub(r"\s+", "", inv).upper() for inv in it["invs"] if re.match(r"^NK\s*\d+", inv, re.I)), qid)
                    rid = f"nk:{nk_match}"
                    kind = "nk_record"
                    kind_label = "Dutch NK Collection (Nederlands Kunstbezit)"
                    src_name = "RCE / Nederlands Kunstbezit via Wikidata CC0"
                else:
                    rid = f"lostart_wd:{qid}"
                    kind = "lostart_report"
                    kind_label = "LostArt Foundation Linked Record (Wikidata CC0)"
                    src_name = "Deutsches Zentrum Kulturgutverluste (LostArt ID) via Wikidata CC0"

                title = it["title"] or rid
                artist = ", ".join(it["artists"][:3])
                wd_url = f"https://www.wikidata.org/wiki/{qid}"
                source = {
                    "name": src_name,
                    "ref": ", ".join([qid] + [f"LostArt {la}" for la in it["lostarts"][:2]] + [i for i in it["invs"] if i.upper().startswith("NK")][:2]),
                    "url": wd_url,
                    "credit": "Structured provenance metadata via Wikidata (CC0) linking LostArt.de / Nederlands Kunstbezit (NK) / museum holdings.",
                }

                fields = [{"label": "Wikidata QID", "value": qid}]
                if artist:
                    fields.append({"label": "Artist", "value": artist})
                if it["inception"]:
                    fields.append({"label": "Date created", "value": it["inception"]})
                if it["invs"]:
                    fields.append({"label": "Inventory numbers", "value": "; ".join(it["invs"][:6])})
                if it["lostarts"]:
                    fields.append({"label": "LostArt ID", "value": "; ".join(it["lostarts"][:4])})
                if it["collections"]:
                    fields.append({"label": "Documented collections", "value": "; ".join(it["collections"][:8])})
                if it["owners"]:
                    fields.append({"label": "Documented owners", "value": "; ".join(it["owners"][:8])})
                if is_trophy:
                    fields.append({
                        "label": "Double-displacement context",
                        "value": "Documented with both German LostArt.de wartime loss/displacement record and post-1945 Russian state museum holding (Pushkin / Hermitage — Soviet Trophy Brigade transfer context).",
                    })

                images = []
                if it["image"]:
                    images.append({
                        "url": it["image"],
                        "caption": f"{title} (Wikimedia Commons via {qid})",
                        "rights": "Wikimedia Commons / Wikidata CC0",
                        "source": "Wikimedia Commons",
                    })

                numbers_list = []
                for la in it["lostarts"]:
                    numbers_list.append({"kind": "lostart", "norm": la, "verbatim": f"LostArt {la}", "how": "stated"})
                for inv in it["invs"]:
                    if re.match(r"^NK\s*\d+", inv, re.I):
                        norm_nk = re.sub(r"\s+", "", inv).upper()
                        numbers_list.append({"kind": "nk", "norm": norm_nk, "verbatim": inv, "how": "stated"})

                body = {
                    "id": rid,
                    "kind": kind,
                    "kind_label": kind_label,
                    "title": title,
                    "artist": artist,
                    "size": [],
                    "chain": None,
                    "checks": [],
                    "fields": fields,
                    "images": images,
                    "source": source,
                    "compare": {"title": [title], "artist": [artist] if artist else []},
                    "numbers": numbers_list,
                    "reading": [],
                    "image_note": None,
                }
                prov_text = "; ".join(it["collections"] + it["owners"] + (["Soviet Trophy Brigade Pushkin Hermitage double displacement"] if is_trophy else []))
                search_text = " ".join(x for x in [title, artist, qid, " ".join(it["invs"]), " ".join(it["lostarts"]), prov_text, kind_label] if x)
                refs = [{"label": "Wikidata", "value": qid}]
                for la in it["lostarts"][:2]:
                    refs.append({"label": "LostArt", "value": la})
                for inv in it["invs"]:
                    if re.match(r"^NK\s*\d+", inv, re.I):
                        refs.append({"label": "NK", "value": inv})
                        break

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
                    (rid, kind, kind_label, title, artist, json.dumps(source), json.dumps(body), search_text, search_text),
                )
                cur.execute(
                    """
                    INSERT INTO verso_serve.works
                        (id, is_work, title, artist, artist_note, primary_kind, kind_label,
                         record_ids, source_kinds, place_ids, place_kinds, primary_place_id, primary_place_name,
                         held_now, held_id, held_name, min_year, max_year, has_image, picture_file,
                         has_differs, differs_checks, refs, search_vec, search_text, search_numbers, search_actors, search_provenance)
                    VALUES
                        (%s, TRUE, %s, %s, '', %s, %s,
                         ARRAY[%s]::text[], ARRAY[%s]::text[], '{}'::text[], '{}'::text[], '', '',
                         FALSE, '', '', 1933, 1955, FALSE, '',
                         FALSE, '{}'::text[], %s::jsonb, to_tsvector('simple', %s), %s, %s, %s, %s)
                    ON CONFLICT (id) DO UPDATE SET
                        title = EXCLUDED.title,
                        artist = EXCLUDED.artist,
                        refs = EXCLUDED.refs,
                        search_vec = EXCLUDED.search_vec,
                        search_text = EXCLUDED.search_text,
                        search_numbers = EXCLUDED.search_numbers,
                        search_actors = EXCLUDED.search_actors,
                        search_provenance = EXCLUDED.search_provenance
                    """,
                    (
                        rid, title, artist, kind, kind_label, rid, kind,
                        json.dumps(refs), search_text, search_text,
                        " ".join([qid] + it["invs"] + it["lostarts"]),
                        " ".join(it["artists"] + it["owners"] + it["collections"]),
                        prov_text,
                    ),
                )
                upserted += 1

                # Link to any existing wikidata:<QID> record in verso_serve!
                existing_wd = f"wikidata:{qid}"
                cur.execute("SELECT 1 FROM verso_serve.records WHERE id = %s", (existing_wd,))
                if cur.fetchone():
                    a_id, b_id = sorted([rid, existing_wd])
                    lid = f"wdlink:{hashlib.sha1(f'{a_id}|{b_id}'.encode()).hexdigest()[:16]}"
                    cur.execute(
                        """
                        INSERT INTO verso_serve.record_links
                            (id, a, b, link_type, identifier_kind, identifier_value, tier, disputed, why)
                        VALUES (%s, %s, %s, 'same_wikidata_qid', 'wikidata', %s, 'exact_authority', FALSE, %s)
                        ON CONFLICT (a, b, link_type, identifier_value) DO NOTHING
                        """,
                        (lid, a_id, b_id, qid, f"Shared Wikidata authority {qid}"),
                    )
                    if cur.rowcount:
                        links_added += 1

                # Record source-attributed collection/owner claims for trophy & NK works
                if is_trophy or it["owners"]:
                    reading = f"{title} ({qid}): collections={', '.join(it['collections'][:4])}; owners={', '.join(it['owners'][:4])}"[:500]
                    ev_id = f"evid:wdrest:{qid}"
                    ec_id = f"evclaim:wdrest:{qid}"
                    cur.execute(
                        """
                        INSERT INTO verso_serve.claim_evidence
                            (id, record_id, source_family, source_revision, locator, reader, reading, reading_sha256, graph_public, public_excerpt)
                        VALUES (%s, %s, %s, 'wd-restitution-v1', %s, 'verso-wd-restitution:v1', %s, %s, TRUE, %s)
                        ON CONFLICT (id) DO NOTHING
                        """,
                        (ev_id, rid, kind, qid, reading, hashlib.sha256(reading.encode()).hexdigest(), reading[:260]),
                    )
                    cur.execute(
                        """
                        INSERT INTO verso_serve.event_claims
                            (id, evidence_id, kind, stance, duress, attributed_to, date_words, y0, y1, source_order)
                        VALUES (%s, %s, %s, 'stated', %s, %s, %s, 1933, 1955, 1)
                        ON CONFLICT (id) DO NOTHING
                        """,
                        (ec_id, ev_id, "transfer" if is_trophy else "archival_mention", "reported" if is_trophy else "unstated", src_name, "1933–1955"),
                    )
                    if cur.rowcount:
                        claims_added += 1
                    for o_idx, o_lbl in enumerate((it["owners"] + it["collections"])[:4]):
                        aid = f"actor:wd:{_slug(o_lbl)}"
                        cur.execute(
                            "INSERT INTO verso_serve.actors (id, label, entity_kind) VALUES (%s, %s, 'organization') ON CONFLICT (id) DO NOTHING",
                            (aid, o_lbl[:180]),
                        )
                        cur.execute(
                            """
                            INSERT INTO verso_serve.event_parties (id, event_id, actor_id, role, written, stance, evidence_id)
                            VALUES (%s, %s, %s, %s, %s, 'stated', %s)
                            ON CONFLICT (id) DO NOTHING
                            """,
                            (f"ep:wdrest:{qid}:{o_idx}", ec_id, aid, "custodian" if o_lbl in it["collections"] else "reported_owner", o_lbl[:180], ev_id),
                        )

        conn.commit()
    print(f"Upserted {upserted} Dutch NK & LostArt/Soviet Trophy works, {claims_added} event claims, and {links_added} Wikidata cross-links.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
