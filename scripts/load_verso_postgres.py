#!/usr/bin/env python3
"""Load a Verso export folder into PostgreSQL (verso_serve + verso_app) or upsert
incremental GPU OCR extractions directly into verso_serve.

Usage::

    # Full initial load / refresh from an export directory:
    uv run python scripts/load_verso_postgres.py \
        --dsn postgresql://verso_dev:...@127.0.0.1:5433/verso_dev \
        --data-dir /path/to/atlas-findings-18

    # Incremental upsert of structured LoRA OCR fields onto existing property cards:
    uv run python scripts/load_verso_postgres.py \
        --dsn postgresql://verso_dev:...@127.0.0.1:5433/verso_dev \
        --upsert-ocr-jsonl /path/to/munich_shard0.jsonl
"""
from __future__ import annotations

import argparse
import collections
import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import psycopg

SCHEMA_SQL = Path(__file__).resolve().parents[1] / "services" / "verso" / "pg_schema.sql"

RECORDS_DIFFER = frozenset({
    "mnr-number-agrees", "ledger-dates", "ledger-price",
    "number-object-kind", "number-size", "number-artist",
})

WORK_KINDS = frozenset({
    "notice", "museum", "card", "wikidata", "photo", "ledger",
    "commission_ruling", "lostart_report", "loss_entry",
})

PRIMARY_ORDER = {
    "notice": 0, "museum": 1, "card": 2, "commission_ruling": 3,
    "lostart_report": 4, "wikidata": 5, "ledger": 6, "photo": 7,
    "sale": 8, "sale_lot": 9,
}

# Only primary-table DDL (up to indexes marker) so bulk COPY runs without index overhead
def _split_schema(sql: str) -> tuple[str, str]:
    marker = "-- ---- Indexes"
    if marker in sql:
        head, tail = sql.split(marker, 1)
        return head, marker + tail
    return sql, ""


class _UnionFind:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def find(self, x: str) -> str:
        p = self.parent.get(x)
        if p is None:
            return x
        while p in self.parent and self.parent[p] != p:
            p = self.parent[p]
        cur = x
        while cur in self.parent and self.parent[cur] != p:
            nxt = self.parent[cur]
            self.parent[cur] = p
            cur = nxt
        return p

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            if ra < rb:
                self.parent[rb] = ra
            else:
                self.parent[ra] = rb


def _extract_picture_file(thumb_json: str | None) -> str:
    if not thumb_json:
        return ""
    try:
        obj = json.loads(thumb_json)
        if isinstance(obj, dict):
            return str(obj.get("file") or "")
    except Exception:
        pass
    return ""


def _extract_kind_label(body_json: str, kind: str) -> str:
    try:
        # Fast lightweight substring check avoids full JSON decode when possible
        idx = body_json.find('"kind_label"')
        if idx != -1:
            sub = body_json[idx : idx + 120]
            parts = sub.split('"', 4)
            if len(parts) >= 4:
                return parts[3]
    except Exception:
        pass
    return kind


