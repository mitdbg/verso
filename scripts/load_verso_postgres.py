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
import re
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
    "notice", "museum", "museum_open", "card", "wikidata", "photo", "ledger",
    "ruling", "report", "commission_ruling", "lostart_report", "loss_entry",
    "heidelberg_sale", "dhm_linz", "err_card", "goering_record",
    "knoedler", "belgium_looted", "agorha_rama", "agorha_rothschild",
    "agorha_asian_art", "mkg_hamburg",
})

PRIMARY_ORDER = {
    "notice": 0, "museum": 1, "card": 2, "err_card": 2, "dhm_linz": 2,
    "goering_record": 3, "ruling": 3, "commission_ruling": 3, "report": 3,
    "belgium_looted": 3, "lostart_report": 4, "heidelberg_sale": 4,
    "knoedler": 4, "agorha_rothschild": 4, "agorha_rama": 4, "agorha_asian_art": 4,
    "museum_open": 5, "mkg_hamburg": 5, "wikidata": 6, "ledger": 7, "photo": 8,
    "sale": 9, "sale_lot": 10,
}

_PAINTING_RE = re.compile(
    r"\b(?:painting|paintings|oil\s+on|tempera\s+on|acrylic\s+on|panel\s+painting|"
    r"easel\s+painting|altarpiece|gouache|watercolor|watercolour|pastel|fresco)\b",
    re.I,
)
_EXCLUDE_MEDIA_RE = re.compile(
    r"\b(?:photograph|gelatin\s+silver|engraving|etching|lithograph|woodcut|print\b|"
    r"sculpture|ceramic|porcelain|textile|furniture|coin|medal|book|manuscript|marble|bronze)\b",
    re.I,
)
_YEAR_RE = re.compile(r"\b(1[2-9]\d{2}|20[0-2]\d)\b")
_RULING_REF_PATTERNS: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("munich", "Munich", re.compile(r"\b(?:M(?:ü|ue?)n(?:ich|chen)?\s*(?:CCP\s*)?(?:Nr\.?|No\.?)?|MCCP|Mü\.?\s*Nr\.?)\s*[:#]?\s*(\d{2,5}(?:/\d+)?)\b", re.I)),
    ("mnr", "MNR", re.compile(r"\b(MNR\s*\d{1,4})\b", re.I)),
    ("linz", "Linz", re.compile(r"\bLinz\s*(?:Nr\.?|No\.?|inv\.?)?\s*[:#]?\s*(\d{1,5})\b", re.I)),
    ("nk", "NK", re.compile(r"\b(NK\s*\d{1,4})\b", re.I)),
    ("err", "ERR", re.compile(r"\bERR\s*(?:Nr\.?|No\.?|inv\.?)?\s*[:#]?\s*([A-Z]{1,4}[- ]?\d{1,5})\b")),
)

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
    """Compute and store /works/config, default unfiltered filter summary, and default timeline in config_cache."""
    meta = dict(pg.execute("SELECT key, value FROM verso_serve.meta").fetchall())
    total_works, located, no_place, with_pic, with_differs, min_y = pg.execute(
        """
        SELECT
            count(*) FILTER (WHERE is_work),
            count(*) FILTER (WHERE is_work AND array_length(place_ids, 1) > 0),
            count(*) FILTER (WHERE is_work AND (place_ids IS NULL OR array_length(place_ids, 1) IS NULL)),
            count(*) FILTER (WHERE is_work AND has_image),
            count(*) FILTER (WHERE is_work AND has_differs),
            min(min_year) FILTER (WHERE min_year >= 1400)
        FROM verso_serve.works
        """
    ).fetchone() or (0, 0, 0, 0, 0, 1900)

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

    # Aggregate real providers (institutions), licences, and rights statements per source kind
    inst_by_kind: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for k, name, n in pg.execute(
        """
        SELECT kind, coalesce(nullif(trim(source->>'name'), ''), '') AS name, count(*) AS n
        FROM verso_serve.records
        WHERE coalesce(nullif(trim(source->>'name'), ''), '') <> ''
        GROUP BY 1, 2
        ORDER BY 1, 3 DESC
        """
    ).fetchall():
        if len(inst_by_kind[k]) < 25:
            inst_by_kind[k].append({"name": name, "records": int(n)})

    lic_by_kind: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for k, name, n in pg.execute(
        """
        SELECT kind, coalesce(nullif(trim(source->>'licence'), ''), '') AS name, count(*) AS n
        FROM verso_serve.records
        WHERE coalesce(nullif(trim(source->>'licence'), ''), '') <> ''
        GROUP BY 1, 2
        ORDER BY 1, 3 DESC
        """
    ).fetchall():
        if len(lic_by_kind[k]) < 15:
            lic_by_kind[k].append({"name": name, "records": int(n)})

    rights_by_kind: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for k, name, n in pg.execute(
        """
        SELECT kind, coalesce(nullif(trim(source->>'rights'), ''), '') AS name, count(*) AS n
        FROM verso_serve.records
        WHERE coalesce(nullif(trim(source->>'rights'), ''), '') <> ''
        GROUP BY 1, 2
        ORDER BY 1, 3 DESC
        """
    ).fetchall():
        if len(rights_by_kind[k]) < 15:
            rights_by_kind[k].append({"name": name, "records": int(n)})

    sources = []
    for kind, label, records_n, works_n, works_placed, fy, ly in src_rows:
        sources.append({
            "kind": kind,
            "label": label or kind,
            "records": int(records_n),
            "works": int(works_n),
            "works_placed": int(works_placed),
            "work": kind in WORK_KINDS or int(works_n) > 0,
            "first": fy,
            "last": ly,
            "institutions": inst_by_kind.get(kind, []),
            "rights": rights_by_kind.get(kind, []),
            "licences": lic_by_kind.get(kind, []),
            "link": None,
        })

    place_kinds = [
        r[0] for r in pg.execute("SELECT DISTINCT kind FROM verso_serve.places WHERE kind <> '' ORDER BY 1").fetchall()
    ]
    top_places_all = [
        {
            "id": r[0],
            "name": r[1],
            "kind": r[2],
            "country": r[3],
            "lat": float(r[4]),
            "lon": float(r[5]),
            "works": int(r[6]),
            "sources": {},
        }
        for r in pg.execute(
            """
            SELECT p.id, p.name, p.kind, p.country, p.lat, p.lon, t.n AS works
            FROM verso_serve.places p
            JOIN (
                SELECT pid, count(*) AS n
                FROM verso_serve.works, unnest(place_ids) AS pid
                WHERE is_work = TRUE
                GROUP BY pid
                ORDER BY n DESC
                LIMIT 250
            ) t ON t.pid = p.id
            ORDER BY t.n DESC, p.name
            """
        ).fetchall()
    ]
    top_places = [{"id": p["id"], "name": p["name"]} for p in top_places_all[:40]]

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

    # Precompute unfiltered default filter summary so GET /works/filter answers in ~15ms instead of ~1.1s
    src_facets = {
        r[0]: int(r[1])
        for r in pg.execute(
            "SELECT sk, count(*) AS n FROM verso_serve.works, unnest(source_kinds) AS sk WHERE is_work = TRUE GROUP BY sk"
        ).fetchall()
    }
    kind_facets = {
        r[0]: int(r[1])
        for r in pg.execute(
            "SELECT pk, count(*) AS n FROM verso_serve.works, unnest(place_kinds) AS pk WHERE is_work = TRUE GROUP BY pk"
        ).fetchall()
    }
    diff_facets: dict[str, int] = {"any": int(with_differs or 0)} if with_differs else {}
    if with_differs:
        for r in pg.execute(
            "SELECT dc, count(*) AS n FROM verso_serve.works, unnest(differs_checks) AS dc WHERE is_work = TRUE GROUP BY dc"
        ).fetchall():
            diff_facets[r[0]] = int(r[1])
    holders = [
        {"id": r[0], "name": r[1], "works": int(r[2]), "town": False}
        for r in pg.execute(
            """
            SELECT held_id AS id, max(held_name) AS name, count(*) AS works
            FROM verso_serve.works
            WHERE is_work = TRUE AND held_id <> ''
            GROUP BY held_id
            ORDER BY works DESC, name
            LIMIT 80
            """
        ).fetchall()
    ]
    default_filter = {
        "total": int(total_works or 0),
        "works_only": int(total_works or 0),
        "located": int(located or 0),
        "no_place": int(no_place or 0),
        "loose_records": 0,
        "exact": 0,
        "places": top_places_all,
        "holders": holders,
        "facets": {
            "source": src_facets,
            "kind": kind_facets,
            "picture": {"yes": int(with_pic or 0)},
            "differs": diff_facets,
            "how": {},
        },
    }
    pg.execute(
        """
        INSERT INTO verso_serve.config_cache (key, value)
        VALUES ('default_filter_summary', %s::jsonb)
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
        """,
        (json.dumps(default_filter, ensure_ascii=False),),
    )

    # Precompute default unfiltered 25-year timeline bins so GET /works/view answers in <2ms
    bin_rows = pg.execute(
        """
        SELECT (floor(min_year / 25.0) * 25)::int AS start_y, count(*) AS total
        FROM verso_serve.works
        WHERE is_work = TRUE AND min_year BETWEEN 1500 AND 2025
        GROUP BY start_y
        ORDER BY start_y
        """
    ).fetchall()
    default_timeline = {
        "works": sum(int(r[1]) for r in bin_rows),
        "timeline": {
            "width": 25,
            "bins": [{"start": int(r[0]), "end": int(r[0]) + 24, "total": int(r[1]), "sources": {}} for r in bin_rows],
        },
    }
    pg.execute(
        """
        INSERT INTO verso_serve.config_cache (key, value)
        VALUES ('default_timeline', %s::jsonb)
        ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
        """,
        (json.dumps(default_timeline, ensure_ascii=False),),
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


def _slug_holder(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return f"museum:{slug[:60]}" if slug else ""


def _extract_ruling_refs(text: str) -> list[tuple[str, str, str]]:
    """Extract bounded wartime reference numbers cited inside a commission ruling."""
    found: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for kind, label, rx in _RULING_REF_PATTERNS:
        for m in rx.finditer(text):
            raw = m.group(1).strip()
            norm = re.sub(r"\s+", "", raw).upper()
            if (kind, norm) in seen:
                continue
            seen.add((kind, norm))
            found.append((kind, label, norm))
            if len(found) >= 12:
                return found
    return found


def promote_sources(dsn: str) -> dict[str, int]:
    """Promote commission rulings/reports and pre-1946 open-museum paintings into verso_serve.works.

    Idempotent: safe to re-run after incremental data loads. Enforces Verso's epistemic
    disclaimer on every ruling/report and refreshes config_cache + ANALYZE.
    """
    t0 = time.monotonic()
    stats = {"rulings_promoted": 0, "ruling_numbers_added": 0, "open_paintings_promoted": 0}
    ruling_note = (
        "Restitution commission opinion or provenance report for researcher verification — "
        "never an automated determination of ownership or wartime looting."
    )

    with psycopg.connect(dsn, autocommit=False) as pg:
        # 1. Promote restitution commission rulings (Austrian Beirat, UK SAP) and provenance reports (Bührle)
        ruling_rows = pg.execute(
            """
            SELECT id, kind, title, artist, source, body
            FROM verso_serve.records
            WHERE kind IN ('ruling', 'report', 'commission_ruling')
            """
        ).fetchall()

        for rid, kind, title, artist, source, body_raw in ruling_rows:
            body = body_raw if isinstance(body_raw, dict) else json.loads(body_raw)
            fields = body.get("fields") or []
            full_text = " ".join(
                str(f.get("value") or "")
                for f in fields
                if isinstance(f, dict) and f.get("value")
            )
            refs = _extract_ruling_refs(full_text)
            if not body.get("kind_note"):
                body["kind_note"] = ruling_note
            if refs:
                existing_nums = body.get("numbers") or []
                seen_nums = {(n.get("kind"), str(n.get("norm") or "").upper()) for n in existing_nums if isinstance(n, dict)}
                for rkind, rlabel, rnorm in refs:
                    if (rkind, rnorm) not in seen_nums:
                        existing_nums.append({"kind": rkind, "norm": rnorm, "verbatim": f"{rlabel} {rnorm}", "how": "cited"})
                        seen_nums.add((rkind, rnorm))
                    pg.execute(
                        """
                        INSERT INTO verso_serve.numbers (record_id, kind, norm, verbatim, how)
                        VALUES (%s, %s, %s, %s, 'cited')
                        ON CONFLICT (record_id, kind, norm) DO NOTHING
                        """,
                        (rid, rkind, rnorm, f"{rlabel} {rnorm}"),
                    )
                    stats["ruling_numbers_added"] += 1
                body["numbers"] = existing_nums

            excerpt = full_text[:4000]
            src_name = (source or {}).get("name", "") if isinstance(source, dict) else ""
            search_text = " ".join(p for p in (title, artist, src_name, rid, excerpt) if p)

            pg.execute(
                """
                UPDATE verso_serve.records
                SET body = %s::jsonb, search_vec = to_tsvector('simple', %s)
                WHERE id = %s
                """,
                (json.dumps(body, ensure_ascii=False), search_text, rid),
            )
            work_refs = [{"kind": rk, "value": rn, "label": rl} for rk, rl, rn in refs[:3]]
            pg.execute(
                """
                UPDATE verso_serve.works
                SET is_work = TRUE,
                    refs = CASE WHEN %s::jsonb <> '[]'::jsonb THEN %s::jsonb ELSE refs END,
                    search_vec = setweight(to_tsvector('simple', coalesce(title, '')), 'A') ||
                                 setweight(to_tsvector('simple', coalesce(%s, '')), 'B') ||
                                 setweight(to_tsvector('simple', coalesce(%s, '')), 'C')
                WHERE id = %s
                """,
                (json.dumps(work_refs), json.dumps(work_refs), src_name, excerpt, rid),
            )
            stats["rulings_promoted"] += 1
        pg.commit()
        print(
            f"[promote] Promoted {stats['rulings_promoted']:,} rulings/reports "
            f"({stats['ruling_numbers_added']:,} cited numbers indexed) in {time.monotonic()-t0:.1f}s"
        )

        # 2. Promote pre-1946 paintings from open museum catalogues (NGA, Mia, Smithsonian, Walters, Yale LUX, Tate, MoMA)
        # Filter in SQL first on medium/classification/title painting cues to avoid scanning all 540k JSONBs in Python.
        t1 = time.monotonic()
        with pg.cursor(name="promote_museum_open") as cur:
            cur.itersize = 5000
            cur.execute(
                """
                SELECT r.id, r.title, r.artist, r.source->>'name' AS museum_name,
                       r.source->>'ref' AS acc_ref, r.body->'fields' AS fields
                FROM verso_serve.records r
                JOIN verso_serve.works w ON w.id = r.id
                WHERE r.kind = 'museum_open'
                  AND w.is_work = FALSE
                  AND r.body::text ~* '(oil on|tempera on|panel painting|easel painting|painting|gouache|watercolor|watercolour|pastel|fresco)'
                """
            )
            batch: list[tuple[Any, ...]] = []
            for rid, title, artist, museum_name, acc_ref, fields in cur:
                fmap: dict[str, str] = {}
                if isinstance(fields, list):
                    for item in fields:
                        if isinstance(item, dict) and item.get("label") and item.get("value"):
                            lbl = str(item["label"]).strip().lower()
                            if lbl not in fmap:
                                fmap[lbl] = str(item["value"]).strip()
                med = " ".join(
                    fmap.get(k, "")
                    for k in ("medium", "classification", "object type", "type", "technique", "materials")
                ).strip()
                if not _PAINTING_RE.search(med):
                    continue
                if _EXCLUDE_MEDIA_RE.search(med) and not re.search(r"\b(?:oil|tempera|acrylic|gouache|watercolor|watercolour|pastel)\s+on\b", med, re.I):
                    continue
                date_str = fmap.get("date") or fmap.get("dated") or fmap.get("year") or ""
                years = [int(y) for y in _YEAR_RE.findall(date_str)]
                latest_y = max(years) if years else None
                earliest_y = min(years) if years else None
                # Keep pre-1946 paintings (or undated paintings that carry a credit line / provenance)
                if latest_y is not None and latest_y > 1945:
                    continue
                if latest_y is None and not (fmap.get("credit line") or fmap.get("provenance") or fmap.get("attribution")):
                    continue

                m_name = (museum_name or "").strip()
                h_id = _slug_holder(m_name)
                batch.append((earliest_y, latest_y, h_id, m_name, m_name, acc_ref or "", rid))
                if len(batch) >= 2000:
                    _apply_museum_promote_batch(pg, batch)
                    stats["open_paintings_promoted"] += len(batch)
                    batch.clear()
            if batch:
                _apply_museum_promote_batch(pg, batch)
                stats["open_paintings_promoted"] += len(batch)
                batch.clear()

        pg.commit()
        print(
            f"[promote] Promoted {stats['open_paintings_promoted']:,} pre-1946 open-museum paintings "
            f"in {time.monotonic()-t1:.1f}s"
        )

        # Ensure OCR queue partial index exists on existing databases too
        pg.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_vs_records_ocr
            ON verso_serve.records (id)
            WHERE (body->'fields' @> '[{"label": "OCR adapter"}]'::jsonb)
            """
        )
        _refresh_config_cache(pg)
        pg.commit()
        pg.autocommit = True
        pg.execute("ANALYZE verso_serve.records, verso_serve.numbers, verso_serve.works, verso_serve.config_cache")

    print(f"[promote] DONE: {stats} in {time.monotonic()-t0:.1f}s")
    return stats


def _apply_museum_promote_batch(pg: psycopg.Connection, batch: list[tuple[Any, ...]]) -> None:
    with pg.cursor() as cur:
        cur.executemany(
            """
            UPDATE verso_serve.works
            SET is_work = TRUE,
                min_year = COALESCE(min_year, %s),
                max_year = COALESCE(max_year, %s),
                held_now = CASE WHEN %s <> '' THEN TRUE ELSE held_now END,
                held_id = CASE WHEN held_id = '' THEN %s ELSE held_id END,
                held_name = CASE WHEN held_name = '' THEN %s ELSE held_name END,
                primary_place_name = CASE WHEN primary_place_name = '' THEN %s ELSE primary_place_name END,
                search_vec = search_vec || setweight(to_tsvector('simple', coalesce(%s, '') || ' ' || coalesce(%s, '')), 'B')
            WHERE id = %s
            """,
            [(ey, ly, hid, hid, mn, mn, mn, ref, rid) for ey, ly, hid, mn, _mn2, ref, rid in batch],
        )


def upsert_dhm_linz_jsonl(dsn: str, jsonl_path: Path) -> None:
    """Upsert parsed DHM Sonderauftrag Linz JSONL rows into verso_serve (records, numbers, works)."""
    from deployment.provenance.provenance_sources import dhm_databases as dhm

    t0 = time.monotonic()
    upserted = 0
    with psycopg.connect(dsn, autocommit=False) as pg:
        for line in jsonl_path.open("r", encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            raw_id = str(row.get("record_id") or row.get("id") or "").strip()
            if not raw_id:
                continue
            rid = raw_id if raw_id.startswith("dhm-linz:") else f"dhm-linz:{raw_id}"
            title = str(row.get("title_verbatim") or row.get("title") or f"Sonderauftrag Linz {raw_id}").strip()
            artist = str(row.get("artist_verbatim") or row.get("artist") or "").strip()
            fields: list[dict[str, str]] = []
            for key, lbl in (
                ("linz_no", "Linz no."),
                ("munich_no", "Munich no."),
                ("object_type_verbatim", "Object type"),
                ("material_verbatim", "Material"),
                ("dimensions_verbatim", "Dimensions"),
                ("date_created_verbatim", "Date"),
                ("seller_verbatim", "Seller"),
                ("consignor_verbatim", "Consignor"),
                ("intermediary_verbatim", "Intermediary"),
                ("former_owner_verbatim", "Former owner"),
                ("acquisition_date_verbatim", "Acquisition date"),
                ("acquisition_mode_verbatim", "Acquisition mode"),
                ("purchase_price_verbatim", "Purchase price"),
                ("current_location_verbatim", "Current location"),
                ("provenance_verbatim", "Provenance"),
                ("remarks_verbatim", "Remarks"),
            ):
                val = str(row.get(key) or "").strip()
                if val:
                    fields.append({"label": lbl, "value": val})

            numbers: list[dict[str, str]] = []
            linz_norm = row.get("linz_no_norm") or dhm.normalize_number(row.get("linz_no"))
            munich_norm = row.get("munich_no_norm") or dhm.normalize_number(row.get("munich_no"))
            if linz_norm:
                numbers.append({"kind": "linz", "norm": str(linz_norm), "verbatim": str(row.get("linz_no") or linz_norm), "how": "stated"})
            if munich_norm:
                numbers.append({"kind": "munich", "norm": str(munich_norm), "verbatim": str(row.get("munich_no") or munich_norm), "how": "stated"})

            source = {
                "name": 'Deutsches Historisches Museum, database "Sonderauftrag Linz"',
                "ref": str(row.get("linz_no") or raw_id),
                "url": str(row.get("source_url") or f"{dhm.LINZ_BASE}?{raw_id}"),
                "licence": dhm.DHM_TERMS,
            }
            body = {
                "id": rid,
                "kind": "dhm_linz",
                "kind_label": "DHM Sonderauftrag Linz",
                "title": title,
                "artist": artist,
                "source": source,
                "fields": fields,
                "numbers": numbers,
                "compare": {
                    "title": [title],
                    **({"artist": [artist]} if artist else {}),
                    **({"linz": [str(linz_norm)]} if linz_norm else {}),
                    **({"munich": [str(munich_norm)]} if munich_norm else {}),
                },
                "images": [],
                "reading": [],
            }
            search_text = " ".join([title, artist, rid, source["ref"], " ".join(f["value"] for f in fields)])
            pg.execute(
                """
                INSERT INTO verso_serve.records (id, kind, kind_label, title, artist, source, thumb, has_image, picture_file, body, search_vec)
                VALUES (%s, 'dhm_linz', 'DHM Sonderauftrag Linz', %s, %s, %s::jsonb, NULL, FALSE, '', %s::jsonb, to_tsvector('simple', %s))
                ON CONFLICT (id) DO UPDATE SET
                    title = EXCLUDED.title, artist = EXCLUDED.artist, source = EXCLUDED.source,
                    body = EXCLUDED.body, search_vec = EXCLUDED.search_vec
                """,
                (rid, title, artist, json.dumps(source, ensure_ascii=False), json.dumps(body, ensure_ascii=False), search_text),
            )
            for num in numbers:
                pg.execute(
                    """
                    INSERT INTO verso_serve.numbers (record_id, kind, norm, verbatim, how)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (record_id, kind, norm) DO NOTHING
                    """,
                    (rid, num["kind"], num["norm"], num["verbatim"], num["how"]),
                )
            refs = [{"kind": n["kind"], "value": n["norm"], "label": n["kind"].capitalize()} for n in numbers[:3]]
            pg.execute(
                """
                INSERT INTO verso_serve.works (
                    id, is_work, title, artist, primary_kind, kind_label, record_ids, source_kinds, refs, search_vec
                )
                VALUES (%s, TRUE, %s, %s, 'dhm_linz', 'DHM Sonderauftrag Linz', ARRAY[%s], ARRAY['dhm_linz'], %s::jsonb, to_tsvector('simple', %s))
                ON CONFLICT (id) DO UPDATE SET
                    title = EXCLUDED.title, artist = EXCLUDED.artist, refs = EXCLUDED.refs, search_vec = EXCLUDED.search_vec
                """,
                (rid, title, artist, rid, json.dumps(refs, ensure_ascii=False), search_text),
            )
            upserted += 1
        _refresh_config_cache(pg)
        pg.commit()
    print(f"[upsert-dhm-linz] Upserted {upserted:,} DHM Linz records in {time.monotonic()-t0:.1f}s")


def build_actor_network_and_seed(dsn: str) -> dict[str, int]:
    """Ensure claim/authority/legal tables exist, materialize source-attributed actor & ERR claims,
    and seed curated Legal Corpus + Getty/GND authority identifiers."""
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    from services.verso import actor_network as ANET
    from services.verso import authorities as AUTH

    t0 = time.monotonic()
    schema_sql = SCHEMA_SQL.read_text(encoding="utf-8")
    with psycopg.connect(dsn, autocommit=False) as pg:
        # Apply full idempotent DDL so existing verso_dev DBs get new tables & indexes cleanly
        pg.execute(schema_sql)
        pg.execute(
            "TRUNCATE verso_serve.event_parties, verso_serve.event_subjects, verso_serve.event_claims, "
            "verso_serve.actor_kinds, verso_serve.authority_links, verso_serve.actors, verso_serve.claim_evidence CASCADE"
        )
        pg.commit()

        ev_rows: dict[str, tuple[Any, ...]] = {}
        actor_rows: dict[str, tuple[Any, ...]] = {}
        ak_rows: dict[tuple[str, str, str], tuple[Any, ...]] = {}
        clm_rows: dict[str, tuple[Any, ...]] = {}
        sub_rows: dict[tuple[str, str], tuple[Any, ...]] = {}
        pty_rows: dict[str, tuple[Any, ...]] = {}

        scanned = 0
        with pg.cursor(name="actor_extract_cur") as cur:
            cur.itersize = 5000
            cur.execute(
                """
                SELECT body
                FROM verso_serve.records
                WHERE kind IN (
                    'err_card', 'card', 'dhm_linz', 'goering_record', 'notice',
                    'ruling', 'report', 'commission_ruling',
                    'knoedler', 'belgium_looted', 'agorha_rama', 'agorha_rothschild', 'agorha_asian_art'
                )
                """
            )
            for (body_raw,) in cur:
                scanned += 1
                body = body_raw if isinstance(body_raw, dict) else json.loads(body_raw)
                bundle = ANET.extract_record_claims(body)
                for e in bundle["evidence"]:
                    ev_rows[e["id"]] = (
                        e["id"], e["record_id"], e["source_family"], e["source_revision"],
                        e["locator"], e["reader"], e["reading"], e["reading_sha256"],
                        e["graph_public"], e["public_excerpt"],
                    )
                for a in bundle["actors"]:
                    actor_rows.setdefault(a["id"], (a["id"], a["label"], a["entity_kind"]))
                for ak in bundle["actor_kinds"]:
                    ak_rows[(ak["actor_id"], ak["kind"], ak["evidence_id"])] = (
                        ak["actor_id"], ak["kind"], ak["evidence_id"]
                    )
                for c in bundle["events"]:
                    clm_rows[c["id"]] = (
                        c["id"], c["evidence_id"], c["kind"], c["stance"], c["duress"],
                        c["attributed_to"], c["date_words"], c["y0"], c["y1"], c["source_order"],
                    )
                for s in bundle["subjects"]:
                    sub_rows[(s["event_id"], s["subject_key"])] = (
                        s["event_id"], s["subject_key"], s["evidence_id"], s["description"],
                        s["unit"], s["quantity_min"], s["quantity_max"],
                    )
                for p in bundle["parties"]:
                    pty_rows[p["id"]] = (
                        p["id"], p["event_id"], p["subject_key"], p["actor_id"], p["place_id"],
                        p["role"], p["written"], p["stance"], p["evidence_id"],
                    )

        print(
            f"[actor-net] Extracted from {scanned:,} records: "
            f"{len(actor_rows):,} actors, {len(clm_rows):,} events, {len(pty_rows):,} parties ({time.monotonic()-t0:.1f}s)"
        )

        # Deduplicate evidence on unique constraint (record_id, source_revision, locator, reader, reading_sha256)
        dedup_ev_keys: set[tuple[str, str, str, str, str]] = set()
        valid_ev_ids: set[str] = set()
        with pg.cursor().copy(
            "COPY verso_serve.claim_evidence (id, record_id, source_family, source_revision, locator, reader, reading, reading_sha256, graph_public, public_excerpt) FROM STDIN"
        ) as cp:
            for row in ev_rows.values():
                uk = (row[1], row[3], row[4], row[5], row[7])
                if uk in dedup_ev_keys:
                    continue
                dedup_ev_keys.add(uk)
                valid_ev_ids.add(row[0])
                cp.write_row(row)

        with pg.cursor().copy("COPY verso_serve.actors (id, label, entity_kind) FROM STDIN") as cp:
            for row in actor_rows.values():
                cp.write_row(row)

        with pg.cursor().copy("COPY verso_serve.actor_kinds (actor_id, kind, evidence_id) FROM STDIN") as cp:
            for row in ak_rows.values():
                if row[2] in valid_ev_ids:
                    cp.write_row(row)

        valid_clm_ids: set[str] = set()
        with pg.cursor().copy(
            "COPY verso_serve.event_claims (id, evidence_id, kind, stance, duress, attributed_to, date_words, y0, y1, source_order) FROM STDIN"
        ) as cp:
            for row in clm_rows.values():
                if row[1] in valid_ev_ids:
                    valid_clm_ids.add(row[0])
                    cp.write_row(row)

        with pg.cursor().copy(
            "COPY verso_serve.event_subjects (event_id, subject_key, evidence_id, description, unit, quantity_min, quantity_max) FROM STDIN"
        ) as cp:
            for row in sub_rows.values():
                if row[0] in valid_clm_ids and row[2] in valid_ev_ids:
                    cp.write_row(row)

        with pg.cursor().copy(
            "COPY verso_serve.event_parties (id, event_id, subject_key, actor_id, place_id, role, written, stance, evidence_id) FROM STDIN"
        ) as cp:
            for row in pty_rows.values():
                if row[1] in valid_clm_ids and row[8] in valid_ev_ids:
                    cp.write_row(row)

        pg.commit()
        seed_counts = AUTH.seed_legal_and_authorities_pg(pg)
        pg.commit()
        pg.autocommit = True
        pg.execute(
            "ANALYZE verso_serve.claim_evidence, verso_serve.actors, verso_serve.actor_kinds, "
            "verso_serve.event_claims, verso_serve.event_subjects, verso_serve.event_parties, "
            "verso_serve.authorities, verso_serve.authority_labels, verso_serve.authority_links, "
            "verso_serve.legal_documents, verso_serve.legal_passages"
        )

    out = {
        "scanned_records": scanned,
        "actors": len(actor_rows),
        "events": len(valid_clm_ids),
        "parties": len(pty_rows),
        **seed_counts,
    }
    print(f"[actor-net] DONE: {out} in {time.monotonic()-t0:.1f}s")
    return out


def refresh_cache_only(dsn: str) -> None:
    """Recompute config_cache (works_config, default_filter_summary, default_timeline) without reloading data."""
    t0 = time.monotonic()
    with psycopg.connect(dsn, autocommit=False) as pg:
        pg.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_vs_records_ocr
            ON verso_serve.records (id)
            WHERE (body->'fields' @> '[{"label": "OCR adapter"}]'::jsonb)
            """
        )
        _refresh_config_cache(pg)
        pg.commit()
    print(f"[refresh-cache] Refreshed config_cache in {time.monotonic()-t0:.1f}s")


def main() -> None:
    parser = argparse.ArgumentParser(description="Load or incrementally update Verso PostgreSQL serving tables.")
    parser.add_argument("--dsn", required=True, help="PostgreSQL DSN (e.g. postgresql://user:pass@127.0.0.1:5433/verso_dev)")
    parser.add_argument("--data-dir", type=Path, help="Export directory containing records.sqlite, places.sqlite, findings.json")
    parser.add_argument("--upsert-ocr-jsonl", type=Path, nargs="+", help="One or more bulk_extract_vlm.py JSONLs to merge onto cards")
    parser.add_argument("--upsert-lostart-jsonl", type=Path, help="Harvested LostArt.de JSONL to upsert into verso_serve")
    parser.add_argument("--upsert-heidelberg-jsonl", type=Path, help="OCR-extracted Heidelberg German Sales JSONL to upsert into verso_serve")
    parser.add_argument("--upsert-dhm-linz-jsonl", type=Path, help="Parsed DHM Sonderauftrag Linz JSONL to upsert into verso_serve")
    parser.add_argument("--promote-sources", action="store_true", help="Promote rulings/reports and pre-1946 open-museum paintings into verso_serve.works")
    parser.add_argument("--build-actor-network", action="store_true", help="Materialize source-attributed actor/ERR network & seed legal corpus + Getty/GND authorities")
    parser.add_argument("--refresh-cache", action="store_true", help="Recompute config_cache (works_config, default_filter_summary, default_timeline)")
    args = parser.parse_args()

    if args.data_dir:
        load_full(args.dsn, args.data_dir)
    if args.upsert_ocr_jsonl:
        upsert_ocr_jsonl(args.dsn, args.upsert_ocr_jsonl)
    if args.upsert_lostart_jsonl:
        upsert_lostart_jsonl(args.dsn, args.upsert_lostart_jsonl)
    if args.upsert_heidelberg_jsonl:
        upsert_heidelberg_jsonl(args.dsn, args.upsert_heidelberg_jsonl)
    if args.upsert_dhm_linz_jsonl:
        upsert_dhm_linz_jsonl(args.dsn, args.upsert_dhm_linz_jsonl)
    if args.promote_sources:
        promote_sources(args.dsn)
    if args.build_actor_network:
        build_actor_network_and_seed(args.dsn)
    if args.refresh_cache and not args.promote_sources:
        refresh_cache_only(args.dsn)
    if not any((
        args.data_dir, args.upsert_ocr_jsonl, args.upsert_lostart_jsonl,
        args.upsert_heidelberg_jsonl, args.upsert_dhm_linz_jsonl,
        args.promote_sources, args.build_actor_network, args.refresh_cache,
    )):
        parser.error("Provide at least one action flag.")


if __name__ == "__main__":
    main()