def load_full(dsn: str, data_dir: Path) -> None:
    t0 = time.monotonic()
    records_db_path = data_dir / "records.sqlite"
    places_db_path = data_dir / "places.sqlite"
    findings_path = data_dir / "findings.json"
    translations_path = data_dir / "translations-en.json"

    if not records_db_path.is_file():
        raise SystemExit(f"Missing {records_db_path}")

    ddl_full = SCHEMA_SQL.read_text(encoding="utf-8")
    ddl_tables, ddl_indexes = _split_schema(ddl_full)

    print(f"[load] Connecting to Postgres and preparing schema...")
    with psycopg.connect(dsn, autocommit=False) as pg:
        pg.execute(ddl_tables)
        # Drop serving tables cleanly and recreate via DDL for fast bulk COPY
        pg.execute(
            """
            TRUNCATE verso_serve.meta,
                     verso_serve.records,
                     verso_serve.numbers,
                     verso_serve.confirmed,
                     verso_serve.finding_records,
                     verso_serve.places,
                     verso_serve.stops,
                     verso_serve.joins,
                     verso_serve.unresolved,
                     verso_serve.works,
                     verso_serve.findings_meta,
                     verso_serve.findings,
                     verso_serve.translations,
                     verso_serve.config_cache
            """
        )
        # Drop heavy secondary indexes during bulk load
        for idx_name, in pg.execute(
            "SELECT indexname FROM pg_indexes WHERE schemaname = 'verso_serve' AND indexname LIKE 'idx_vs_%'"
        ).fetchall():
            pg.execute(f"DROP INDEX IF EXISTS verso_serve.{idx_name}")
        pg.commit()

        # 1. Stream records.sqlite
        rdb = sqlite3.connect(f"file:{records_db_path}?mode=ro", uri=True)
        rdb.row_factory = None

        print("[load] Streaming meta, numbers, confirmed, finding_records...")
        with pg.cursor() as cur:
            meta_rows = rdb.execute("SELECT key, value FROM meta").fetchall()
            meta_dict = {str(k): str(v) for k, v in meta_rows}
            with cur.copy("COPY verso_serve.meta (key, value) FROM STDIN") as cp:
                for k, v in meta_rows:
                    cp.write_row((str(k), str(v)))

            num_count = 0
            with cur.copy("COPY verso_serve.numbers (record_id, kind, norm, verbatim, how, sentence) FROM STDIN") as cp:
                for row in rdb.execute("SELECT record_id, kind, norm, verbatim, how, sentence FROM numbers"):
                    cp.write_row(row)
                    num_count += 1

            conf_count = 0
            with cur.copy("COPY verso_serve.confirmed (a, b, kind, label) FROM STDIN") as cp:
                for row in rdb.execute("SELECT a, b, kind, label FROM confirmed"):
                    cp.write_row(row)
                    conf_count += 1

            fr_count = 0
            with cur.copy("COPY verso_serve.finding_records (finding, record_id, position) FROM STDIN") as cp:
                for row in rdb.execute("SELECT finding, record_id, position FROM finding_records"):
                    cp.write_row(row)
                    fr_count += 1
        pg.commit()
        print(f"[load] Copied numbers={num_count:,} confirmed={conf_count:,} finding_records={fr_count:,} ({time.monotonic()-t0:.1f}s)")

        # Stream records (single sequential read of records.sqlite!)
        print("[load] Streaming records table (single pass)...")
        rec_count = 0
        # Keep lightweight per-record metadata in RAM for building works (tiny: ~80 bytes/row)
        rec_meta: dict[str, tuple[str, str, str, str, str, str]] = {}
        # rid -> (kind, kind_label, title, artist, source_name, picture_file)
        with pg.cursor() as cur:
            with cur.copy(
                "COPY verso_serve.records (id, kind, kind_label, title, artist, source, thumb, has_image, picture_file, body) FROM STDIN"
            ) as cp:
                for rid, kind, title, artist, source, thumb, body in rdb.execute(
                    "SELECT id, kind, title, artist, source, thumb, body FROM records"
                ):
                    rid_s = str(rid)
                    kind_s = str(kind or "")
                    title_s = str(title or "")
                    artist_s = str(artist or "")
                    source_s = str(source or "{}")
                    thumb_s = None if thumb is None else str(thumb)
                    body_s = str(body or "{}")
                    pic = _extract_picture_file(thumb_s)
                    has_img = bool(pic)
                    klabel = _extract_kind_label(body_s, kind_s)
                    cp.write_row((rid_s, kind_s, klabel, title_s, artist_s, source_s, thumb_s, has_img, pic, body_s))
                    src_name = ""
                    try:
                        sobj = json.loads(source_s)
                        if isinstance(sobj, dict):
                            src_name = str(sobj.get("name") or "")
                    except Exception:
                        pass
                    rec_meta[rid_s] = (kind_s, klabel, title_s, artist_s, src_name, pic)
                    rec_count += 1
                    if rec_count % 100_000 == 0:
                        print(f"  ... {rec_count:,} records streamed ({time.monotonic()-t0:.1f}s)")
        pg.commit()
        rdb.close()
        print(f"[load] Copied {rec_count:,} records ({time.monotonic()-t0:.1f}s)")

        # 2. Stream places.sqlite
        joins_rows: list[tuple[str, str, str, str]] = []
        places_map: dict[str, tuple[str, str, str]] = {}  # pid -> (name, kind, country)
        stops_by_rec: dict[str, list[tuple[str, str, int | None, int | None]]] = collections.defaultdict(list)
        if places_db_path.is_file():
            print("[load] Streaming places.sqlite...")
            pdb = sqlite3.connect(f"file:{places_db_path}?mode=ro", uri=True)
            with pg.cursor() as cur:
                p_meta = pdb.execute("SELECT key, value FROM meta").fetchall()
                for k, v in p_meta:
                    cur.execute(
                        "INSERT INTO verso_serve.meta (key, value) VALUES (%s, %s) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                        (f"places:{k}", str(v)),
                    )

                p_count = 0
                with cur.copy("COPY verso_serve.places (id, name, lat, lon, country, kind, qid, note) FROM STDIN") as cp:
                    for row in pdb.execute("SELECT id, name, lat, lon, country, kind, qid, note FROM places"):
                        cp.write_row(row)
                        places_map[str(row[0])] = (str(row[1]), str(row[5] or ""), str(row[4] or ""))
                        p_count += 1

                s_count = 0
                with cur.copy(
                    """COPY verso_serve.stops (
                        id, record_id, step, layer, status, place_id, written, words, field,
                        how, reason, lang, y0, y1, date_words, date_how, stated_from, stated_to, country, together
                    ) FROM STDIN"""
                ) as cp:
                    for row in pdb.execute(
                        """SELECT id, record_id, step, layer, status, place_id, written, words, field,
                                  how, reason, lang, y0, y1, date_words, date_how, stated_from, stated_to, country, together
                           FROM stops"""
                    ):
                        fixed = list(row)
                        fixed[19] = bool(fixed[19])
                        cp.write_row(tuple(fixed))
                        if row[4] == "placed" and row[5]:
                            stops_by_rec[str(row[1])].append((str(row[5]), str(row[3] or ""), row[12], row[13]))
                        s_count += 1

                with cur.copy("COPY verso_serve.joins (a, b, kind, why) FROM STDIN") as cp:
                    for row in pdb.execute("SELECT a, b, kind, why FROM joins"):
                        cp.write_row(row)
                        joins_rows.append((str(row[0]), str(row[1]), str(row[2]), str(row[3])))

                with cur.copy("COPY verso_serve.unresolved (written, layer, status, reason, n) FROM STDIN") as cp:
                    for row in pdb.execute("SELECT written, layer, status, reason, n FROM unresolved"):
                        cp.write_row(row)
            pg.commit()
            pdb.close()
            print(f"[load] Copied places={p_count:,} stops={s_count:,} joins={len(joins_rows):,} ({time.monotonic()-t0:.1f}s)")

        # 3. Load findings.json
        finding_checks_by_rec: dict[str, set[str]] = collections.defaultdict(set)
        if findings_path.is_file():
            print("[load] Loading findings.json...")
            fdata = json.loads(findings_path.read_text(encoding="utf-8"))
            bundle = fdata.get("bundle") if isinstance(fdata.get("bundle"), dict) else fdata
            findings_list = bundle.get("findings") or []
            meta_payload = {k: v for k, v in bundle.items() if k not in ("findings",)}
            with pg.cursor() as cur:
                cur.execute(
                    "INSERT INTO verso_serve.findings_meta (key, value) VALUES ('bundle', %s::jsonb)",
                    (json.dumps(meta_payload, ensure_ascii=False),),
                )
                with cur.copy(
                    "COPY verso_serve.findings (id, check_key, artifact, title, artist, summary, body) FROM STDIN"
                ) as cp:
                    for f in findings_list:
                        fid = str(f.get("id") or "")
                        chk = str(f.get("check") or "")
                        cp.write_row((
                            fid,
                            chk,
                            str(f.get("artifact") or ""),
                            str(f.get("title") or ""),
                            str(f.get("artist") or ""),
                            str(f.get("summary") or ""),
                            json.dumps(f, ensure_ascii=False),
                        ))
                # Map finding_records -> checks that indicate differences
                for fid, rid in cur.execute("SELECT finding, record_id FROM verso_serve.finding_records").fetchall():
                    finding_checks_by_rec[rid].add(fid)
            # Translate finding_id -> check_key
            check_by_fid = {str(f.get("id") or ""): str(f.get("check") or "") for f in findings_list}
            diff_checks_by_rec: dict[str, set[str]] = collections.defaultdict(set)
            for rid, fids in finding_checks_by_rec.items():
                for fid in fids:
                    chk = check_by_fid.get(fid, "")
                    if chk in RECORDS_DIFFER:
                        diff_checks_by_rec[rid].add(chk)
            pg.commit()
            print(f"[load] Loaded {len(findings_list):,} findings ({time.monotonic()-t0:.1f}s)")
        else:
            diff_checks_by_rec = {}

        # 4. Load translations-en.json
        if translations_path.is_file():
            print("[load] Loading translations-en.json...")
            tdata = json.loads(translations_path.read_text(encoding="utf-8"))
            with pg.cursor() as cur:
                with cur.copy("COPY verso_serve.translations (fr, en) FROM STDIN") as cp:
                    for fr, en in tdata.items():
                        if isinstance(fr, str) and isinstance(en, str):
                            cp.write_row((fr, en))
            pg.commit()

        # 5. Materialize verso_serve.works (one pass over joins + rec_meta!)
        print("[load] Materializing verso_serve.works...")
        uf = _UnionFind()
        for a, b, _k, _w in joins_rows:
            if a in rec_meta and b in rec_meta:
                uf.union(a, b)

        groups: dict[str, list[str]] = collections.defaultdict(list)
        for rid in rec_meta:
            groups[uf.find(rid)].append(rid)

        # Fetch compact stated refs per record for table display
        refs_by_rec: dict[str, list[dict[str, str]]] = collections.defaultdict(list)
        with pg.cursor() as cur:
            for rid, nkind, verb in cur.execute(
                "SELECT record_id, kind, verbatim FROM verso_serve.numbers WHERE kind IN ('munich','mnr','linz','jdp','inventory') AND how != 'link'"
            ):
                lst = refs_by_rec[rid]
                if len(lst) < 3:
                    lst.append({"kind": nkind, "value": verb, "label": nkind.upper() if nkind in ("mnr", "jdp") else nkind.title()})

        works_count = 0
        with pg.cursor() as cur:
            with cur.copy(
                """COPY verso_serve.works (
                    id, is_work, title, artist, artist_note, primary_kind, kind_label,
                    record_ids, source_kinds, place_ids, place_kinds,
                    primary_place_id, primary_place_name, held_now, held_id, held_name,
                    min_year, max_year, has_image, picture_file, has_differs, differs_checks, refs
                ) FROM STDIN"""
            ) as cp:
                for member_ids in groups.values():
                    member_ids.sort(key=lambda r: (PRIMARY_ORDER.get(rec_meta[r][0], 50), r))
                    primary_id = member_ids[0]
                    p_kind, p_klabel, p_title, p_artist, _p_src, p_pic = rec_meta[primary_id]
                    is_work = any(rec_meta[r][0] in WORK_KINDS for r in member_ids)

                    title = p_title or next((rec_meta[r][2] for r in member_ids if rec_meta[r][2]), "")
                    artist = p_artist or next((rec_meta[r][3] for r in member_ids if rec_meta[r][3]), "")
                    src_kinds = sorted({rec_meta[r][0] for r in member_ids})

                    pic = p_pic or next((rec_meta[r][5] for r in member_ids if rec_meta[r][5]), "")
                    has_img = bool(pic)

                    pids: set[str] = set()
                    pkinds: set[str] = set()
                    held_id = ""
                    held_name = ""
                    primary_pid = ""
                    primary_pname = ""
                    years: list[int] = []

                    for r in member_ids:
                        for pid, layer, y0, y1 in stops_by_rec.get(r, ()):
                            if pid in places_map:
                                pname, pkind, _country = places_map[pid]
                                pids.add(pid)
                                if pkind:
                                    pkinds.add(pkind)
                                if layer == "museum" and not held_id:
                                    held_id = pid
                                    held_name = pname
                                if not primary_pid:
                                    primary_pid = pid
                                    primary_pname = pname
                            if y0 is not None:
                                years.append(y0)
                            if y1 is not None:
                                years.append(y1)

                    if held_id:
                        primary_pid = held_id
                        primary_pname = held_name

                    dchecks: set[str] = set()
                    for r in member_ids:
                        dchecks.update(diff_checks_by_rec.get(r, ()))

                    refs: list[dict[str, str]] = []
                    seen_refs: set[tuple[str, str]] = set()
                    for r in member_ids:
                        for rf in refs_by_rec.get(r, ()):
                            rk = (rf["kind"], rf["value"])
                            if rk not in seen_refs and len(refs) < 3:
                                seen_refs.add(rk)
                                refs.append(rf)

                    cp.write_row((
                        primary_id,
                        is_work,
                        title,
                        artist,
                        "",
                        p_kind,
                        p_klabel,
                        member_ids,
                        src_kinds,
                        sorted(pids),
                        sorted(pkinds),
                        primary_pid,
                        primary_pname,
                        bool(held_id),
                        held_id,
                        held_name,
                        min(years) if years else None,
                        max(years) if years else None,
                        has_img,
                        pic,
                        bool(dchecks),
                        sorted(dchecks),
                        json.dumps(refs, ensure_ascii=False),
                    ))
                    works_count += 1
        pg.commit()
        print(f"[load] Materialized {works_count:,} works ({time.monotonic()-t0:.1f}s)")

        # 6. Populate tsvector columns in SQL (native C speed inside Postgres!)
        print("[load] Building full-text tsvectors and indexes inside Postgres...")
        pg.execute(
            """
            UPDATE verso_serve.records
            SET search_vec =
                setweight(to_tsvector('simple', coalesce(title, '')), 'A') ||
                setweight(to_tsvector('simple', coalesce(artist, '')), 'A') ||
                setweight(to_tsvector('simple', coalesce(id, '')), 'B') ||
                setweight(to_tsvector('simple', coalesce(source->>'ref', '') || ' ' || coalesce(source->>'name', '')), 'B')
            """
        )
        pg.execute(
            """
            UPDATE verso_serve.works
            SET search_vec =
                setweight(to_tsvector('simple', coalesce(title, '')), 'A') ||
                setweight(to_tsvector('simple', coalesce(artist, '')), 'A') ||
                setweight(to_tsvector('simple', coalesce(primary_place_name, '') || ' ' || coalesce(held_name, '')), 'B') ||
                setweight(to_tsvector('simple', array_to_string(record_ids, ' ')), 'B') ||
                setweight(to_tsvector('simple', coalesce(refs::text, '')), 'C')
            """
        )
        pg.execute(
            """
            UPDATE verso_serve.findings
            SET search_vec =
                setweight(to_tsvector('simple', coalesce(title, '')), 'A') ||
                setweight(to_tsvector('simple', coalesce(artist, '')), 'A') ||
                setweight(to_tsvector('simple', coalesce(summary, '') || ' ' || coalesce(artifact, '')), 'B')
            """
        )
        pg.commit()

        # 7. Create all indexes + ANALYZE
        if ddl_indexes.strip():
            pg.execute(ddl_indexes)
        pg.commit()
        pg.autocommit = True
        pg.execute("ANALYZE verso_serve.records, verso_serve.numbers, verso_serve.places, verso_serve.stops, verso_serve.works, verso_serve.findings")

        # 8. Precompute config_cache so /works/config answers in <2ms!
        pg.autocommit = False
        _refresh_config_cache(pg)
        pg.commit()

    print(f"[load] DONE in {time.monotonic()-t0:.1f}s!")


def _refresh_config_cache(pg: psycopg.Connection) -> None:
    """Compute and store /api/atlas/provenance/works/config snapshot in verso_serve.config_cache."""
    meta = dict(pg.execute("SELECT key, value FROM verso_serve.meta").fetchall())
    total_works, located, no_place, min_y = pg.execute(
        """
        SELECT
            count(*) FILTER (WHERE is_work),
            count(*) FILTER (WHERE is_work AND array_length(place_ids, 1) > 0),
            count(*) FILTER (WHERE is_work AND (place_ids IS NULL OR array_length(place_ids, 1) IS NULL)),
            min(min_year) FILTER (WHERE min_year >= 1400)
        FROM verso_serve.works
        """
    ).fetchone() or (0, 0, 0, 1900)

    # Per-source summary
    src_rows = pg.execute(
        """
        WITH rec_counts AS (
            SELECT kind, count(*) AS records, max(kind_label) AS label
            FROM verso_serve.records
            GROUP BY kind
        ),
        work_counts AS (
            SELECT sk AS kind,
                   count(*) AS works,
                   count(*) FILTER (WHERE array_length(place_ids, 1) > 0) AS works_placed,
                   min(min_year) FILTER (WHERE min_year >= 1400) AS first_y,
                   max(max_year) FILTER (WHERE max_year <= 2030) AS last_y
            FROM verso_serve.works, unnest(source_kinds) AS sk
            WHERE is_work
            GROUP BY sk
        )
        SELECT r.kind, r.label, r.records,
               coalesce(w.works, 0), coalesce(w.works_placed, 0), w.first_y, w.last_y
        FROM rec_counts r
        LEFT JOIN work_counts w ON w.kind = r.kind
        ORDER BY r.records DESC
        """
    ).fetchall()

    sources = []
    for kind, label, records_n, works_n, works_placed, fy, ly in src_rows:
        sources.append({
            "kind": kind,
            "label": label or kind,
            "records": int(records_n),
            "works": int(works_n),
            "works_placed": int(works_placed),
            "work": kind in WORK_KINDS,
            "first": fy,
            "last": ly,
            "institutions": [],
            "rights": [],
            "licences": [],
            "link": None,
        })

    place_kinds = [
        r[0] for r in pg.execute("SELECT DISTINCT kind FROM verso_serve.places WHERE kind <> '' ORDER BY 1").fetchall()
    ]
    top_places = [
        {"id": r[0], "name": r[1]}
        for r in pg.execute(
            """
            SELECT p.id, p.name
            FROM verso_serve.places p
            JOIN (
                SELECT pid, count(*) AS n
                FROM verso_serve.works, unnest(place_ids) AS pid
                GROUP BY pid
                ORDER BY n DESC
                LIMIT 40
            ) t ON t.pid = p.id
            ORDER BY t.n DESC
            """
        ).fetchall()
    ]

    cfg = {
        "generation": meta.get("generation", ""),
        "exported_at": meta.get("exported_at", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
        "now": datetime.now(timezone.utc).year,
        "first_year": int(min_y or 1900),
        "works": int(total_works or 0),
        "located": int(located or 0),
        "no_place": int(no_place or 0),
        "unjoined": 0,
        "kinds": place_kinds,
        "sources": sources,
        "top_places": top_places,
    }
    pg.execute(
        """
        INSERT INTO verso_serve.config_cache (key, value)
        VALUES ('works_config', %s::jsonb)
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
        """,
        (json.dumps(cfg, ensure_ascii=False),),
    )


def upsert_ocr_jsonl(dsn: str, jsonl_paths: list[Path]) -> None:
    """Incrementally merge structured LoRA OCR fields from one or more bulk_extract_vlm.py JSONLs into verso_serve."""
    t0 = time.monotonic()
    updated = 0
    skipped = 0
    with psycopg.connect(dsn, autocommit=False) as pg:
        for jsonl_path in jsonl_paths:
            for line in jsonl_path.open("r", encoding="utf-8"):
                line = line.strip()
                if not line:
                    continue
                row = json.loads(line)
                naid = str(row.get("naid") or "").strip()
                lf = row.get("lora_fields") or {}
                if not naid or not isinstance(lf, dict) or not lf:
                    skipped += 1
                    continue
                rid = naid if ":" in naid else f"card:{naid}"
                adapter = str(row.get("adapter") or row.get("model") or "lora-vlm")

                existing = pg.execute("SELECT body FROM verso_serve.records WHERE id = %s", (rid,)).fetchone()
                if not existing:
                    skipped += 1
                    continue
                body = existing[0] if isinstance(existing[0], dict) else json.loads(existing[0])
                fields = [
                    f for f in (body.get("fields") or [])
                    if not str(f.get("label") or "").startswith(("OCR ", "LoRA ", "Presumed owner (OCR)", "History / ownership (OCR)"))
                ]
                fields.append({"label": "OCR adapter", "value": adapter})
                for key, label in (
                    ("presumed_owner", "Presumed owner (OCR)"),
                    ("history_ownership", "History / ownership (OCR)"),
                    ("depot_possessor", "OCR depot / possessor"),
                    ("subject", "OCR subject"),
                    ("classification", "OCR classification"),
                    ("measurements", "OCR measurements"),
                    ("material", "OCR material"),
                ):
                    val = str(lf.get(key) or "").strip()
                    if val:
                        fields.append({"label": label, "value": val})
                body["fields"] = fields
                ocr_text = " ".join(str(v) for v in lf.values() if isinstance(v, str) and v.strip())
                pg.execute(
                    """
                    UPDATE verso_serve.records
                    SET body = %s::jsonb,
                        search_vec = search_vec || setweight(to_tsvector('simple', %s), 'C')
                    WHERE id = %s
                    """,
                    (json.dumps(body, ensure_ascii=False), ocr_text, rid),
                )
                pg.execute(
                    """
                    UPDATE verso_serve.works
                    SET search_vec = search_vec || setweight(to_tsvector('simple', %s), 'C')
                    WHERE id = %s OR record_ids @> ARRAY[%s]::text[]
                    """,
                    (ocr_text, rid, rid),
                )
                updated += 1
                if updated % 500 == 0:
                    pg.commit()
        pg.commit()
    print(f"[upsert-ocr] Updated {updated:,} cards, skipped {skipped:,} in {time.monotonic()-t0:.1f}s")


def upsert_lostart_jsonl(dsn: str, jsonl_path: Path) -> None:
    """Upsert harvested LostArt.de search/found reports into verso_serve.records and verso_serve.works."""
    t0 = time.monotonic()
    upserted = 0
    with psycopg.connect(dsn, autocommit=False) as pg:
        for line in jsonl_path.open("r", encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            la_id = str(r.get("lostart_id") or r.get("id") or "").strip()
            if not la_id:
                continue
            rid = la_id if la_id.startswith("lostart:") else f"lostart:{la_id}"
            title = str(r.get("title") or "Untitled LostArt report").strip()
            artist = str(r.get("artist") or "").strip()
            url = str(r.get("url") or f"https://www.lostart.de/en/search/{la_id}").strip()
            fields = [
                {"label": k, "value": str(v)}
                for k, v in (
                    ("LostArt ID", la_id),
                    ("Report type", r.get("report_type") or r.get("kind") or "Search report"),
                    ("Reported institution / claimant", r.get("institution") or r.get("claimant") or ""),
                    ("Object type", r.get("object_type") or ""),
                    ("Dating", r.get("dating") or ""),
                    ("Measurements", r.get("measurements") or ""),
                    ("Provenance / description", r.get("description") or r.get("provenance") or ""),
                )
                if v
            ]
            source = {"name": "LostArt.de (Deutsches Zentrum Kulturgutverluste)", "ref": la_id, "url": url, "url_label": "LostArt.de entry"}
            body = {
                "id": rid,
                "kind": "lostart_report",
                "kind_label": "LostArt.de report",
                "title": title,
                "artist": artist,
                "source": source,
                "kind_note": "Reported loss or found-object listing for researcher verification; never an automated determination of looting.",
                "fields": fields,
                "numbers": [{"kind": "other", "norm": la_id, "verbatim": f"LostArt {la_id}", "how": "stated"}],
                "compare": {"title": [title], **({"artist": [artist]} if artist else {})},
                "images": [],
                "reading": [],
            }
            search_text = " ".join([title, artist, la_id, str(r.get("description") or ""), str(r.get("institution") or "")])
            pg.execute(
                """
                INSERT INTO verso_serve.records (id, kind, kind_label, title, artist, source, thumb, has_image, picture_file, body, search_vec)
                VALUES (%s, 'lostart_report', 'LostArt.de report', %s, %s, %s::jsonb, NULL, FALSE, '', %s::jsonb, to_tsvector('simple', %s))
                ON CONFLICT (id) DO UPDATE SET
                    title = EXCLUDED.title, artist = EXCLUDED.artist, source = EXCLUDED.source,
                    body = EXCLUDED.body, search_vec = EXCLUDED.search_vec
                """,
                (rid, title, artist, json.dumps(source, ensure_ascii=False), json.dumps(body, ensure_ascii=False), search_text),
            )
            pg.execute(
                """
                INSERT INTO verso_serve.works (
                    id, is_work, title, artist, primary_kind, kind_label, record_ids, source_kinds, refs, search_vec
                )
                VALUES (%s, TRUE, %s, %s, 'lostart_report', 'LostArt.de report', ARRAY[%s], ARRAY['lostart_report'], %s::jsonb, to_tsvector('simple', %s))
                ON CONFLICT (id) DO UPDATE SET
                    title = EXCLUDED.title, artist = EXCLUDED.artist, refs = EXCLUDED.refs, search_vec = EXCLUDED.search_vec
                """,
                (rid, title, artist, rid, json.dumps([{"kind": "lostart", "value": la_id, "label": "LostArt"}]), search_text),
            )
            upserted += 1
        _refresh_config_cache(pg)
        pg.commit()
    print(f"[upsert-lostart] Upserted {upserted:,} LostArt.de reports in {time.monotonic()-t0:.1f}s")


def upsert_heidelberg_jsonl(dsn: str, jsonl_path: Path) -> None:
    """Upsert OCR-extracted Heidelberg German Sales auction lots into verso_serve."""
    t0 = time.monotonic()
    upserted = 0
    with psycopg.connect(dsn, autocommit=False) as pg:
        for line in jsonl_path.open("r", encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            page_id = str(r.get("naid") or "").strip()
            lf = r.get("lora_fields") or {}
            lots = lf.get("lots") if isinstance(lf, dict) else None
            if not page_id or not isinstance(lots, list):
                continue
            sale_house = str(lf.get("sale_house") or page_id.split("_")[0].title())
            sale_date = str(lf.get("sale_date") or "")
            adapter = str(r.get("adapter") or r.get("model") or "Qwen2.5-VL-7B")
            for idx, lot in enumerate(lots):
                if not isinstance(lot, dict):
                    continue
                lot_no = str(lot.get("lot_no") or idx + 1).strip()
                rid = f"heidelberg:{page_id}:lot{lot_no}"
                title = str(lot.get("title") or f"Lot {lot_no}").strip()
                artist = str(lot.get("artist") or "").strip()
                fields = [
                    {"label": "OCR adapter", "value": adapter},
                    {"label": "Auction house", "value": sale_house},
                    {"label": "Lot number", "value": lot_no},
                ]
                for k, lbl in (
                    ("measurements", "OCR measurements"),
                    ("plate_or_frame", "OCR plate / frame"),
                    ("provenance_note", "OCR provenance note"),
                    ("estimate", "OCR estimate"),
                    ("margin_price", "OCR handwritten margin price"),
                    ("margin_buyer", "OCR handwritten margin buyer"),
                ):
                    val = str(lot.get(k) or "").strip()
                    if val:
                        fields.append({"label": lbl, "value": val})
                if sale_date:
                    fields.append({"label": "Sale date", "value": sale_date})
                source = {"name": f"Heidelberg German Sales ({sale_house})", "ref": f"{page_id} lot {lot_no}"}
                body = {
                    "id": rid,
                    "kind": "heidelberg_sale",
                    "kind_label": "Heidelberg auction lot (OCR)",
                    "title": title,
                    "artist": artist,
                    "source": source,
                    "fields": fields,
                    "numbers": [{"kind": "other", "norm": lot_no, "verbatim": f"Lot {lot_no}", "how": "machine"}],
                    "compare": {"title": [title], **({"artist": [artist]} if artist else {})},
                    "images": [],
                    "reading": [],
                }
                search_text = " ".join([title, artist, sale_house, sale_date, lot_no, " ".join(f["value"] for f in fields)])
                pg.execute(
                    """
                    INSERT INTO verso_serve.records (id, kind, kind_label, title, artist, source, thumb, has_image, picture_file, body, search_vec)
                    VALUES (%s, 'heidelberg_sale', 'Heidelberg auction lot (OCR)', %s, %s, %s::jsonb, NULL, FALSE, '', %s::jsonb, to_tsvector('simple', %s))
                    ON CONFLICT (id) DO UPDATE SET
                        title = EXCLUDED.title, artist = EXCLUDED.artist, source = EXCLUDED.source,
                        body = EXCLUDED.body, search_vec = EXCLUDED.search_vec
                    """,
                    (rid, title, artist, json.dumps(source, ensure_ascii=False), json.dumps(body, ensure_ascii=False), search_text),
                )
                pg.execute(
                    """
                    INSERT INTO verso_serve.works (
                        id, is_work, title, artist, primary_kind, kind_label, record_ids, source_kinds, refs, search_vec
                    )
                    VALUES (%s, TRUE, %s, %s, 'heidelberg_sale', 'Heidelberg auction lot (OCR)', ARRAY[%s], ARRAY['heidelberg_sale'], %s::jsonb, to_tsvector('simple', %s))
                    ON CONFLICT (id) DO UPDATE SET
                        title = EXCLUDED.title, artist = EXCLUDED.artist, refs = EXCLUDED.refs, search_vec = EXCLUDED.search_vec
                    """,
                    (rid, title, artist, rid, json.dumps([{"kind": "lot", "value": lot_no, "label": "Lot"}]), search_text),
                )
                upserted += 1
        _refresh_config_cache(pg)
        pg.commit()
    print(f"[upsert-heidelberg] Upserted {upserted:,} Heidelberg lots in {time.monotonic()-t0:.1f}s")


def main() -> None:
    parser = argparse.ArgumentParser(description="Load or incrementally update Verso PostgreSQL serving tables.")
    parser.add_argument("--dsn", required=True, help="PostgreSQL DSN (e.g. postgresql://user:pass@127.0.0.1:5433/verso_dev)")
    parser.add_argument("--data-dir", type=Path, help="Export directory containing records.sqlite, places.sqlite, findings.json")
    parser.add_argument("--upsert-ocr-jsonl", type=Path, nargs="+", help="One or more bulk_extract_vlm.py JSONLs to merge onto cards")
    parser.add_argument("--upsert-lostart-jsonl", type=Path, help="Harvested LostArt.de JSONL to upsert into verso_serve")
    parser.add_argument("--upsert-heidelberg-jsonl", type=Path, help="OCR-extracted Heidelberg German Sales JSONL to upsert into verso_serve")
    args = parser.parse_args()

    if args.data_dir:
        load_full(args.dsn, args.data_dir)
    if args.upsert_ocr_jsonl:
        upsert_ocr_jsonl(args.dsn, args.upsert_ocr_jsonl)
    if args.upsert_lostart_jsonl:
        upsert_lostart_jsonl(args.dsn, args.upsert_lostart_jsonl)
    if args.upsert_heidelberg_jsonl:
        upsert_heidelberg_jsonl(args.dsn, args.upsert_heidelberg_jsonl)
    if not any((args.data_dir, args.upsert_ocr_jsonl, args.upsert_lostart_jsonl, args.upsert_heidelberg_jsonl)):
        parser.error("Provide at least one of --data-dir, --upsert-ocr-jsonl, --upsert-lostart-jsonl, or --upsert-heidelberg-jsonl")


if __name__ == "__main__":
    main()
