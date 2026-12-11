"""Direct PostgreSQL serving backend for Verso (``VERSO_PG_DSN``).

Serves every Verso workbench, map, network, findings, leads, dossier, Research Case
shortlist, and OCR review endpoint straight from PostgreSQL (``verso_serve`` +
``verso_app``) using a connection pool — zero startup warmup, low memory footprint,
and sub-50ms indexed queries.
"""
from __future__ import annotations

import collections
import csv
import io
import json
import mimetypes
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Optional

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from . import findings as PF
from . import ocr_review as OCR
from . import workbench as W
from . import workfile as WF_FILE
from . import workfilter as WF

import unicodedata

_NET_CACHE_LOCK = threading.Lock()
_NET_INFLIGHT: dict[tuple[Any, ...], threading.Lock] = {}
_EXTRA_FOLD = str.maketrans({"ß": "ss", "æ": "ae", "œ": "oe", "ø": "o", "ł": "l", "đ": "d", "ı": "i"})
_HIGHLIGHT_START = "\u0002"
_HIGHLIGHT_END = "\u0003"


def _fold_text(s: str) -> str:
    """Fold European diacritics and case to mirror ``verso_serve.fold_text(text)``."""
    low = (s or "").lower().translate(_EXTRA_FOLD)
    norm = unicodedata.normalize("NFKD", low)
    return "".join(ch for ch in norm if not unicodedata.combining(ch))


def _query_terms(q: str) -> list[str]:
    """Folded alphanumeric tokens from user search text."""
    return re.findall(r"[0-9a-z]+", _fold_text(q))[:10]


def _parse_tsquery(q: str) -> str:
    """Turn free text into a safe accent-folded simple tsquery string.

    Short 1-2 character connector words (e.g. 'de', 'of', 'la', 'du') are matched
    exactly so multi-word queries like 'Jeu de Paume' do not scan every 'de*' lexeme.
    """
    tokens = _query_terms(q)
    if not tokens:
        return ""
    last_i = len(tokens) - 1
    parts: list[str] = []
    for i, t in enumerate(tokens):
        if len(t) >= 3 or (i == last_i and len(tokens) == 1 and len(t) >= 2):
            parts.append(f"{t}:*")
        else:
            parts.append(t)
    return " & ".join(parts)


def _highlight_snippet(text: str, terms: list[str], *, max_len: int = 175) -> str:
    """Extract a clean window around the best query match and mark hits with \\u0002...\\u0003."""
    clean = " ".join((text or "").split()).strip()
    if not clean or not terms:
        return ""
    folded = _fold_text(clean)
    # Build character mapping from folded string back to original (usually 1:1 except ß/æ/œ)
    hit_pos = -1
    for t in terms:
        if len(t) < 2 and len(terms) > 1:
            continue
        idx = folded.find(t)
        if idx >= 0 and (hit_pos < 0 or idx < hit_pos):
            hit_pos = idx
    if hit_pos < 0:
        return ""

    # Slice a readable window around hit_pos so the matched term lands on line 1 even under 2-line clamps
    start = max(0, hit_pos - 24)
    end = min(len(clean), start + min(max_len, 130))
    if start > 0:
        sp = clean.find(" ", start, min(len(clean), start + 18))
        if sp > 0:
            start = sp + 1
    if end < len(clean):
        sp = clean.rfind(" ", max(start + 20, end - 20), end)
        if sp > start + 20:
            end = sp
    window = clean[start:end].strip()
    if not window:
        return ""

    # Highlight every matching term (case + diacritic insensitive) inside the window
    w_fold = _fold_text(window)
    # Only apply index-aligned marking when lengths match (99.9% of strings); fallback to plain regex
    spans: list[tuple[int, int]] = []
    if len(w_fold) == len(window):
        for t in sorted(set(terms), key=len, reverse=True):
            if not t:
                continue
            pos = 0
            while True:
                i = w_fold.find(t, pos)
                if i < 0:
                    break
                # Match whole word or word prefix
                if i == 0 or not w_fold[i - 1].isalnum():
                    end_i = i + len(t)
                    while end_i < len(w_fold) and w_fold[end_i].isalnum():
                        end_i += 1
                    spans.append((i, end_i))
                pos = i + len(t)
    else:
        pat = re.compile("|".join(re.escape(t) for t in sorted(set(terms), key=len, reverse=True) if t), re.I)
        for m in pat.finditer(window):
            spans.append((m.start(), m.end()))

    if spans:
        spans.sort()
        merged: list[tuple[int, int]] = []
        for s_i, e_i in spans:
            if merged and s_i <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e_i))
            else:
                merged.append((s_i, e_i))
        parts: list[str] = []
        cursor = 0
        for s_i, e_i in merged:
            parts.append(window[cursor:s_i])
            parts.append(f"{_HIGHLIGHT_START}{window[s_i:e_i]}{_HIGHLIGHT_END}")
            cursor = e_i
        parts.append(window[cursor:])
        marked_win = "".join(parts)
    else:
        marked_win = window

    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(clean) else ""
    return f"{prefix}{marked_win}{suffix}"


def _build_work_match(row: dict[str, Any], terms: list[str], *, exact: bool = False) -> dict[str, str] | None:
    """Return ``{where, kind_label, snippet}`` showing why a work matched the search query."""
    if not terms:
        return None
    klabel = str(row.get("kind_label") or row.get("primary_kind") or "Record")
    if exact:
        nums = str(row.get("search_numbers") or "")
        snip = _highlight_snippet(nums, terms, max_len=120) or f"{_HIGHLIGHT_START}{row.get('id', '')}{_HIGHLIGHT_END}"
        return {"where": "Identifier", "kind_label": klabel, "snippet": snip}
    # Check richest non-obvious provenance fields first so researcher sees *why* a dealer/owner/note matched
    candidates = [
        ("Dealer / Actor", str(row.get("search_actors") or "")),
        ("Identifier", str(row.get("search_numbers") or "")),
        ("Provenance", str(row.get("search_provenance") or "")),
        ("Artist", str(row.get("artist") or "")),
        ("Place", " · ".join(filter(None, [str(row.get("primary_place_name") or ""), str(row.get("held_name") or "")]))),
        ("Title", str(row.get("title") or "")),
    ]
    for where_lbl, txt in candidates:
        if not txt:
            continue
        snip = _highlight_snippet(txt, terms, max_len=175)
        if snip:
            if where_lbl == "Provenance" and "ocr" in _fold_text(snip):
                where_lbl = "Machine reading of the card"
            return {"where": where_lbl, "kind_label": klabel, "snippet": snip}
    return None


class PgDatabase:
    """Thin wrapper around a psycopg ConnectionPool hardened for multi-user scale."""

    def __init__(self, dsn: str, *, min_size: int = 4, max_size: int | None = None):
        self.dsn = dsn
        pool_max = max_size if max_size is not None else max(8, int(os.environ.get("VERSO_PG_POOL_MAX", "20")))
        stmt_ms = max(2000, int(os.environ.get("VERSO_PG_STATEMENT_TIMEOUT_MS", "15000")))
        self.pool = ConnectionPool(
            conninfo=dsn,
            min_size=min(min_size, pool_max),
            max_size=pool_max,
            timeout=15.0,
            max_idle=300.0,
            kwargs={
                "row_factory": dict_row,
                "autocommit": True,
                "options": f"-c statement_timeout={stmt_ms}",
            },
            open=True,
        )

    def close(self) -> None:
        self.pool.close()


class PgRecordStore:
    """PostgreSQL implementation matching ``workbench.RecordStore``."""

    is_pg = True

    def __init__(self, db: PgDatabase):
        self.pg = db
        self._meta_cache: dict[str, str] | None = None

    def available(self) -> bool:
        return True

    def meta(self) -> dict[str, Any]:
        if self._meta_cache is None:
            with self.pg.pool.connection() as conn:
                rows = conn.execute("SELECT key, value FROM verso_serve.meta WHERE key NOT LIKE 'places:%'").fetchall()
                self._meta_cache = {r["key"]: r["value"] for r in rows}
        return dict(self._meta_cache)

    def row(self, r: dict[str, Any], why: dict[str, Any] | None = None) -> dict[str, Any]:
        src = r.get("source") or {}
        if isinstance(src, str):
            src = json.loads(src)
        thumb = r.get("thumb")
        if isinstance(thumb, str):
            thumb = json.loads(thumb)
        out: dict[str, Any] = {
            "id": r["id"],
            "kind": r["kind"],
            "kind_label": r.get("kind_label") or r["kind"],
            "title": r.get("title") or "",
            "artist": r.get("artist") or "",
            "source": src,
            "thumb": thumb,
        }
        if why is not None:
            out["why"] = why
        return out

    def body(self, record_id: str) -> dict[str, Any] | None:
        with self.pg.pool.connection() as conn:
            row = conn.execute("SELECT body FROM verso_serve.records WHERE id = %s", (record_id,)).fetchone()
            if not row:
                return None
            b = row["body"]
            return b if isinstance(b, dict) else json.loads(b)

    def findings_of(self, record_id: str) -> list[str]:
        with self.pg.pool.connection() as conn:
            rows = conn.execute(
                "SELECT DISTINCT finding FROM verso_serve.finding_records WHERE record_id = %s",
                (record_id,),
            ).fetchall()
            return [r["finding"] for r in rows]

    def records_of_finding(self, finding: str) -> list[str]:
        with self.pg.pool.connection() as conn:
            rows = conn.execute(
                "SELECT record_id FROM verso_serve.finding_records WHERE finding = %s ORDER BY position",
                (finding,),
            ).fetchall()
            return [r["record_id"] for r in rows]

    def records_by_number(self, kind: str, norm: str, *, limit: int = 25) -> list[dict[str, Any]]:
        with self.pg.pool.connection() as conn:
            rows = conn.execute(
                """
                SELECT DISTINCT r.id, r.kind, r.kind_label, r.title, r.artist, r.source, r.thumb
                FROM verso_serve.numbers n
                JOIN verso_serve.records r ON r.id = n.record_id
                WHERE n.kind = %s AND n.norm = %s
                LIMIT %s
                """,
                (kind, norm, limit),
            ).fetchall()
            return [self.row(r) for r in rows]

    def titles(self, ids: Iterable[str]) -> dict[str, dict[str, Any]]:
        id_list = list(dict.fromkeys(ids))
        if not id_list:
            return {}
        with self.pg.pool.connection() as conn:
            rows = conn.execute(
                "SELECT id, kind, kind_label, title, artist, source, thumb FROM verso_serve.records WHERE id = ANY(%s)",
                (id_list,),
            ).fetchall()
            return {r["id"]: self.row(r) for r in rows}

    def _links(self, record: dict[str, Any]) -> list[dict[str, Any]]:
        groups: list[dict[str, Any]] = []
        seen: set[tuple[str, str, bool]] = set()
        rid = record["id"]
        with self.pg.pool.connection() as conn:
            for n in record.get("numbers") or []:
                if n.get("kind") not in W.LINKING or n.get("how") == "link":
                    continue
                rows = conn.execute(
                    """
                    SELECT n.verbatim, n.how, r.id, r.kind, r.kind_label, r.title, r.artist, r.source, r.thumb
                    FROM verso_serve.numbers n
                    JOIN verso_serve.records r ON r.id = n.record_id
                    WHERE n.kind = %s AND n.norm = %s AND n.record_id <> %s AND n.how <> 'link'
                    ORDER BY CASE r.kind WHEN 'notice' THEN 0 WHEN 'card' THEN 1 WHEN 'wikidata' THEN 2 ELSE 3 END, r.id
                    LIMIT 100
                    """,
                    (n["kind"], n["norm"], rid),
                ).fetchall()
                for machine in (False, True):
                    key = (n["kind"], n["norm"], machine)
                    if key in seen:
                        continue
                    part = [r for r in rows if ((r["how"] == "machine" or n["how"] == "machine") == machine)]
                    if not part:
                        continue
                    seen.add(key)
                    unique = list({r["id"]: r for r in part}.values())
                    groups.append({
                        "key": f"{n['kind']}:{n['norm']}:{'m' if machine else 's'}",
                        "kind": n["kind"],
                        "number": n["verbatim"],
                        "total": len(unique),
                        "machine": machine,
                        "title": f"Same {W.number_name(n['kind'])}: {n['verbatim']}",
                        "note": n.get("sentence"),
                        "own_how": W.HOW_WORDS.get(n["how"], n["how"]),
                        "items": [
                            self.row(r, {"type": "link", "verbatim": r["verbatim"], "how": r["how"], "how_words": W.HOW_WORDS.get(r["how"], r["how"])})
                            for r in unique[: W.GROUP_LIMIT]
                        ],
                    })
            confirmed = conn.execute(
                "SELECT a, b, kind, label FROM verso_serve.confirmed WHERE a = %s OR b = %s",
                (rid, rid),
            ).fetchall()
            for kind in sorted({c["kind"] for c in confirmed}):
                ids = [c["b"] if c["a"] == rid else c["a"] for c in confirmed if c["kind"] == kind]
                label = next(c["label"] for c in confirmed if c["kind"] == kind)
                found = self.titles(ids)
                items = [
                    {**found[i], "why": {"type": "link", "verbatim": None, "how": "link", "how_words": label}}
                    for i in ids if i in found
                ]
                groups.append({
                    "key": f"confirmed:{kind}",
                    "kind": kind,
                    "number": None,
                    "total": len(items),
                    "machine": False,
                    "note": None,
                    "own_how": None,
                    "title": "Confirmed photo link" if kind == "photo" else "Ledger entry a museum cites",
                    "label": label,
                    "items": items,
                })
        return groups

    def record(self, record_id: str) -> dict[str, Any] | None:
        rec = self.body(record_id)
        if rec is None:
            return None
        return {**rec, "links": self._links(rec), "findings": self.findings_of(record_id), "meta": self.meta()}

    def search(self, q: str, *, kind: str = "", offset: int = 0, limit: int = 25) -> dict[str, Any]:
        q_clean = (q or "").strip()
        wanted = W.parse_query(q_clean)
        # Keep the full prefixed query (e.g. "MNR 234" -> "mnr:* & 234:*") instead of bare "234:*"
        # so number queries do not dump thousands of unrelated bare-digit text hits.
        tsq = _parse_tsquery(q_clean)
        terms = _query_terms(q_clean)
        fold_q = _fold_text(q_clean)
        numbers: list[dict[str, Any]] = []
        skip_ids: list[str] = []
        fuzzy_used = False

        with self.pg.pool.connection() as conn:
            has_snippet_col = bool(
                conn.execute(
                    "SELECT 1 FROM information_schema.columns WHERE table_schema='verso_serve' AND table_name='records' AND column_name='search_snippet'"
                ).fetchone()
            )
            snip_sel = ", r.search_snippet" if has_snippet_col else ", ''::text AS search_snippet"

            if offset == 0 and wanted["value"]:
                n_clauses = ["n.norm = %s", "n.how <> 'link'"]
                n_params: list[Any] = [wanted["value"]]
                if wanted["kind"]:
                    n_clauses.append("n.kind = %s")
                    n_params.append(wanted["kind"])
                if kind:
                    n_clauses.append("r.kind = %s")
                    n_params.append(kind)
                n_params.append(W.NUMBER_LIMIT)
                nrows = conn.execute(
                    f"""
                    SELECT DISTINCT ON (r.id) r.id, r.kind, r.kind_label, r.title, r.artist, r.source, r.thumb,
                           n.kind AS nkind, n.verbatim, n.how{snip_sel}
                    FROM verso_serve.numbers n
                    JOIN verso_serve.records r ON r.id = n.record_id
                    WHERE {' AND '.join(n_clauses)}
                    LIMIT %s
                    """,
                    n_params,
                ).fetchall()
                for r in nrows:
                    numbers.append(self.row(r, {"type": "number", "kind": r["nkind"], "verbatim": r["verbatim"], "how": r["how"]}))
                skip_ids = [r["id"] for r in numbers]

            clauses: list[str] = []
            params: list[Any] = []
            if tsq:
                clauses.append("r.search_vec @@ to_tsquery('simple', %s)")
                params.append(tsq)
            if kind:
                clauses.append("r.kind = %s")
                params.append(kind)
            if skip_ids:
                clauses.append("NOT (r.id = ANY(%s))")
                params.append(skip_ids)

            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            # Single-pass grouped count by kind replaces separate count(*) + GROUP BY kind queries
            counts_rows = conn.execute(
                f"SELECT r.kind, count(*) AS n FROM verso_serve.records r {where} GROUP BY r.kind",
                params,
            ).fetchall()
            counts = {r["kind"]: int(r["n"]) for r in counts_rows}
            total = sum(counts.values())

            # Curated archival/museum dossiers gently outrank raw auction catalog lots on score ties
            quality_boost = (
                "(CASE WHEN r.has_image THEN 0.08 ELSE 0 END) + "
                "(CASE WHEN r.kind IN ('notice','card','museum','err_card','dhm_linz','diplomatie_209sup','rijksmuseum_lido','ruling','commission_ruling') "
                "THEN 0.06 ELSE 0 END)"
            )
            if tsq:
                order = f"ORDER BY (ts_rank_cd(r.search_vec, to_tsquery('simple', %s), 32) + {quality_boost}) DESC, r.id"
                q_params = list(params) + [tsq, limit, offset]
            else:
                order = "ORDER BY r.has_image DESC, r.title, r.id"
                q_params = list(params) + [limit, offset]

            rows = conn.execute(
                f"SELECT r.id, r.kind, r.kind_label, r.title, r.artist, r.source, r.thumb{snip_sel} "
                f"FROM verso_serve.records r {where} {order} LIMIT %s OFFSET %s",
                q_params,
            ).fetchall()

            # Automatic typo fallback when strict lexical search finds < 3 results
            if total < 3 and offset == 0 and len(fold_q) >= 4 and len(terms) <= 3 and has_snippet_col:
                f_rows: list[dict[str, Any]] = []
                # 1. Fast actor-dictionary spell correction (~50ms) -> indexed search_vec
                arow = conn.execute(
                    """
                    SELECT label, similarity(verso_serve.fold_text(label), %s) AS sim
                    FROM verso_serve.actors
                    WHERE verso_serve.fold_text(label) %% %s
                    ORDER BY sim DESC LIMIT 1
                    """,
                    (fold_q, fold_q),
                ).fetchone()
                if arow and float(arow["sim"]) >= 0.42:
                    corr_terms = _query_terms(str(arow["label"]))
                    best_tok = max(corr_terms, key=lambda t: len(set(t) & set(fold_q))) if corr_terms else ""
                    if best_tok:
                        c_clauses = ["r.search_vec @@ to_tsquery('simple', %s)"]
                        c_params: list[Any] = [f"{best_tok}:*"]
                        if kind:
                            c_clauses.append("r.kind = %s")
                            c_params.append(kind)
                        if skip_ids:
                            c_clauses.append("NOT (r.id = ANY(%s))")
                            c_params.append(skip_ids)
                        f_rows = conn.execute(
                            f"""
                            SELECT r.id, r.kind, r.kind_label, r.title, r.artist, r.source, r.thumb{snip_sel}
                            FROM verso_serve.records r
                            WHERE {' AND '.join(c_clauses)}
                            ORDER BY ts_rank_cd(r.search_vec, to_tsquery('simple', %s), 32) DESC, r.has_image DESC, r.id
                            LIMIT %s
                            """,
                            c_params + [f"{best_tok}:*", limit],
                        ).fetchall()
                # 2. High-threshold bounded artist/title trigram fallback (~100ms, never scans 75k rows)
                if not f_rows:
                    try:
                        conn.execute("SELECT set_limit(0.45)")
                        cand_ids = [
                            str(x["id"])
                            for x in conn.execute(
                                "SELECT id FROM verso_serve.records WHERE verso_serve.fold_text(left(artist, 200)) %% %s LIMIT 150",
                                (fold_q,),
                            ).fetchall()
                        ]
                        if len(cand_ids) < 5:
                            conn.execute("SELECT set_limit(0.52)")
                            cand_ids.extend(
                                str(x["id"])
                                for x in conn.execute(
                                    "SELECT id FROM verso_serve.records WHERE verso_serve.fold_text(left(title, 200)) %% %s LIMIT 100",
                                    (fold_q,),
                                ).fetchall()
                            )
                    finally:
                        conn.execute("SELECT set_limit(0.30)")
                    cand_ids = list(dict.fromkeys(cand_ids))
                    if cand_ids:
                        f_clauses = ["r.id = ANY(%s)"]
                        f_params = [cand_ids]
                        if kind:
                            f_clauses.append("r.kind = %s")
                            f_params.append(kind)
                        if skip_ids:
                            f_clauses.append("NOT (r.id = ANY(%s))")
                            f_params.append(skip_ids)
                        f_rows = conn.execute(
                            f"""
                            SELECT r.id, r.kind, r.kind_label, r.title, r.artist, r.source, r.thumb{snip_sel}
                            FROM verso_serve.records r
                            WHERE {' AND '.join(f_clauses)}
                            ORDER BY greatest(
                                similarity(verso_serve.fold_text(left(r.title, 200)), %s),
                                similarity(verso_serve.fold_text(left(r.artist, 200)), %s)
                            ) DESC, r.has_image DESC, r.id
                            LIMIT %s
                            """,
                            f_params + [fold_q, fold_q, limit],
                        ).fetchall()
                if f_rows:
                    existing = {r["id"] for r in rows}
                    for fr in f_rows:
                        if fr["id"] not in existing:
                            rows.append(fr)
                            counts[fr["kind"]] = counts.get(fr["kind"], 0) + 1
                    total = sum(counts.values())
                    fuzzy_used = True

        text_items: list[dict[str, Any]] = []
        for r in rows:
            snip = _highlight_snippet(str(r.get("search_snippet") or ""), terms)
            where_lbl = W.TEXT_WORDS.get(r["kind"], "Record")
            if snip:
                where_lbl = "Transcription" if "ocr" in _fold_text(snip) else "Provenance"
            else:
                snip = _highlight_snippet(f"{r.get('artist') or ''} — {r.get('title') or ''}", terms)
            text_items.append(self.row(r, {"type": "text", "where": where_lbl, "snippet": snip}))

        return {
            "q": q,
            "kind": kind,
            "reads_as": W.number_name(wanted["kind"]) if wanted["kind"] else None,
            "fuzzy": fuzzy_used,
            "numbers": numbers,
            "text": text_items,
            "text_total": total,
            "offset": offset,
            "limit": limit,
            "kinds": counts,
            "meta": self.meta(),
        }

    def compare(self, ids: list[str]) -> dict[str, Any]:
        bodies = [self.body(i) for i in ids]
        missing = [i for i, b in zip(ids, bodies) if b is None]
        if missing:
            raise KeyError(missing[0])
        records: list[dict[str, Any]] = bodies  # type: ignore[assignment]
        rows = []
        for key, label in W.ROWS:
            cells = [(r.get("compare") or {}).get(key, []) for r in records]
            state = W.row_state(key, cells)
            if key == "size" and (near := W.sizes_state([r.get("size") or [] for r in records])):
                state = near
            if state != "none":
                shown = cells
                if key == "size":
                    shown = [[words for value in cell for words in WF_FILE.structured_size(value)] for cell in cells]
                rows.append({
                    "key": key,
                    "label": label,
                    "cells": shown,
                    "state": state,
                    "state_words": W.STATE_WORDS[state],
                    "groups": W.cell_groups(key, cells, [r.get("size") or [] for r in records], state),
                })
        chains = [r.get("chain") for r in records]
        years: dict[int | None, list[list[dict[str, Any]]]] = {}
        for column, chain in enumerate(chains):
            for entry in (chain or {}).get("entries", []):
                step = entry.get("step")
                if step:
                    years.setdefault(step.get("year"), [[] for _ in records])[column].append(step)
        timeline = [{"year": y, "cells": years[y]} for y in sorted(y for y in years if y is not None)]
        if None in years:
            timeline.append({"year": None, "cells": years[None]})
        heads = [
            {k: r.get(k) for k in ("id", "kind", "kind_label", "title", "artist", "source", "images", "image_note", "reading", "checks", "numbers")}
            for r in records
        ]
        return {"records": heads, "rows": rows, "timeline": timeline, "chains": [bool(c) for c in chains], "meta": self.meta()}


class PgPlaceStore:
    """PostgreSQL implementation matching ``placemap.PlaceStore`` plus direct SQL network."""

    is_pg = True

    def __init__(self, db: PgDatabase, records: PgRecordStore):
        self.pg = db
        self.records = records
        self._net_cache: dict[tuple[Any, ...], dict[str, Any]] = {}

    def available(self) -> bool:
        return True

    def meta(self) -> dict[str, Any]:
        with self.pg.pool.connection() as conn:
            rows = conn.execute("SELECT key, value FROM verso_serve.meta WHERE key LIKE 'places:%'").fetchall()
            out: dict[str, Any] = {r["key"][7:]: r["value"] for r in rows}
            if "layers" in out and isinstance(out["layers"], str):
                try:
                    out["layers"] = json.loads(out["layers"])
                except Exception:
                    out["layers"] = ["depot", "museum", "owner", "exit"]
            else:
                out["layers"] = ["depot", "museum", "owner", "exit"]
            return out

    def places(self, layers: list[str], start: int | None, end: int | None, undated: bool) -> dict[str, Any]:
        clauses = ["s.status = 'placed'", "s.place_id IS NOT NULL"]
        params: list[Any] = []
        if layers:
            clauses.append("s.layer = ANY(%s)")
            params.append(layers)
        if start is not None or end is not None:
            y_parts = []
            if start is not None:
                y_parts.append("(s.y1 IS NULL OR s.y1 >= %s)")
                params.append(start)
            if end is not None:
                y_parts.append("(s.y0 IS NULL OR s.y0 <= %s)")
                params.append(end)
            yr_cond = " AND ".join(y_parts)
            if undated:
                clauses.append(f"((s.y0 IS NULL AND s.y1 IS NULL) OR ({yr_cond}))")
            else:
                clauses.append(f"((s.y0 IS NOT NULL OR s.y1 IS NOT NULL) AND ({yr_cond}))")
        with self.pg.pool.connection() as conn:
            rows = conn.execute(
                f"""
                SELECT p.id, p.name, p.lat, p.lon, p.country, p.kind, p.qid, p.note,
                       count(DISTINCT s.record_id) AS n
                FROM verso_serve.stops s
                JOIN verso_serve.places p ON p.id = s.place_id
                WHERE {' AND '.join(clauses)}
                GROUP BY p.id
                ORDER BY n DESC, p.name
                """,
                params,
            ).fetchall()
        return {"places": [dict(r) for r in rows], "meta": self.meta()}

    def years(self) -> dict[str, Any]:
        with self.pg.pool.connection() as conn:
            rows = conn.execute(
                """
                SELECT y0 AS year, count(DISTINCT record_id) AS n
                FROM verso_serve.stops
                WHERE status = 'placed' AND y0 IS NOT NULL AND y0 BETWEEN 1500 AND 2030
                GROUP BY y0
                ORDER BY y0
                """
            ).fetchall()
        return {"years": [dict(r) for r in rows]}

    def unresolved(self, limit: int = 40) -> dict[str, Any]:
        with self.pg.pool.connection() as conn:
            rows = conn.execute(
                "SELECT written, layer, status, reason, n FROM verso_serve.unresolved ORDER BY n DESC LIMIT %s",
                (limit,),
            ).fetchall()
        return {"items": [dict(r) for r in rows]}

    def place(
        self, place_id: str, layers: list[str], start: int | None, end: int | None, undated: bool, offset: int, limit: int
    ) -> dict[str, Any] | None:
        with self.pg.pool.connection() as conn:
            p = conn.execute("SELECT * FROM verso_serve.places WHERE id = %s", (place_id,)).fetchone()
            if not p:
                return None
            rows = conn.execute(
                """
                SELECT DISTINCT ON (s.record_id) s.record_id, s.words, s.field, s.date_words, s.layer,
                       r.title, r.artist, r.kind, r.kind_label, r.source, r.thumb
                FROM verso_serve.stops s
                JOIN verso_serve.records r ON r.id = s.record_id
                WHERE s.status = 'placed' AND s.place_id = %s
                LIMIT %s OFFSET %s
                """,
                (place_id, limit, offset),
            ).fetchall()
        return {"place": dict(p), "items": [dict(r) for r in rows]}

    def route(self, record_id: str, leave: list[str]) -> dict[str, Any] | None:
        rec = self.records.body(record_id)
        if rec is None:
            return None
        with self.pg.pool.connection() as conn:
            rows = conn.execute(
                """
                SELECT s.*, p.name, p.lat, p.lon, p.kind AS place_kind, p.country AS place_country
                FROM verso_serve.stops s
                LEFT JOIN verso_serve.places p ON p.id = s.place_id
                WHERE s.record_id = %s
                ORDER BY s.step
                """,
                (record_id,),
            ).fetchall()
        return {"record": rec["id"], "stops": [dict(r) for r in rows]}

    def network(
        self,
        *,
        y0: Optional[int] = None,
        y1: Optional[int] = None,
        layer: Optional[str] = None,
        kind: Optional[str] = None,
        focus: Optional[str] = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Compute directed movement corridors directly in SQL via window LEAD()."""
        cache_key = (y0, y1, layer or "", kind or "", focus or "", limit)
        with _NET_CACHE_LOCK:
            if cache_key in self._net_cache:
                return self._net_cache[cache_key]
            key_lock = _NET_INFLIGHT.setdefault(cache_key, threading.Lock())
            if len(_NET_INFLIGHT) > 256:
                _NET_INFLIGHT.clear()
                _NET_INFLIGHT[cache_key] = key_lock

        with key_lock:
            with _NET_CACHE_LOCK:
                if cache_key in self._net_cache:
                    return self._net_cache[cache_key]
            return self._compute_network(cache_key, y0=y0, y1=y1, layer=layer, kind=kind, focus=focus, limit=limit)

    def _compute_network(
        self,
        cache_key: tuple[Any, ...],
        *,
        y0: Optional[int],
        y1: Optional[int],
        layer: Optional[str],
        kind: Optional[str],
        focus: Optional[str],
        limit: int,
    ) -> dict[str, Any]:

        # Compute LEAD() over ALL stops in step order BEFORE filtering so an unresolved or
        # out-of-window middle stop breaks adjacency rather than fabricating an A -> B edge.
        cond_cur = ["s.status = 'placed'", "s.place_id IS NOT NULL"]
        cond_params: list[Any] = []
        join_rec = ""
        kind_where = ""
        kind_params: list[Any] = []
        if kind:
            join_rec = "JOIN verso_serve.records r ON r.id = s.record_id"
            kind_where = "WHERE r.kind = %s"
            kind_params.append(kind)
        if layer:
            cond_cur.append("s.layer = %s")
            cond_params.append(layer)
        if y0 is not None:
            cond_cur.append("(s.y1 IS NULL OR s.y1 >= %s)")
            cond_params.append(y0)
        if y1 is not None:
            cond_cur.append("(s.y0 IS NULL OR s.y0 <= %s)")
            cond_params.append(y1)

        elig_expr = " AND ".join(cond_cur)
        node_where = " AND ".join((["r.kind = %s"] if kind else []) + cond_cur)
        node_params = kind_params + cond_params

        focus_clause = "AND (cur_pid = %s OR next_pid = %s)" if focus else ""
        focus_params = [focus, focus] if focus else []

        with self.pg.pool.connection() as conn:
            edge_rows = conn.execute(
                f"""
                WITH ordered AS (
                    SELECT s.record_id,
                           CASE WHEN {elig_expr} THEN s.place_id ELSE NULL END AS cur_pid,
                           lead(CASE WHEN {elig_expr} THEN s.place_id ELSE NULL END)
                               OVER (PARTITION BY s.record_id ORDER BY s.step) AS next_pid
                    FROM verso_serve.stops s
                    {join_rec}
                    {kind_where}
                ),
                pairs AS (
                    SELECT DISTINCT record_id, cur_pid AS src, next_pid AS dst
                    FROM ordered
                    WHERE cur_pid IS NOT NULL AND next_pid IS NOT NULL AND next_pid <> cur_pid
                    {focus_clause}
                )
                SELECT src, dst, count(*) AS weight,
                       (array_agg(record_id ORDER BY record_id))[1:5] AS sample_records
                FROM pairs
                GROUP BY src, dst
                ORDER BY weight DESC, src, dst
                LIMIT %s
                """,
                cond_params + cond_params + kind_params + focus_params + [limit * 4],
            ).fetchall()

            if focus:
                touch_ids = list({focus} | {e["src"] for e in edge_rows} | {e["dst"] for e in edge_rows})
                node_rows = conn.execute(
                    f"""
                    SELECT p.id, p.name, p.kind, p.country, p.lat, p.lon,
                           count(DISTINCT s.record_id) AS records
                    FROM verso_serve.places p
                    LEFT JOIN verso_serve.stops s ON s.place_id = p.id AND s.status = 'placed'
                    WHERE p.id = ANY(%s)
                    GROUP BY p.id
                    ORDER BY records DESC, p.id
                    """,
                    (touch_ids,),
                ).fetchall()
            else:
                node_rows = conn.execute(
                    f"""
                    SELECT p.id, p.name, p.kind, p.country, p.lat, p.lon,
                           count(DISTINCT s.record_id) AS records
                    FROM verso_serve.stops s
                    {join_rec}
                    JOIN verso_serve.places p ON p.id = s.place_id
                    WHERE {node_where}
                    GROUP BY p.id
                    ORDER BY records DESC, p.id
                    LIMIT %s
                    """,
                    node_params + [limit],
                ).fetchall()

            total_rec_row = conn.execute(
                f"SELECT count(DISTINCT s.record_id) AS n FROM verso_serve.stops s {join_rec} WHERE {node_where}",
                node_params,
            ).fetchone()

        nodes_by_id = {
            r["id"]: {
                "id": r["id"],
                "name": r["name"],
                "kind": r["kind"],
                "country": r["country"],
                "lat": float(r["lat"]),
                "lon": float(r["lon"]),
                "records": int(r["records"]),
                "in_weight": 0,
                "out_weight": 0,
            }
            for r in node_rows
        }
        kept_edges = []
        for e in edge_rows:
            s_id, d_id = e["src"], e["dst"]
            if s_id in nodes_by_id and d_id in nodes_by_id:
                w = int(e["weight"])
                nodes_by_id[s_id]["out_weight"] += w
                nodes_by_id[d_id]["in_weight"] += w
                kept_edges.append({
                    "source": s_id,
                    "target": d_id,
                    "weight": w,
                    "sample_records": list(e["sample_records"] or []),
                })
        kept_edges = kept_edges[: limit * 2]
        nodes = sorted(
            nodes_by_id.values(),
            key=lambda n: (-n["records"], -(n["in_weight"] + n["out_weight"]), n["id"]),
        )
        res = {
            "nodes": nodes,
            "edges": kept_edges,
            "summary": {
                "nodes": len(nodes),
                "edges": len(kept_edges),
                "records": int(total_rec_row["n"]) if total_rec_row else 0,
                "filters": {"y0": y0, "y1": y1, "layer": layer, "kind": kind, "focus": focus},
            },
        }
        with _NET_CACHE_LOCK:
            if len(self._net_cache) >= 128:
                self._net_cache.clear()
            self._net_cache[cache_key] = res
        return res


class PgWorkFinder:
    """SQL-backed equivalent of ``workfilter.WorkFinder`` — zero in-memory RAM bloat."""

    _SUMMARY_TTL_SECONDS = 60.0

    def __init__(self, db: PgDatabase, records: PgRecordStore):
        self.pg = db
        self.records = records
        self.differ_mask: Any = True  # already pre-materialized in verso_serve.works
        self.differences_of: Any = None
        self._cache_lock = threading.Lock()
        self._summary_cache: tuple[float, dict[str, Any]] | None = None
        self._timeline_cache: tuple[float, dict[str, Any]] | None = None
        self._has_works_bm25: bool | None = None
        self._has_enriched_cols: bool | None = None

    def _works_bm25_ready(self, conn: Any) -> bool:
        if self._has_works_bm25 is None:
            row = conn.execute(
                "SELECT EXISTS (SELECT 1 FROM pg_indexes WHERE schemaname = 'verso_serve' AND indexname = 'idx_vs_works_bm25') AS ok"
            ).fetchone()
            self._has_works_bm25 = bool(row and row["ok"])
        return self._has_works_bm25

    def _enriched_ready(self, conn: Any) -> bool:
        if self._has_enriched_cols is None:
            row = conn.execute(
                "SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema='verso_serve' AND table_name='works' AND column_name='search_provenance') AS ok"
            ).fetchone()
            self._has_enriched_cols = bool(row and row["ok"])
        return self._has_enriched_cols

    def mark_differ(self, *_args: Any, **_kwargs: Any) -> None:
        return

    @staticmethod
    def _is_default_filter(f: WF.Filter, box: tuple[float, float, float, float] | None) -> bool:
        return (
            not f.q
            and not f.source
            and not f.kind
            and not f.place
            and not f.held
            and f.y0 is None
            and f.y1 is None
            and not f.pic
            and not f.differs
            and not f.differ
            and not f.sale
            and not f.loose
            and box is None
        )

    def _cached_config_json(self, key: str, attr: str) -> dict[str, Any] | None:
        now = time.monotonic()
        with self._cache_lock:
            cached = getattr(self, attr)
            if cached is not None and (now - cached[0]) < self._SUMMARY_TTL_SECONDS:
                return cached[1]
        with self.pg.pool.connection() as conn:
            row = conn.execute("SELECT value FROM verso_serve.config_cache WHERE key = %s", (key,)).fetchone()
        if not row or not row.get("value"):
            return None
        val = row["value"] if isinstance(row["value"], dict) else json.loads(row["value"])
        with self._cache_lock:
            setattr(self, attr, (now, val))
        return val

    def _where(
        self,
        f: WF.Filter,
        box: tuple[float, float, float, float] | None = None,
        *,
        exact_ids: list[str] | None = None,
        fuzzy_ids: list[str] | None = None,
        override_tsq: str = "",
    ) -> tuple[str, list[Any], str]:
        clauses: list[str] = []
        params: list[Any] = []
        q_clean = (f.q or "").strip()
        tsq = override_tsq if override_tsq else (_parse_tsquery(q_clean) if q_clean else "")

        if not f.loose and not f.source:
            clauses.append("w.is_work = TRUE")
        if fuzzy_ids is not None:
            clauses.append("w.id = ANY(%s)")
            params.append(fuzzy_ids)
            tsq = ""
        elif tsq:
            # Strictly indexed GIN lookup (+ exact number/id matches when found) — NEVER a full-scan ILIKE!
            if exact_ids:
                clauses.append("(w.id = ANY(%s) OR w.search_vec @@ to_tsquery('simple', %s))")
                params.extend([exact_ids, tsq])
            else:
                clauses.append("(w.search_vec @@ to_tsquery('simple', %s) OR w.id = %s)")
                params.extend([tsq, q_clean])
        elif exact_ids:
            clauses.append("w.id = ANY(%s)")
            params.append(exact_ids)
        if f.source:
            clauses.append("w.source_kinds && %s::text[]")
            params.append(list(f.source))
        if f.kind:
            clauses.append("w.place_kinds && %s::text[]")
            params.append(list(f.kind))
        if f.place:
            clauses.append("w.place_ids @> ARRAY[%s]::text[]")
            params.append(f.place)
        if f.held:
            clauses.append("(w.held_id = %s OR lower(w.held_name) = lower(%s))")
            params.extend([f.held, f.held])
        if f.y0 is not None:
            clauses.append("(w.max_year IS NOT NULL AND w.max_year >= %s)")
            params.append(f.y0)
        if f.y1 is not None:
            clauses.append("(w.min_year IS NOT NULL AND w.min_year <= %s)")
            params.append(f.y1)
        if f.pic:
            clauses.append("w.has_image = TRUE")
        if f.differs == "any" or f.differ:
            clauses.append("w.has_differs = TRUE")
        elif f.differs:
            clauses.append("w.differs_checks @> ARRAY[%s]::text[]")
            params.append(f.differs)
        if f.sale:
            clauses.append("w.id LIKE %s")
            params.append(f"%{f.sale}%")
        if box is not None:
            west, south, east, north = box
            clauses.append(
                """EXISTS (
                    SELECT 1 FROM verso_serve.places bp
                    WHERE bp.id = ANY(w.place_ids)
                      AND bp.lon BETWEEN %s AND %s AND bp.lat BETWEEN %s AND %s
                )"""
            )
            params.extend([west, east, south, north])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        return where, params, tsq

    def _exact_work_ids(self, conn: Any, q: str) -> list[str]:
        """Resolve exact identifier / collecting-point number queries to work IDs in <5ms."""
        q_clean = (q or "").strip()
        if not q_clean:
            return []
        wanted = W.parse_query(q_clean)
        ids: list[str] = []
        # 1. Exact work or record ID (two separate indexed queries — avoids PG OR+LIMIT Seq Scan on 2.18M rows!)
        direct_pk = conn.execute(
            "SELECT id FROM verso_serve.works WHERE id = %s",
            (q_clean,),
        ).fetchall()
        ids.extend(str(r["id"]) for r in direct_pk)
        if not direct_pk:
            # Omit SQL LIMIT so planner always uses GIN idx_vs_works_record_ids (~0.1ms vs 2,780ms Seq Scan)
            direct_gin = conn.execute(
                "SELECT id FROM verso_serve.works WHERE record_ids @> ARRAY[%s]::text[]",
                (q_clean,),
            ).fetchall()
            ids.extend(str(r["id"]) for r in direct_gin[:25])
        # 2. Exact collecting-point / inventory number (two fast indexed queries — avoids works seq scan!)
        if wanted["value"]:
            n_clauses = ["norm = %s", "how <> 'link'"]
            n_params: list[Any] = [wanted["value"]]
            if wanted["kind"]:
                n_clauses.append("kind = %s")
                n_params.append(wanted["kind"])
            rec_rows = conn.execute(
                f"SELECT DISTINCT record_id FROM verso_serve.numbers WHERE {' AND '.join(n_clauses)} LIMIT 150",
                n_params,
            ).fetchall()
            rec_ids = [str(r["record_id"]) for r in rec_rows]
            if rec_ids:
                wrows = conn.execute(
                    "SELECT id FROM verso_serve.works WHERE record_ids && %s::text[]",
                    (rec_ids,),
                ).fetchall()
                ids.extend(str(r["id"]) for r in wrows[:150])
        return list(dict.fromkeys(ids))

    def answer(
        self,
        f: WF.Filter,
        sort: str = "featured",
        desc: bool = False,
        offset: int = 0,
        limit: int = 50,
        box: tuple[float, float, float, float] | None = None,
    ) -> dict[str, Any]:
        q_clean = (f.q or "").strip()
        terms = _query_terms(q_clean)
        fold_q = _fold_text(q_clean)
        # Fast path: default unfiltered view uses precomputed facets/places/holders from config_cache
        # and only runs the single indexed page query (~15ms instead of ~1.1s on 594k+ works).
        if self._is_default_filter(f, box):
            dir_sql = "DESC" if desc else "ASC"
            featured_sql = (
                "w.has_image DESC, "
                "(coalesce(array_length(w.source_kinds, 1), 0)) DESC, "
                "(coalesce(array_length(w.record_ids, 1), 0)) DESC, "
                "w.has_differs DESC, "
                "w.id"
            )
            order_map = {
                "featured": featured_sql,
                "title": f"lower(left(w.title, 200)) {dir_sql}, w.id",
                "artist": f"lower(left(w.artist, 200)) {dir_sql}, lower(left(w.title, 200)), w.id",
                "place": f"lower(left(w.primary_place_name, 200)) {dir_sql}, lower(left(w.title, 200)), w.id",
                "rank": featured_sql,
            }
            order_sql = order_map.get(sort, featured_sql)
            cached = self._cached_config_json("default_filter_summary", "_summary_cache")
            if cached is not None:
                with self.pg.pool.connection() as conn:
                    rows = conn.execute(
                        f"""
                        SELECT w.id, w.is_work, w.title, w.artist, w.artist_note, w.primary_kind, w.kind_label,
                               w.record_ids, w.source_kinds, w.primary_place_id, w.primary_place_name,
                               w.held_now, w.has_image, w.picture_file, w.has_differs, w.refs
                        FROM verso_serve.works w
                        WHERE w.is_work = TRUE
                        ORDER BY {order_sql}
                        LIMIT %s OFFSET %s
                        """,
                        (limit, offset),
                    ).fetchall()
                items = [
                    {
                        "id": r["id"],
                        "title": r["title"] or "Untitled",
                        "artist": r["artist"] or None,
                        "artist_note": r["artist_note"] or "",
                        "catalogue_name": (r["artist_note"] or None) if not r["artist"] else None,
                        "kind": r["primary_kind"],
                        "kind_label": r["kind_label"],
                        "records": list(r["record_ids"] or [r["id"]]),
                        "source": list(r["source_kinds"] or [r["primary_kind"]]),
                        "sources": list(r["source_kinds"] or [r["primary_kind"]]),
                        "place": r["primary_place_name"] or None,
                        "place_id": r["primary_place_id"] or None,
                        "held_now": bool(r["held_now"]),
                        "picture": r["picture_file"] or None,
                        "first": r.get("min_year"),
                        "last": r.get("max_year"),
                        "refs": r["refs"] if isinstance(r["refs"], list) else [],
                        "has_differs": bool(r["has_differs"]),
                        "work": bool(r["is_work"]),
                        "is_work": bool(r["is_work"]),
                    }
                    for r in rows
                ]
                return {
                    "works": {"total": int(cached.get("total", 0)), "items": items},
                    "works_only": int(cached.get("works_only", 0)),
                    "located": int(cached.get("located", 0)),
                    "no_place": int(cached.get("no_place", 0)),
                    "loose_records": int(cached.get("loose_records", 0)),
                    "exact": int(cached.get("exact", 0)),
                    "places": cached.get("places", []),
                    "selected": None,
                    "holders": cached.get("holders", []),
                    "held": None,
                    "facets": cached.get("facets", {"source": {}, "kind": {}, "picture": {"yes": 0}, "differs": {}, "how": {}}),
                }

        fuzzy_used = False
        with self.pg.pool.connection() as conn:
            enriched = self._enriched_ready(conn)
            exact_ids = self._exact_work_ids(conn, q_clean) if q_clean else []
            exact_set = set(exact_ids)
            where, params, tsq = self._where(f, box, exact_ids=exact_ids)

            agg = conn.execute(
                f"""
                SELECT
                    count(*) AS total,
                    count(*) FILTER (WHERE w.is_work) AS works_only,
                    count(*) FILTER (WHERE array_length(w.place_ids, 1) > 0) AS located,
                    count(*) FILTER (WHERE w.place_ids IS NULL OR array_length(w.place_ids, 1) IS NULL) AS no_place,
                    count(*) FILTER (WHERE w.has_image) AS with_pic,
                    count(*) FILTER (WHERE w.has_differs) AS with_differs,
                    count(*) FILTER (WHERE w.id = ANY(%s)) AS exact_matched
                FROM verso_serve.works w
                {where}
                """,
                [exact_ids] + params,
            ).fetchone()
            total = int(agg["total"]) if agg else 0

            # Automatic fast typo fallback when strict lexical search returns 0 results:
            # 1) Actor-dictionary trigram (~55ms) -> fast indexed GIN search_vec
            # 2) High-threshold bounded artist/title trigram IDs (~100ms, capped at 200 IDs)
            fuzzy_via_tsq = False
            if total == 0 and q_clean and enriched and len(fold_q) >= 4 and len(terms) <= 3:
                arow = conn.execute(
                    """
                    SELECT label, similarity(verso_serve.fold_text(label), %s) AS sim
                    FROM verso_serve.actors
                    WHERE verso_serve.fold_text(label) %% %s
                    ORDER BY sim DESC LIMIT 1
                    """,
                    (fold_q, fold_q),
                ).fetchone()
                corr_tsq = ""
                if arow and float(arow["sim"]) >= 0.42:
                    corr_terms = _query_terms(str(arow["label"]))
                    if corr_terms:
                        best_tok = max(corr_terms, key=lambda t: len(set(t) & set(fold_q)))
                        corr_tsq = f"{best_tok}:*"
                        terms = [best_tok]
                if corr_tsq:
                    where, params, tsq = self._where(f, box, override_tsq=corr_tsq)
                    agg = conn.execute(
                        f"""
                        SELECT
                            count(*) AS total,
                            count(*) FILTER (WHERE w.is_work) AS works_only,
                            count(*) FILTER (WHERE array_length(w.place_ids, 1) > 0) AS located,
                            count(*) FILTER (WHERE w.place_ids IS NULL OR array_length(w.place_ids, 1) IS NULL) AS no_place,
                            count(*) FILTER (WHERE w.has_image) AS with_pic,
                            count(*) FILTER (WHERE w.has_differs) AS with_differs,
                            0 AS exact_matched
                        FROM verso_serve.works w
                        {where}
                        """,
                        params,
                    ).fetchone()
                    total = int(agg["total"]) if agg else 0
                    if total > 0:
                        fuzzy_used = True
                        fuzzy_via_tsq = True
                if total == 0:
                    try:
                        conn.execute("SELECT set_limit(0.45)")
                        cand_ids = [
                            str(x["id"])
                            for x in conn.execute(
                                "SELECT id FROM verso_serve.works WHERE verso_serve.fold_text(left(artist, 200)) %% %s LIMIT 200",
                                (fold_q,),
                            ).fetchall()
                        ]
                        if len(cand_ids) < 5:
                            conn.execute("SELECT set_limit(0.52)")
                            cand_ids.extend(
                                str(x["id"])
                                for x in conn.execute(
                                    "SELECT id FROM verso_serve.works WHERE verso_serve.fold_text(left(title, 200)) %% %s LIMIT 100",
                                    (fold_q,),
                                ).fetchall()
                            )
                    finally:
                        conn.execute("SELECT set_limit(0.30)")
                    cand_ids = list(dict.fromkeys(cand_ids))
                    if cand_ids:
                        where, params, tsq = self._where(f, box, fuzzy_ids=cand_ids)
                        agg = conn.execute(
                            f"""
                            SELECT
                                count(*) AS total,
                                count(*) FILTER (WHERE w.is_work) AS works_only,
                                count(*) FILTER (WHERE array_length(w.place_ids, 1) > 0) AS located,
                                count(*) FILTER (WHERE w.place_ids IS NULL OR array_length(w.place_ids, 1) IS NULL) AS no_place,
                                count(*) FILTER (WHERE w.has_image) AS with_pic,
                                count(*) FILTER (WHERE w.has_differs) AS with_differs,
                                0 AS exact_matched
                            FROM verso_serve.works w
                            {where}
                            """,
                            params,
                        ).fetchone()
                        total = int(agg["total"]) if agg else 0
                        if total > 0:
                            fuzzy_used = True

            works_only = int(agg["works_only"]) if agg else 0
            located = int(agg["located"]) if agg else 0
            no_place = int(agg["no_place"]) if agg else 0
            with_pic = int(agg["with_pic"]) if agg else 0
            with_differs = int(agg["with_differs"]) if agg else 0
            exact_count = int(agg["exact_matched"]) if agg else 0

            dir_sql = "DESC" if desc else "ASC"
            featured_sql = (
                "w.has_image DESC, "
                "(coalesce(array_length(w.source_kinds, 1), 0)) DESC, "
                "(coalesce(array_length(w.record_ids, 1), 0)) DESC, "
                "w.has_differs DESC, "
                "w.id"
            )
            # Hybrid relevance: exact ID/number first -> direct artist/title match -> weighted ts_rank_cd
            # (+ BM25 IDF sharpening on focused result sets) -> gentle dossier richness tiebreak
            extra_cols = ", w.search_numbers, w.search_actors, w.search_provenance" if enriched else ""
            eff_sort = "rank" if (q_clean and sort == "featured") else sort
            if fuzzy_used and not fuzzy_via_tsq:
                order_sql = (
                    "greatest(similarity(verso_serve.fold_text(left(w.title, 200)), %s), "
                    "similarity(verso_serve.fold_text(left(w.artist, 200)), %s)) DESC, "
                    "w.has_image DESC, coalesce(array_length(w.source_kinds, 1), 0) DESC, w.id"
                )
                page_params = list(params) + [fold_q, fold_q, limit, offset]
            elif eff_sort == "rank" and (tsq or exact_ids):
                richness = (
                    "(CASE WHEN w.has_image THEN 0.14 ELSE 0 END) + "
                    "least(0.24, coalesce(array_length(w.source_kinds, 1), 1) * 0.06) + "
                    "(CASE WHEN w.has_differs THEN 0.04 ELSE 0 END)"
                )
                if exact_ids:
                    exact_expr = "(CASE WHEN w.id = ANY(%s) THEN 1 ELSE 0 END) DESC, "
                    ex_p: list[Any] = [exact_ids]
                else:
                    exact_expr = ""
                    ex_p = []
                # Direct primary-artist / exact-title boost so e.g. "Rembrandt" puts Rembrandt works above "after Rembrandt"
                if enriched:
                    direct_boost = (
                        "(CASE WHEN verso_serve.fold_text(left(w.artist, 200)) = %s "
                        "OR verso_serve.fold_text(left(w.artist, 200)) LIKE %s "
                        "OR verso_serve.fold_text(left(w.title, 200)) = %s THEN 0.38 ELSE 0 END)"
                    )
                else:
                    direct_boost = (
                        "(CASE WHEN lower(left(w.artist, 200)) = %s "
                        "OR lower(left(w.artist, 200)) LIKE %s "
                        "OR lower(left(w.title, 200)) = %s THEN 0.38 ELSE 0 END)"
                    )
                boost_p = [fold_q, f"{fold_q}%", fold_q]
                if tsq and total <= 2500 and self._works_bm25_ready(conn):
                    # Combine weighted A/B/C ts_rank_cd + pg_textsearch BM25 (negative = better) + direct boost + richness
                    order_sql = (
                        f"{exact_expr}"
                        f"(ts_rank_cd(w.search_vec, to_tsquery('simple', %s), 32) * 1.4 "
                        f"- least(0.0, coalesce(w.search_text <@> to_bm25query(%s, 'verso_serve.idx_vs_works_bm25'), 0.0)) * 0.08 "
                        f"+ {direct_boost} + {richness}) DESC, w.id"
                    )
                    page_params = list(params) + ex_p + [tsq, fold_q] + boost_p + [limit, offset]
                elif tsq:
                    order_sql = (
                        f"{exact_expr}"
                        f"(ts_rank_cd(w.search_vec, to_tsquery('simple', %s), 32) * 1.4 + {direct_boost} + {richness}) DESC, w.id"
                    )
                    page_params = list(params) + ex_p + [tsq] + boost_p + [limit, offset]
                else:
                    order_sql = f"{exact_expr}{featured_sql}"
                    page_params = list(params) + ex_p + [limit, offset]
            else:
                order_map = {
                    "featured": featured_sql,
                    "title": f"lower(left(w.title, 200)) {dir_sql}, w.id",
                    "artist": f"lower(left(w.artist, 200)) {dir_sql}, lower(left(w.title, 200)), w.id",
                    "place": f"lower(left(w.primary_place_name, 200)) {dir_sql}, lower(left(w.title, 200)), w.id",
                }
                order_sql = order_map.get(eff_sort, featured_sql)
                page_params = list(params) + [limit, offset]

            rows = conn.execute(
                f"""
                SELECT w.id, w.is_work, w.title, w.artist, w.artist_note, w.primary_kind, w.kind_label,
                       w.record_ids, w.source_kinds, w.primary_place_id, w.primary_place_name,
                       w.held_now, w.held_name, w.min_year, w.max_year, w.has_image, w.picture_file,
                       w.has_differs, w.refs{extra_cols}
                FROM verso_serve.works w
                {where}
                ORDER BY {order_sql}
                LIMIT %s OFFSET %s
                """,
                page_params,
            ).fetchall()

            # Single-CTE facet & map aggregation (avoids re-scanning works 5 separate times!)
            facet_sql = f"""
                WITH m AS MATERIALIZED (
                    SELECT w.source_kinds, w.place_kinds, w.differs_checks, w.place_ids, w.held_id, w.held_name, w.has_differs
                    FROM verso_serve.works w
                    {where}
                )
                SELECT 'src' AS grp, sk AS k, '' AS extra, count(*) AS n FROM m, unnest(m.source_kinds) AS sk GROUP BY sk
                UNION ALL
                SELECT 'pk' AS grp, pk AS k, '' AS extra, count(*) AS n FROM m, unnest(m.place_kinds) AS pk GROUP BY pk
                UNION ALL
                SELECT 'dc' AS grp, dc AS k, '' AS extra, count(*) AS n FROM m, unnest(m.differs_checks) AS dc WHERE m.has_differs GROUP BY dc
                UNION ALL
                SELECT 'pl' AS grp, pid AS k, '' AS extra, count(*) AS n FROM m, unnest(m.place_ids) AS pid GROUP BY pid
                UNION ALL
                SELECT 'hl' AS grp, m.held_id AS k, max(m.held_name) AS extra, count(*) AS n FROM m WHERE m.held_id <> '' GROUP BY m.held_id
            """
            src_facets: dict[str, int] = {}
            kind_facets: dict[str, int] = {}
            diff_facets: dict[str, int] = {"any": with_differs} if with_differs else {}
            place_counts: dict[str, int] = {}
            holder_list: list[dict[str, Any]] = []
            for fr in conn.execute(facet_sql, params).fetchall():
                grp, k, extra, n = fr["grp"], fr["k"], fr["extra"], int(fr["n"])
                if grp == "src":
                    src_facets[k] = n
                elif grp == "pk":
                    kind_facets[k] = n
                elif grp == "dc":
                    diff_facets[k] = n
                elif grp == "pl":
                    place_counts[k] = n
                elif grp == "hl":
                    holder_list.append({"id": k, "name": extra, "works": n, "town": False})

            holder_list.sort(key=lambda h: (-h["works"], h["name"]))
            holder_list = holder_list[:80]

            top_pids = [pid for pid, _ in sorted(place_counts.items(), key=lambda kv: -kv[1])[:250]]
            place_rows = (
                conn.execute(
                    "SELECT id, name, kind, country, lat, lon FROM verso_serve.places WHERE id = ANY(%s)",
                    (top_pids,),
                ).fetchall()
                if top_pids
                else []
            )
            place_rows = sorted(
                ({**dict(p), "works": place_counts.get(p["id"], 0)} for p in place_rows),
                key=lambda p: (-p["works"], p["name"]),
            )

            selected = None
            if f.place:
                sp = conn.execute("SELECT id, name, kind, country, lat, lon FROM verso_serve.places WHERE id = %s", (f.place,)).fetchone()
                if sp:
                    selected = dict(sp)

            held_obj = None
            if f.held:
                hr = conn.execute(
                    "SELECT held_id AS id, max(held_name) AS name, count(*) AS works FROM verso_serve.works WHERE held_id = %s OR lower(held_name) = lower(%s) GROUP BY held_id LIMIT 1",
                    (f.held, f.held),
                ).fetchone()
                if hr:
                    held_obj = {"id": hr["id"], "name": hr["name"], "works": int(hr["works"])}

        items = []
        for r in rows:
            refs = r["refs"] if isinstance(r["refs"], list) else []
            src_list = list(r["source_kinds"] or [r["primary_kind"]])
            is_exact = r["id"] in exact_set
            matched = _build_work_match(r, terms, exact=is_exact) if q_clean else None
            item: dict[str, Any] = {
                "id": r["id"],
                "title": r["title"] or "Untitled",
                "artist": r["artist"] or None,
                "artist_note": r["artist_note"] or "",
                "catalogue_name": (r["artist_note"] or None) if not r["artist"] else None,
                "kind": r["primary_kind"],
                "kind_label": r["kind_label"],
                "records": list(r["record_ids"] or [r["id"]]),
                "source": src_list,
                "sources": src_list,
                "place": r["primary_place_name"] or None,
                "place_id": r["primary_place_id"] or None,
                "held_now": bool(r["held_now"]),
                "picture": r["picture_file"] or None,
                "first": r.get("min_year"),
                "last": r.get("max_year"),
                "refs": refs,
                "has_differs": bool(r["has_differs"]),
                "work": bool(r["is_work"]),
                "is_work": bool(r["is_work"]),
                "exact": is_exact,
            }
            if matched is not None:
                item["matched"] = matched
            items.append(item)

        places_out = [
            {
                "id": r["id"],
                "name": r["name"],
                "kind": r["kind"],
                "country": r["country"],
                "lat": float(r["lat"]),
                "lon": float(r["lon"]),
                "works": int(r["works"]),
                "sources": {},
            }
            for r in place_rows
        ]

        return {
            "works": {"total": total, "items": items},
            "works_only": works_only,
            "located": located,
            "no_place": no_place,
            "loose_records": max(0, total - works_only),
            "exact": exact_count,
            "fuzzy": fuzzy_used,
            "places": places_out,
            "selected": selected,
            "holders": holder_list,
            "held": held_obj,
            "facets": {
                "source": src_facets,
                "kind": kind_facets,
                "picture": {"yes": with_pic},
                "differs": diff_facets,
                "how": {},
            },
        }

    def view(self, f: WF.Filter, box: tuple[float, float, float, float] | None = None) -> dict[str, Any]:
        if self._is_default_filter(f, box):
            cached = self._cached_config_json("default_timeline", "_timeline_cache")
            if cached is not None:
                return cached
        where, params, _ = self._where(f, box)
        with self.pg.pool.connection() as conn:
            rows = conn.execute(
                f"""
                SELECT (floor(min_year / 25.0) * 25)::int AS start_y, count(*) AS total
                FROM verso_serve.works w
                {where} {'AND' if where else 'WHERE'} w.min_year BETWEEN 1500 AND 2025
                GROUP BY start_y
                ORDER BY start_y
                """,
                params,
            ).fetchall()
            tot = sum(int(r["total"]) for r in rows)
        bins = [{"start": int(r["start_y"]), "end": int(r["start_y"]) + 24, "total": int(r["total"]), "sources": {}} for r in rows]
        return {"works": tot, "timeline": {"width": 25, "bins": bins}}

    def csv_works(self, f: WF.Filter, sort: str = "title", desc: bool = False) -> Iterator[str]:
        ans = self.answer(f, sort=sort, desc=desc, offset=0, limit=5000)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["id", "title", "artist", "sources", "place", "held_now"])
        yield buf.getvalue()
        for item in ans["works"]["items"]:
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow([item["id"], item["title"], item["artist"], "; ".join(item["sources"]), item["place"], item["held_now"]])
            yield buf.getvalue()

    def csv_places(self, f: WF.Filter) -> Iterator[str]:
        ans = self.answer(f, offset=0, limit=1)
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["id", "name", "kind", "country", "lat", "lon", "works"])
        yield buf.getvalue()
        for p in ans["places"]:
            buf = io.StringIO()
            w = csv.writer(buf)
            w.writerow([p["id"], p["name"], p["kind"], p["country"], p["lat"], p["lon"], p["works"]])
            yield buf.getvalue()


class PgWorkIndex:
    """PostgreSQL implementation matching ``works.WorkIndex``."""

    def __init__(self, db: PgDatabase, places: PgPlaceStore, records: PgRecordStore):
        self.pg = db
        self.places = places
        self.records = records
        self._finder = PgWorkFinder(db, records)
        self._english: WF_FILE.English | None = None
        self._english_lock = threading.Lock()
        self._work_cache: collections.OrderedDict[str, tuple[float, dict[str, Any] | None]] = collections.OrderedDict()
        self._work_cache_lock = threading.Lock()
        self._ocr_summary_cache: tuple[float, dict[str, int]] | None = None

    def available(self) -> bool:
        return True

    def finder(self) -> PgWorkFinder:
        return self._finder

    def _get_english(self) -> WF_FILE.English:
        if self._english is None:
            with self._english_lock:
                if self._english is None:
                    with self.pg.pool.connection() as conn:
                        rows = conn.execute("SELECT fr, en FROM verso_serve.translations").fetchall()
                    self._english = WF_FILE.English({r["fr"]: r["en"] for r in rows})
        return self._english

    def config(self) -> dict[str, Any]:
        with self.pg.pool.connection() as conn:
            row = conn.execute("SELECT value FROM verso_serve.config_cache WHERE key = 'works_config'").fetchone()
            if row:
                val = row["value"]
                return val if isinstance(val, dict) else json.loads(val)
        return {
            "generation": self.records.meta().get("generation", ""),
            "exported_at": self.records.meta().get("exported_at", ""),
            "now": datetime.now(timezone.utc).year,
            "first_year": 1900,
            "works": 0,
            "located": 0,
            "no_place": 0,
            "unjoined": 0,
            "kinds": [],
            "sources": [],
            "top_places": [],
        }

    def lookup(self, q: str) -> dict[str, Any]:
        q_clean = (q or "").strip()
        tsq = _parse_tsquery(q_clean)
        fold_q = _fold_text(q_clean)
        like_fold = f"%{fold_q}%"
        wanted = W.parse_query(q_clean)

        with self.pg.pool.connection() as conn:
            enriched = self._finder._enriched_ready(conn)
            # 1. Exact collecting-point / inventory number matches
            number_hits: list[dict[str, Any]] = []
            if wanted["value"]:
                n_clauses = ["n.norm = %s", "n.how <> 'link'"]
                n_params: list[Any] = [wanted["value"]]
                if wanted["kind"]:
                    n_clauses.append("n.kind = %s")
                    n_params.append(wanted["kind"])
                nrows = conn.execute(
                    f"""
                    SELECT DISTINCT ON (r.id) r.id, r.title, r.artist, r.kind_label, r.picture_file,
                           n.kind AS nkind, n.verbatim
                    FROM verso_serve.numbers n
                    JOIN verso_serve.records r ON r.id = n.record_id
                    WHERE {' AND '.join(n_clauses)}
                    LIMIT 5
                    """,
                    n_params,
                ).fetchall()
                for nr in nrows:
                    number_hits.append({
                        "id": nr["id"],
                        "title": nr["title"] or nr["id"],
                        "artist": nr["artist"] or None,
                        "kind_label": nr["kind_label"] or "",
                        "number_label": W.number_name(nr["nkind"]),
                        "verbatim": nr["verbatim"] or "",
                        "picture": nr["picture_file"] or None,
                    })

            # 2. Matching actors / dealers / collectors / wartime agencies (accent-folded)
            if enriched:
                actor_rows = conn.execute(
                    """
                    SELECT a.id, a.label, a.entity_kind AS kind, count(DISTINCT ep.event_id) AS claims
                    FROM verso_serve.actors a
                    LEFT JOIN verso_serve.event_parties ep ON ep.actor_id = a.id
                    WHERE verso_serve.fold_text(a.label) LIKE %s
                    GROUP BY a.id, a.label, a.entity_kind
                    ORDER BY similarity(verso_serve.fold_text(a.label), %s) DESC, claims DESC, a.label
                    LIMIT 5
                    """,
                    (like_fold, fold_q),
                ).fetchall()
            else:
                actor_rows = conn.execute(
                    """
                    SELECT a.id, a.label, a.entity_kind AS kind, count(DISTINCT ep.event_id) AS claims
                    FROM verso_serve.actors a
                    LEFT JOIN verso_serve.event_parties ep ON ep.actor_id = a.id
                    WHERE a.label ILIKE %s
                    GROUP BY a.id, a.label, a.entity_kind
                    ORDER BY claims DESC, a.label
                    LIMIT 5
                    """,
                    (f"%{q_clean}%",),
                ).fetchall()
            actors_out = [
                {"id": r["id"], "label": r["label"], "kind": r["kind"] or "person", "claims": int(r["claims"])}
                for r in actor_rows
            ]

            # 3. Matching places (accent-folded)
            if enriched:
                place_rows = conn.execute(
                    """
                    SELECT p.id, p.name, p.kind, p.country
                    FROM verso_serve.places p
                    WHERE verso_serve.fold_text(p.name) LIKE %s
                    ORDER BY similarity(verso_serve.fold_text(p.name), %s) DESC, p.name
                    LIMIT 5
                    """,
                    (like_fold, fold_q),
                ).fetchall()
            else:
                place_rows = conn.execute(
                    """
                    SELECT p.id, p.name, p.kind, p.country
                    FROM verso_serve.places p
                    WHERE p.name ILIKE %s
                    ORDER BY similarity(p.name, %s) DESC, p.name
                    LIMIT 5
                    """,
                    (f"%{q_clean}%", q_clean),
                ).fetchall()

            # 4. Top works (strictly indexed GIN, bounded candidate pool so broad places like "Paris" stay <50ms!)
            richness = "(CASE WHEN has_image THEN 0.14 ELSE 0 END) + least(0.24, coalesce(array_length(source_kinds, 1), 1) * 0.06)"
            if tsq:
                work_rows = conn.execute(
                    f"""
                    WITH cand AS (
                        SELECT w.id, w.title, w.artist, w.primary_place_name AS place,
                               w.picture_file AS picture, w.kind_label, w.search_vec, w.has_image, w.source_kinds
                        FROM verso_serve.works w
                        WHERE w.is_work = TRUE AND (w.search_vec @@ to_tsquery('simple', %s) OR w.id = %s)
                        LIMIT 400
                    )
                    SELECT id, title, artist, place, picture, kind_label
                    FROM cand
                    ORDER BY (ts_rank_cd(search_vec, to_tsquery('simple', %s), 32) + {richness}) DESC, id
                    LIMIT 6
                    """,
                    (tsq, q_clean, tsq),
                ).fetchall()
            else:
                work_rows = []
            if not work_rows and enriched and len(fold_q) >= 4:
                try:
                    conn.execute("SELECT set_limit(0.45)")
                    cand_ids = [
                        str(x["id"])
                        for x in conn.execute(
                            "SELECT id FROM verso_serve.works WHERE verso_serve.fold_text(left(artist, 200)) %% %s LIMIT 60",
                            (fold_q,),
                        ).fetchall()
                    ]
                    if len(cand_ids) < 6:
                        conn.execute("SELECT set_limit(0.52)")
                        cand_ids.extend(
                            str(x["id"])
                            for x in conn.execute(
                                "SELECT id FROM verso_serve.works WHERE verso_serve.fold_text(left(title, 200)) %% %s LIMIT 40",
                                (fold_q,),
                            ).fetchall()
                        )
                finally:
                    conn.execute("SELECT set_limit(0.30)")
                cand_ids = list(dict.fromkeys(cand_ids))
                if cand_ids:
                    work_rows = conn.execute(
                        """
                        SELECT w.id, w.title, w.artist, w.primary_place_name AS place, w.picture_file AS picture, w.kind_label
                        FROM verso_serve.works w
                        WHERE w.id = ANY(%s)
                        ORDER BY greatest(
                            similarity(verso_serve.fold_text(left(w.title, 200)), %s),
                            similarity(verso_serve.fold_text(left(w.artist, 200)), %s)
                        ) DESC, w.has_image DESC, w.id
                        LIMIT 6
                        """,
                        (cand_ids, fold_q, fold_q),
                    ).fetchall()

        return {
            "numbers": number_hits,
            "actors": actors_out,
            "places": [dict(r) for r in place_rows],
            "works": [dict(r) for r in work_rows],
        }

    def place(self, place_id: str, year: int, offset: int = 0, limit: int = 25) -> dict[str, Any] | None:
        with self.pg.pool.connection() as conn:
            p = conn.execute("SELECT * FROM verso_serve.places WHERE id = %s", (place_id,)).fetchone()
            if not p:
                return None
            before_rows = conn.execute(
                """
                WITH ordered AS (
                    SELECT record_id, place_id,
                           lag(place_id) OVER (PARTITION BY record_id ORDER BY step) AS prev_pid
                    FROM verso_serve.stops
                    WHERE status = 'placed' AND place_id IS NOT NULL
                )
                SELECT pl.id, pl.name, pl.kind, count(DISTINCT o.record_id) AS n
                FROM ordered o
                JOIN verso_serve.places pl ON pl.id = o.prev_pid
                WHERE o.place_id = %s AND o.prev_pid IS NOT NULL AND o.prev_pid <> %s
                GROUP BY pl.id
                ORDER BY n DESC, pl.name
                LIMIT 40
                """,
                (place_id, place_id),
            ).fetchall()
            next_rows = conn.execute(
                """
                WITH ordered AS (
                    SELECT record_id, place_id,
                           lead(place_id) OVER (PARTITION BY record_id ORDER BY step) AS next_pid
                    FROM verso_serve.stops
                    WHERE status = 'placed' AND place_id IS NOT NULL
                )
                SELECT pl.id, pl.name, pl.kind, count(DISTINCT o.record_id) AS n
                FROM ordered o
                JOIN verso_serve.places pl ON pl.id = o.next_pid
                WHERE o.place_id = %s AND o.next_pid IS NOT NULL AND o.next_pid <> %s
                GROUP BY pl.id
                ORDER BY n DESC, pl.name
                LIMIT 40
                """,
                (place_id, place_id),
            ).fetchall()

        before_places = [{"id": r["id"], "name": r["name"], "kind": r["kind"], "n": int(r["n"])} for r in before_rows]
        next_places = [{"id": r["id"], "name": r["name"], "kind": r["kind"], "n": int(r["n"])} for r in next_rows]
        return {
            "place": dict(p),
            "note": p.get("note") or "",
            "before": {"n": sum(x["n"] for x in before_places), "places": before_places},
            "next": {"n": sum(x["n"] for x in next_places), "places": next_places},
        }

    def work(self, record_id: str) -> dict[str, Any] | None:
        now = time.monotonic()
        with self._work_cache_lock:
            cached = self._work_cache.get(record_id)
            if cached is not None and now - cached[0] < 60.0:
                self._work_cache.move_to_end(record_id)
                return cached[1]

        result = self._load_work(record_id)
        with self._work_cache_lock:
            self._work_cache[record_id] = (now, result)
            self._work_cache.move_to_end(record_id)
            while len(self._work_cache) > 256:
                self._work_cache.popitem(last=False)
        return result

    def _load_work(self, record_id: str) -> dict[str, Any] | None:
        with self.pg.pool.connection() as conn:
            # 1. Fast PK lookup first (~0.4ms). Only fall back to GIN array containment without SQL LIMIT
            # so Postgres never picks a 2.18M-row Seq Scan on OR + LIMIT 1 (~2,800ms -> ~1ms).
            wrow = conn.execute(
                "SELECT * FROM verso_serve.works WHERE id = %s",
                (record_id,),
            ).fetchone()
            if wrow is None:
                wrow = conn.execute(
                    "SELECT * FROM verso_serve.works WHERE record_ids @> ARRAY[%s]::text[]",
                    (record_id,),
                ).fetchone()
            if wrow:
                member_ids = list(wrow["record_ids"])
                work_id = wrow["id"]
                is_work = bool(wrow["is_work"])
                kind_label = wrow["kind_label"]
            else:
                direct_rec = conn.execute(
                    "SELECT id, kind, kind_label, title, artist, source, thumb, body FROM verso_serve.records WHERE id = %s",
                    (record_id,),
                ).fetchone()
                if direct_rec is None:
                    return None
                member_ids = [record_id]
                work_id = record_id
                is_work = True
                kind_label = str(direct_rec["kind_label"] or "")

            rec_rows = conn.execute(
                "SELECT id, kind, kind_label, title, artist, source, thumb, body FROM verso_serve.records WHERE id = ANY(%s)",
                (member_ids,),
            ).fetchall()
            by_id = {r["id"]: (r["body"] if isinstance(r["body"], dict) else json.loads(r["body"])) for r in rec_rows}
            ordered_bodies = [by_id[i] for i in member_ids if i in by_id]
            if not ordered_bodies:
                return None

            stop_rows = conn.execute(
                """
                SELECT s.*, p.name AS place_name, p.lat, p.lon, p.kind AS place_kind, p.country AS place_country
                FROM verso_serve.stops s
                LEFT JOIN verso_serve.places p ON p.id = s.place_id
                WHERE s.record_id = ANY(%s)
                ORDER BY s.y0 NULLS LAST, s.step
                """,
                (member_ids,),
            ).fetchall()

            join_rows = conn.execute(
                "SELECT a, b, why FROM verso_serve.joins WHERE a = ANY(%s) AND b = ANY(%s)",
                (member_ids, member_ids),
            ).fetchall()

            reasons_by_rec: dict[str, list[str]] = collections.defaultdict(list)
            for jr in join_rows:
                reasons_by_rec[jr["a"]].append(jr["why"])
                reasons_by_rec[jr["b"]].append(jr["why"])

            # Build shared-number others via single batched Postgres indexed lookup
            shared_others: list[dict[str, Any]] = []
            seen_other_ids = set(member_ids)
            num_pairs: list[tuple[str, str, str]] = []
            for b in ordered_bodies:
                for n in b.get("numbers") or []:
                    if n.get("kind") in WF_FILE.SHARED and n.get("how") != "link":
                        num_pairs.append((n["kind"], n["norm"], n.get("verbatim") or n["norm"]))
            unique_pairs = list(dict.fromkeys(num_pairs))[:12]
            shares_by_id: dict[str, list[str]] = collections.defaultdict(list)
            other_meta: dict[str, dict[str, Any]] = {}
            if unique_pairs:
                verb_map = {(nk, nn): nv for nk, nn, nv in unique_pairs}
                nkinds = [nk for nk, _nn, _nv in unique_pairs]
                nnorms = [nn for _nk, nn, _nv in unique_pairs]
                rows = conn.execute(
                    """
                    SELECT DISTINCT n.kind AS nkind, n.norm AS nnorm,
                           r.id, r.kind, r.kind_label, r.title, r.artist, r.source, r.thumb
                    FROM unnest(%s::text[], %s::text[]) AS q(kind, norm)
                    JOIN verso_serve.numbers n ON n.kind = q.kind AND n.norm = q.norm
                    JOIN verso_serve.records r ON r.id = n.record_id
                    WHERE NOT (n.record_id = ANY(%s)) AND n.how <> 'link'
                    LIMIT 60
                    """,
                    (nkinds, nnorms, member_ids),
                ).fetchall()
                for r in rows:
                    oid = r["id"]
                    if oid in seen_other_ids:
                        continue
                    nkind, nnorm = r["nkind"], r["nnorm"]
                    nverb = verb_map.get((nkind, nnorm), nnorm)
                    shares_by_id[oid].append(f"{W.number_name(nkind)} {nverb}")
                    other_meta[oid] = self.records.row(r)

            # Also include explicit typed links from verso_serve.record_links (including disputed pairs kept unmerged)
            try:
                rl_rows = conn.execute(
                    """
                    SELECT rl.a, rl.b, rl.why, rl.disputed,
                           r.id, r.kind, r.kind_label, r.title, r.artist, r.source, r.thumb
                    FROM verso_serve.record_links rl
                    JOIN verso_serve.records r
                      ON r.id = CASE WHEN rl.a = ANY(%s) THEN rl.b ELSE rl.a END
                    WHERE (rl.a = ANY(%s) OR rl.b = ANY(%s))
                      AND NOT (r.id = ANY(%s))
                    LIMIT 25
                    """,
                    (member_ids, member_ids, member_ids, member_ids),
                ).fetchall()
                for r in rl_rows:
                    oid = r["id"]
                    if oid in seen_other_ids:
                        continue
                    why_txt = r["why"] or ""
                    if r["disputed"] and "unmerged" not in why_txt.lower() and "disputed" not in why_txt.lower():
                        why_txt = f"{why_txt} (Disputed — kept unmerged)".strip()
                    if why_txt:
                        shares_by_id[oid].append(why_txt)
                    other_meta[oid] = self.records.row(r)
            except Exception:
                conn.rollback()

            for oid, shares in list(shares_by_id.items())[: WF_FILE.SHARED_LIMIT]:
                om = other_meta[oid]
                shared_others.append({
                    "id": oid,
                    "title": om["title"],
                    "artist": om["artist"],
                    "label": WF_FILE.short_label(om),
                    "source": om["source"],
                    "thumb": om["thumb"],
                    "shares": list(dict.fromkeys(shares)),
                })

        english = self._get_english()
        # Format each record for RecordPage (`file.records`)
        file_records = []
        identification_map: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
        stated_numbers: dict[tuple[str, str], dict[str, Any]] = {}
        alt_titles: list[dict[str, Any]] = []
        primary_title = ordered_bodies[0].get("title") or ""
        primary_artist = ordered_bodies[0].get("artist") or ""

        for body in ordered_bodies:
            rid = body["id"]
            src = body.get("source") or {}
            label = WF_FILE.short_label(body)
            compare_fields = body.get("compare") or {}
            for key, _lbl in WF_FILE.IDENTIFICATION:
                vals = compare_fields.get(key) or []
                if key == "artist" and not vals and body.get("artist"):
                    vals = [body["artist"]]
                if vals:
                    identification_map[key].append({"parts": [str(v) for v in vals], "from": [label]})
            for n in body.get("numbers") or []:
                nk = n.get("kind") or "other"
                nn = n.get("norm") or n.get("verbatim") or ""
                if not nn:
                    continue
                entry = stated_numbers.setdefault(
                    (nk, nn),
                    {"kind": nk, "norm": nn, "label": W.number_name(nk), "value": n.get("verbatim") or nn, "stated": []},
                )
                entry["stated"].append({
                    "from": label,
                    "verbatim": n.get("verbatim") or nn,
                    "sentence": n.get("sentence") or "",
                    "how": n.get("how") or "stated",
                    "how_words": W.HOW_WORDS.get(n.get("how") or "stated", ""),
                })
            t = body.get("title") or ""
            if t and t != primary_title:
                alt_titles.append({"title": t, "from": [label]})

            history = None
            raw_fields = body.get("fields") or []
            if body.get("kind") == "notice":
                hist_text = WF_FILE.field(body, "Historique") or ""
                if hist_text:
                    history = WF_FILE.notice_history(hist_text, english)
            elif body.get("kind") == "museum":
                hist_text = WF_FILE.field(body, "Provenance") or WF_FILE.field(body, "Ownership history") or ""
                if hist_text:
                    history = {
                        "kind": "museum",
                        "lines": [l.strip() for l in hist_text.split("\n") if l.strip()],
                        "lang": WF_FILE.MUSEUM_LANG.get(WF_FILE._source_key(body)),
                        "note_marks": [],
                    }

            facts = []
            for fobj in raw_fields[:12]:
                if fobj.get("label") and fobj.get("value"):
                    facts.append({"label": fobj["label"], "value": fobj["value"], "lang": fobj.get("lang")})

            file_records.append({
                "id": rid,
                "kind": body.get("kind") or "",
                "kind_label": body.get("kind_label") or label,
                "label": label,
                "title": t,
                "artist": body.get("artist") or None,
                "ref": src.get("ref") or "",
                "url": src.get("url") or "",
                "url_label": src.get("url_label") or "",
                "catalogued": body.get("catalogued") or "",
                "why": list(dict.fromkeys(reasons_by_rec.get(rid, []))),
                "kind_note": body.get("kind_note") or "",
                "images": body.get("images") or [],
                "image_note": body.get("image_note") or "",
                "reading": body.get("reading") or [],
                "history": history,
                "notes": WF_FILE.notes(WF_FILE.field(body, "Notes")) if body.get("kind") == "notice" else [],
                "facts": facts,
                "blocks": [],
                "fields": raw_fields,
                "licence": src.get("licence") or "",
                "source_note": src.get("note") or "",
                "credit": src.get("credit") or "",
                "cite": {
                    "title": t or rid,
                    "artist": body.get("artist") or None,
                    "source": src.get("name") or label,
                    "identifier": src.get("ref") or rid,
                    "uri": src.get("url") or None,
                    "text_of": None,
                },
            })

        ident_out = []
        for key, lbl in WF_FILE.IDENTIFICATION:
            vals = identification_map.get(key)
            if vals:
                ident_out.append({"key": key, "label": lbl, "values": vals})

        stops_out = []
        for idx, s in enumerate(stop_rows, 1):
            if s.get("status") != "placed" and not s.get("written"):
                continue
            pid = s.get("place_id") or ""
            pname = s.get("place_name") or s.get("written") or ""
            lat = float(s["lat"]) if s.get("lat") is not None else None
            lon = float(s["lon"]) if s.get("lon") is not None else None
            place_obj = (
                {
                    "id": pid,
                    "name": pname,
                    "lat": lat,
                    "lon": lon,
                    "kind": s.get("place_kind") or "",
                    "country": s.get("place_country") or "",
                }
                if pid and lat is not None and lon is not None
                else None
            )
            date_w = s.get("date_words") or (str(s["y0"]) if s.get("y0") else None)
            stops_out.append({
                "n": idx,
                "place": place_obj,
                "also": [],
                "now": bool(s.get("layer") == "museum"),
                "paper": None,
                "rows": [{
                    "record_id": s.get("record_id") or "",
                    "layer": s.get("layer") or "",
                    "status": s.get("status") or "",
                    "place_id": pid or None,
                    "written": s.get("written") or pname or None,
                    "words": s.get("words") or s.get("written") or pname or None,
                    "field": s.get("field") or "",
                    "how": s.get("how") or "",
                    "lang": s.get("lang"),
                    "date_words": date_w,
                    "date_how": s.get("date_how"),
                }],
            })

        first_pic = None
        for b in ordered_bodies:
            th = b.get("thumb")
            if isinstance(th, dict) and th.get("file"):
                first_pic = {"file": th["file"], "title": b.get("title") or "", "caption": th.get("caption") or ""}
                break

        return {
            "id": work_id,
            "asked": record_id,
            "is_work": is_work,
            "kind_label": kind_label or (ordered_bodies[0].get("kind_label") or "Record"),
            "summary": {"title": primary_title, "artist": primary_artist},
            "picture": first_pic,
            "records": [{"id": b["id"], "title": b.get("title") or "", "kind": b.get("kind") or ""} for b in ordered_bodies],
            "stops": stops_out,
            "file": {
                "titles": alt_titles,
                "identification": ident_out,
                "numbers": {
                    "stated": list(stated_numbers.values()),
                    "others": {"total": len(shared_others), "items": shared_others},
                },
                "records": file_records,
                "machine_reading": self.records.meta().get("machine_reading") or "National Archives OCR",
            },
        }

    def year(self, year: int) -> dict[str, Any]:
        return {"year": year, "places": []}

    def years(self) -> dict[str, Any]:
        return self.places.years()

    def opening(self) -> list[dict[str, Any]]:
        return []

    def people(self, q: str, offset: int, limit: int) -> dict[str, Any]:
        with self.pg.pool.connection() as conn:
            like = f"%{q}%"
            rows = conn.execute(
                """
                SELECT artist AS name, count(*) AS works
                FROM verso_serve.works
                WHERE artist <> '' AND (%s = '' OR artist ILIKE %s)
                GROUP BY artist
                ORDER BY works DESC, artist
                LIMIT %s OFFSET %s
                """,
                (q, like, limit, offset),
            ).fetchall()
        return {"items": [dict(r) for r in rows], "total": len(rows)}

    def listing(self, q: str, person: str, offset: int, limit: int) -> dict[str, Any]:
        f = WF.Filter(q=q or person)
        ans = self._finder.answer(f, offset=offset, limit=limit)
        return ans["works"]

    def findings(self, all_findings: list[dict[str, Any]]) -> dict[str, Any]:
        return {"total": len(all_findings), "items": all_findings[:100]}

    def ocr_queue(
        self,
        *,
        status: str = "unreviewed",
        q: str = "",
        offset: int = 0,
        limit: int = 25,
        reviewer_user_id: str = "",
    ) -> dict[str, Any]:
        """Return structured LoRA OCR records joined with human review status for keyboard triage."""
        clauses = ["(r.body->'fields' @> '[{\"label\": \"OCR adapter\"}]'::jsonb)"]
        params: list[Any] = []
        if status == "unreviewed":
            clauses.append("rev.record_id IS NULL")
        elif status in ("verified", "corrected", "flagged"):
            clauses.append("rev.status = %s")
            params.append(status)
        if reviewer_user_id:
            clauses.append("rev.user_id = %s")
            params.append(reviewer_user_id)
        if q:
            tsq = _parse_tsquery(q)
            if tsq:
                clauses.append("(r.search_vec @@ to_tsquery('simple', %s) OR r.id ILIKE %s OR r.title ILIKE %s)")
                params.extend([tsq, f"%{q}%", f"%{q}%"])
            else:
                clauses.append("(r.id ILIKE %s OR r.title ILIKE %s)")
                params.extend([f"%{q}%", f"%{q}%"])
        where = " AND ".join(clauses)

        with self.pg.pool.connection() as conn:
            conn.execute("ALTER TABLE verso_app.ocr_reviews ADD COLUMN IF NOT EXISTS user_id TEXT NOT NULL DEFAULT ''")
            now = time.monotonic()
            cached_sum = self._ocr_summary_cache
            if cached_sum is not None and now - cached_sum[0] < 15.0:
                summary_counts = dict(cached_sum[1])
            else:
                summary_row = conn.execute(
                    """
                    SELECT
                        count(*) AS total_ocr,
                        count(*) FILTER (WHERE rev.record_id IS NULL) AS unreviewed,
                        count(*) FILTER (WHERE rev.status = 'verified') AS verified,
                        count(*) FILTER (WHERE rev.status = 'corrected') AS corrected,
                        count(*) FILTER (WHERE rev.status = 'flagged') AS flagged
                    FROM verso_serve.records r
                    LEFT JOIN verso_app.ocr_reviews rev ON rev.record_id = r.id
                    WHERE (r.body->'fields' @> '[{"label": "OCR adapter"}]'::jsonb)
                    """
                ).fetchone()
                summary_counts = {
                    "total_ocr": int(summary_row["total_ocr"]) if summary_row else 0,
                    "unreviewed": int(summary_row["unreviewed"]) if summary_row else 0,
                    "verified": int(summary_row["verified"]) if summary_row else 0,
                    "corrected": int(summary_row["corrected"]) if summary_row else 0,
                    "flagged": int(summary_row["flagged"]) if summary_row else 0,
                }
                self._ocr_summary_cache = (now, summary_counts)

            if not q and not reviewer_user_id and status in ("all", "unreviewed", "verified", "corrected", "flagged"):
                total_matched = summary_counts["total_ocr"] if status == "all" else summary_counts[status]
            else:
                matched_row = conn.execute(
                    f"""
                    SELECT count(*) AS n
                    FROM verso_serve.records r
                    LEFT JOIN verso_app.ocr_reviews rev ON rev.record_id = r.id
                    WHERE {where}
                    """,
                    params,
                ).fetchone()
                total_matched = int(matched_row["n"]) if matched_row else 0

            # Avoid sorting 23k+ rows by (rev.record_id IS NOT NULL) when status already fixes it;
            # lets Postgres stream directly from partial index idx_vs_records_ocr_sort (has_image DESC, id).
            order_sql = (
                "ORDER BY rev.updated_at DESC NULLS LAST, r.id"
                if reviewer_user_id
                else (
                    "ORDER BY r.has_image DESC, r.id"
                    if status in ("unreviewed", "verified", "corrected", "flagged")
                    else "ORDER BY (rev.record_id IS NOT NULL), r.has_image DESC, r.id"
                )
            )
            rows = conn.execute(
                f"""
                SELECT r.id, r.kind, r.kind_label, r.title, r.artist, r.source, r.thumb, r.body,
                       rev.status AS review_status, rev.fields AS review_fields,
                       rev.note AS review_note, rev.adapter AS review_adapter,
                       rev.reviewer AS review_reviewer, rev.user_id AS review_user_id,
                       rev.updated_at AS review_updated_at
                FROM verso_serve.records r
                LEFT JOIN verso_app.ocr_reviews rev ON rev.record_id = r.id
                WHERE {where}
                {order_sql}
                LIMIT %s OFFSET %s
                """,
                params + [limit, offset],
            ).fetchall()

        items = []
        for r in rows:
            body = r["body"] if isinstance(r["body"], dict) else json.loads(r["body"])
            fields = body.get("fields") or []
            adapter = ""
            ocr_fields: dict[str, str] = {}
            for f in fields:
                if not isinstance(f, dict):
                    continue
                lbl = str(f.get("label") or "")
                val = str(f.get("value") or "")
                if lbl.lower() == "ocr adapter":
                    adapter = val
                elif lbl.lower().startswith("ocr ") or "(ocr)" in lbl.lower():
                    key = re.sub(r"^ocr\s+|\s*\(ocr\)$", "", lbl, flags=re.I).strip().lower()
                    key = re.sub(r"[^a-z0-9]+", "_", key).strip("_")
                    if key:
                        ocr_fields[key] = val

            imgs = body.get("images") or []
            if not imgs and isinstance(r.get("thumb"), dict) and (r["thumb"].get("file") or r["thumb"].get("url")):
                imgs = [r["thumb"]]
            src = r["source"] if isinstance(r["source"], dict) else {}
            review = None
            if r["review_status"]:
                rf = r["review_fields"] if isinstance(r["review_fields"], dict) else json.loads(r["review_fields"] or "{}")
                review = {
                    "record_id": r["id"],
                    "status": r["review_status"],
                    "fields": rf,
                    "note": r["review_note"] or "",
                    "adapter": r["review_adapter"] or adapter,
                    "reviewer": r["review_reviewer"] or "",
                    "user_id": r["review_user_id"] or "",
                    "updated_at": r["review_updated_at"].strftime("%Y-%m-%dT%H:%M:%SZ") if r["review_updated_at"] else "",
                }
            items.append({
                "id": r["id"],
                "kind": r["kind"],
                "kind_label": r["kind_label"] or r["kind"],
                "title": r["title"] or "Untitled",
                "artist": r["artist"] or "",
                "source_name": src.get("name") or "",
                "ref": src.get("ref") or "",
                "url": src.get("url") or "",
                "adapter": adapter,
                "ocr_fields": ocr_fields,
                "images": imgs,
                "review": review,
            })

        return {
            "total": total_matched,
            "offset": offset,
            "limit": limit,
            "summary": summary_counts,
            "items": items,
        }


class PgFindingsStore:
    """PostgreSQL implementation matching ``findings.FindingsStore``."""

    def __init__(self, db: PgDatabase, images_root: Path | None = None):
        self.pg = db
        self.images_root = images_root

    def _bundle_meta(self) -> dict[str, Any]:
        with self.pg.pool.connection() as conn:
            row = conn.execute("SELECT value FROM verso_serve.findings_meta WHERE key = 'bundle'").fetchone()
            if not row:
                return {"checks": [], "artifacts": {}, "photo_links": []}
            v = row["value"]
            return v if isinstance(v, dict) else json.loads(v)

    def data(self) -> dict[str, Any]:
        meta = self._bundle_meta()
        with self.pg.pool.connection() as conn:
            rows = conn.execute("SELECT body FROM verso_serve.findings").fetchall()
        findings_list = [r["body"] if isinstance(r["body"], dict) else json.loads(r["body"]) for r in rows]
        return {"bundle": {**meta, "findings": findings_list}}

    _AKMON_CONCORD_CHECKS: dict[str, dict[str, Any]] = {
        "knoedler-1933-1945-transfer": {
            "key": "knoedler-1933-1945-transfer",
            "slug": "knoedler-wartime",
            "name": "Knoedler 1933–1945 transfers",
            "question": "Does a Knoedler stock book entry record a 1933–1945 transaction involving a wartime dealer or collection requiring provenance review?",
            "compares": ["Getty Knoedler stock books", "1933–1945 dealer roster"],
            "caution": "A stock book entry between 1933 and 1945 is a research lead, not a determination of forced sale or confiscation. Read the full ledger entry and check archival sources.",
            "coverage": False,
            "could_not_check": [],
            "out_of_scope_reason": None,
        },
        "museum-war-gap-1933-1945": {
            "key": "museum-war-gap-1933-1945",
            "slug": "museum-war-gap",
            "name": "Museum 1933–1945 provenance gaps",
            "question": "Does an open-access museum provenance text (Cleveland, AIC, SMK) record ownership before 1933 and after 1945 without documenting 1933–1945?",
            "compares": ["Open museum provenance text", "1933–1945 chronology"],
            "caution": "An undocumented interval in a published catalogue may reflect incomplete digitization or unpublished curatorial files rather than a wartime transfer.",
            "coverage": False,
            "could_not_check": [],
            "out_of_scope_reason": None,
        },
    }

    def _effective_checks(self, conn: Any, meta: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
        live_rows = conn.execute(
            "SELECT check_key, count(*) AS n FROM verso_serve.findings GROUP BY check_key"
        ).fetchall()
        live_counts = {str(r["check_key"]): int(r["n"]) for r in live_rows}
        total = sum(live_counts.values())

        base_checks: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw in meta.get("checks") or []:
            if not isinstance(raw, dict) or not raw.get("key"):
                continue
            k = str(raw["key"])
            seen.add(k)
            c = dict(raw)
            counts = dict(c.get("counts") or {})
            if k in live_counts:
                counts["finding"] = live_counts[k]
            c["counts"] = counts
            base_checks.append(c)

        for k, n in sorted(live_counts.items()):
            if k in seen:
                continue
            defn = self._AKMON_CONCORD_CHECKS.get(k)
            if defn:
                c = {
                    **defn,
                    "asked": n,
                    "decided": n,
                    "counts": {"finding": n, "pass": 0, "could_not_check": 0, "out_of_scope": 0},
                }
            else:
                slug = re.sub(r"[^a-z0-9-]+", "-", k.lower()).strip("-") or k
                c = {
                    "key": k,
                    "slug": slug,
                    "name": k.replace("-", " ").capitalize(),
                    "question": "Deterministic Concord provenance check.",
                    "compares": ["Provenance records"],
                    "caution": "A deterministic research lead — inspect the cited source records.",
                    "coverage": False,
                    "asked": n,
                    "decided": n,
                    "counts": {"finding": n, "pass": 0, "could_not_check": 0, "out_of_scope": 0},
                    "could_not_check": [],
                    "out_of_scope_reason": None,
                }
            base_checks.append(c)
        return base_checks, total

    def summary(self) -> dict[str, Any]:
        meta = self._bundle_meta()
        with self.pg.pool.connection() as conn:
            checks, total = self._effective_checks(conn, meta)
            gen_row = conn.execute(
                "SELECT value FROM verso_serve.meta WHERE key = 'akmon_generation_id'"
            ).fetchone()
        gen = (gen_row["value"] if gen_row else None) or meta.get("generation", "")
        return {
            "generation": str(gen),
            "exported_at": meta.get("exported_at", ""),
            "findings": total,
            "checks": checks,
            "records": meta.get("records") or {},
        }

    def findings(
        self,
        *,
        check: str = "",
        q: str = "",
        offset: int = 0,
        limit: int = 25,
        status: str = "",
        reviewer_user_id: str = "",
    ) -> dict[str, Any]:
        meta = self._bundle_meta()
        with self.pg.pool.connection() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS verso_app.finding_reviews (
                    finding_id TEXT PRIMARY KEY,
                    decision TEXT NOT NULL CHECK (decision IN ('unreviewed', 'confirmed', 'needs_research', 'not_applicable')),
                    note TEXT NOT NULL DEFAULT '',
                    reviewer TEXT NOT NULL DEFAULT '',
                    user_id TEXT NOT NULL DEFAULT '',
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            checks, _ = self._effective_checks(conn, meta)
            slug_to_key = {c.get("slug"): c.get("key") for c in checks if isinstance(c, dict)}
            valid_keys = {c.get("key") for c in checks if isinstance(c, dict)}
            check_key = ""
            if check:
                check_key = slug_to_key.get(check, check)
                if valid_keys and check_key not in valid_keys:
                    raise PF.UnknownCheck(check)

            clauses: list[str] = []
            params: list[Any] = []
            if check_key:
                clauses.append("f.check_key = %s")
                params.append(check_key)
            st_clean = status.strip().lower()
            if st_clean in ("unreviewed", "confirmed", "needs_research", "not_applicable"):
                clauses.append("coalesce(fr.decision, 'unreviewed') = %s")
                params.append(st_clean)
            if reviewer_user_id:
                clauses.append("fr.user_id = %s")
                params.append(reviewer_user_id)
            tsq = _parse_tsquery(q) if q else ""
            if tsq:
                clauses.append("(f.search_vec @@ to_tsquery('simple', %s) OR f.title ILIKE %s OR f.summary ILIKE %s)")
                params.extend([tsq, f"%{q}%", f"%{q}%"])
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

            tot_row = conn.execute(
                f"SELECT count(*) AS n FROM verso_serve.findings f LEFT JOIN verso_app.finding_reviews fr ON fr.finding_id = f.id {where}",
                params,
            ).fetchone()
            order_sql = "ORDER BY fr.updated_at DESC NULLS LAST, f.id" if reviewer_user_id else "ORDER BY f.id"
            rows = conn.execute(
                f"""
                SELECT f.id, f.check_key, f.artifact, f.title, f.artist, f.summary,
                       coalesce(fr.decision, 'unreviewed') AS decision,
                       coalesce(fr.reviewer, '') AS reviewer,
                       coalesce(fr.user_id, '') AS user_id,
                       coalesce(fr.note, '') AS review_note,
                       fr.updated_at AS review_updated_at
                FROM verso_serve.findings f
                LEFT JOIN verso_app.finding_reviews fr ON fr.finding_id = f.id
                {where}
                {order_sql}
                LIMIT %s OFFSET %s
                """,
                params + [limit, offset],
            ).fetchall()
            q_clauses: list[str] = []
            q_params: list[Any] = []
            if st_clean in ("unreviewed", "confirmed", "needs_research", "not_applicable"):
                q_clauses.append("coalesce(fr.decision, 'unreviewed') = %s")
                q_params.append(st_clean)
            if reviewer_user_id:
                q_clauses.append("fr.user_id = %s")
                q_params.append(reviewer_user_id)
            if tsq:
                q_clauses.append("(f.search_vec @@ to_tsquery('simple', %s) OR f.title ILIKE %s OR f.summary ILIKE %s)")
                q_params.extend([tsq, f"%{q}%", f"%{q}%"])
            q_where = f"WHERE {' AND '.join(q_clauses)}" if q_clauses else ""
            by_check_rows = conn.execute(
                f"SELECT f.check_key, count(*) AS n FROM verso_serve.findings f LEFT JOIN verso_app.finding_reviews fr ON fr.finding_id = f.id {q_where} GROUP BY f.check_key",
                q_params,
            ).fetchall()

            d_clauses: list[str] = []
            d_params: list[Any] = []
            if check_key:
                d_clauses.append("f.check_key = %s")
                d_params.append(check_key)
            if tsq:
                d_clauses.append("(f.search_vec @@ to_tsquery('simple', %s) OR f.title ILIKE %s OR f.summary ILIKE %s)")
                d_params.extend([tsq, f"%{q}%", f"%{q}%"])
            d_where = f"WHERE {' AND '.join(d_clauses)}" if d_clauses else ""
            by_dec_rows = conn.execute(
                f"SELECT coalesce(fr.decision, 'unreviewed') AS dec, count(*) AS n FROM verso_serve.findings f LEFT JOIN verso_app.finding_reviews fr ON fr.finding_id = f.id {d_where} GROUP BY dec",
                d_params,
            ).fetchall()

        total = int(tot_row["n"]) if tot_row else 0
        matched = sum(int(r["n"]) for r in by_check_rows)
        by_decision = {"unreviewed": 0, "confirmed": 0, "needs_research": 0, "not_applicable": 0}
        for dr in by_dec_rows:
            dk = str(dr["dec"])
            if dk in by_decision:
                by_decision[dk] = int(dr["n"])
        return {
            "total": total,
            "matched": matched,
            "by_check": {r["check_key"]: int(r["n"]) for r in by_check_rows},
            "by_decision": by_decision,
            "items": [
                {
                    "id": r["id"],
                    "check": r["check_key"],
                    "artifact": r["artifact"],
                    "title": r["title"],
                    "artist": r["artist"],
                    "summary": r["summary"],
                    "decision": r["decision"],
                    "reviewer": r["reviewer"],
                    "user_id": r["user_id"],
                    "review_note": r["review_note"],
                    "review_updated_at": r["review_updated_at"].isoformat() if r["review_updated_at"] is not None else None,
                }
                for r in rows
            ],
        }

    def finding(self, finding_id: str) -> dict[str, Any] | None:
        meta = self._bundle_meta()
        with self.pg.pool.connection() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS verso_app.finding_reviews (
                    finding_id TEXT PRIMARY KEY,
                    decision TEXT NOT NULL CHECK (decision IN ('unreviewed', 'confirmed', 'needs_research', 'not_applicable')),
                    note TEXT NOT NULL DEFAULT '',
                    reviewer TEXT NOT NULL DEFAULT '',
                    user_id TEXT NOT NULL DEFAULT '',
                    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                )
                """
            )
            checks, _ = self._effective_checks(conn, meta)
            checks_by_key = {c.get("key"): c for c in checks if isinstance(c, dict)}
            row = conn.execute(
                """
                SELECT f.id, f.check_key, f.artifact, f.title, f.artist, f.summary, f.body,
                       coalesce(fr.decision, 'unreviewed') AS decision,
                       coalesce(fr.note, '') AS review_note,
                       coalesce(fr.reviewer, '') AS reviewer,
                       coalesce(fr.user_id, '') AS user_id,
                       fr.updated_at AS review_updated_at
                FROM verso_serve.findings f
                LEFT JOIN verso_app.finding_reviews fr ON fr.finding_id = f.id
                WHERE f.id = %s
                """,
                (finding_id,),
            ).fetchone()
            if not row:
                return None
            f = row["body"] if isinstance(row["body"], dict) else json.loads(row["body"])
            chk_key = str(f.get("check") or row["check_key"] or "")
            artifact = str(f.get("artifact") or row["artifact"] or f.get("record_id") or "")
            title = str(f.get("title") or row["title"] or artifact or finding_id)
            artist = str(f.get("artist") or row["artist"] or "")
            summary = str(f.get("summary") or row["summary"] or "")
            sides = list(f.get("sides") or [])

            # Hydrate a rich source side for Akmon-native Concord findings that reference a record_id
            rec_id = str(f.get("record_id") or artifact or "")
            if not sides and rec_id:
                rrow = conn.execute(
                    "SELECT id, kind, kind_label, title, artist, source, picture_file, body FROM verso_serve.records WHERE id = %s",
                    (rec_id,),
                ).fetchone()
                if rrow:
                    rbody = rrow["body"] if isinstance(rrow["body"], dict) else json.loads(rrow["body"] or "{}")
                    src = rrow["source"] if isinstance(rrow["source"], dict) else json.loads(rrow["source"] or "{}")
                    facts = [
                        [str(fld.get("label") or ""), str(fld.get("value") or "")[:1200]]
                        for fld in (rbody.get("fields") or [])
                        if isinstance(fld, dict) and fld.get("label") and fld.get("value")
                    ][:12]
                    imgs = []
                    if rrow["picture_file"]:
                        imgs.append({
                            "file": str(rrow["picture_file"]),
                            "caption": str(rrow["title"] or rec_id),
                            "source": str(src.get("name") or rrow["kind_label"] or ""),
                            "rights": str(src.get("licence") or ""),
                        })
                    else:
                        for bimg in (rbody.get("images") or [])[:1]:
                            if isinstance(bimg, dict) and (bimg.get("url") or bimg.get("file")):
                                imgs.append({
                                    "file": str(bimg.get("file") or ""),
                                    "url": str(bimg.get("url") or ""),
                                    "caption": str(bimg.get("caption") or rrow["title"] or rec_id),
                                    "source": str(bimg.get("source") or src.get("name") or rrow["kind_label"] or ""),
                                    "rights": str(bimg.get("rights") or src.get("licence") or ""),
                                })
                    sides = [
                        {
                            "label": str(rrow["kind_label"] or rrow["kind"] or "Source record"),
                            "record": str(rrow["id"]),
                            "says": summary,
                            "ref": str(src.get("ref") or rrow["id"]),
                            "url": str(src.get("url") or ""),
                            "url_label": str(src.get("name") or "Original source"),
                            "images": imgs,
                            "quotes": [],
                            "facts": facts,
                            "steps": [],
                            "cards": [],
                            "others": [],
                        }
                    ]

        chk_info = checks_by_key.get(chk_key) or {
            "key": chk_key,
            "slug": chk_key,
            "name": chk_key.replace("-", " ").capitalize(),
            "question": "",
            "caution": "A deterministic research lead — inspect the cited source records.",
            "asked": 1,
            "decided": 1,
        }
        return {
            **f,
            "id": str(row["id"]),
            "check": chk_key,
            "artifact": artifact,
            "title": title,
            "artist": artist,
            "summary": summary,
            "sides": sides,
            "review": {
                "decision": str(row["decision"]),
                "note": str(row["review_note"] or ""),
                "reviewer": str(row["reviewer"] or ""),
                "user_id": str(row["user_id"] or ""),
                "updated_at": row["review_updated_at"].isoformat() if row["review_updated_at"] is not None else None,
            },
            "check_info": chk_info,
        }

    def artifact(self, artifact_id: str) -> dict[str, Any] | None:
        artifacts = self._bundle_meta().get("artifacts") or {}
        return artifacts.get(artifact_id)

    def photo_links(self, *, offset: int = 0, limit: int = 25) -> dict[str, Any]:
        links = self._bundle_meta().get("photo_links") or []
        return {"total": len(links), "items": links[offset : offset + limit]}

    def image(self, name: str) -> tuple[Path, str] | None:
        if not self.images_root or "/" in name or "\\" in name or name in ("", ".", ".."):
            return None
        path = (self.images_root / name).resolve()
        if not path.is_file() or not path.is_relative_to(self.images_root.resolve()):
            return None
        media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        return path, media_type


class PgNotesStore:
    """PostgreSQL-backed Research Case shortlist (``verso_app.shortlist``)."""

    def __init__(self, db: PgDatabase):
        self.pg = db

    def problem(self) -> str | None:
        return None

    def items(self) -> list[dict[str, Any]]:
        with self.pg.pool.connection() as conn:
            rows = conn.execute(
                "SELECT key, type, ids, note, added_at, updated_at FROM verso_app.shortlist ORDER BY updated_at DESC"
            ).fetchall()
        return [
            {
                "key": r["key"],
                "type": r["type"],
                "ids": list(r["ids"] or []),
                "note": r["note"] or "",
                "added_at": r["added_at"].strftime("%Y-%m-%dT%H:%M:%SZ"),
                "updated_at": r["updated_at"].strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            for r in rows
        ]

    def apply(self, data: dict[str, Any], records: PgRecordStore) -> dict[str, Any]:
        op = data.get("op")
        if op == "add":
            ids = data.get("ids")
            if not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids) or len(ids) > W.MAX_COMPARE:
                raise ValueError(f"ids is a list of one to {W.MAX_COMPARE} records.")
            ids = list(dict.fromkeys(ids))
            known = records.titles(ids)
            if len(known) != len(ids):
                raise ValueError("A record in this list is not in the records database.")
            note = data.get("note", "")
            if not isinstance(note, str) or len(note) > W.MAX_NOTE:
                raise ValueError(f"note is text of at most {W.MAX_NOTE} characters.")
            kind = "record" if len(ids) == 1 else "comparison"
            key = ids[0] if kind == "record" else "compare:" + ",".join(ids)
            with self.pg.pool.connection() as conn:
                conn.execute(
                    """
                    INSERT INTO verso_app.shortlist (key, type, ids, note)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (key) DO NOTHING
                    """,
                    (key, kind, ids, note.strip()),
                )
            return {"key": key}

        key = data.get("key")
        if not isinstance(key, str) or not key:
            raise ValueError("This entry is not on the shortlist.")
        with self.pg.pool.connection() as conn:
            exists = conn.execute("SELECT 1 FROM verso_app.shortlist WHERE key = %s", (key,)).fetchone()
            if not exists:
                raise ValueError("This entry is not on the shortlist.")
            if op == "note":
                note = data.get("note")
                if not isinstance(note, str) or len(note) > W.MAX_NOTE:
                    raise ValueError(f"note is text of at most {W.MAX_NOTE} characters.")
                conn.execute(
                    "UPDATE verso_app.shortlist SET note = %s, updated_at = now() WHERE key = %s",
                    (note.strip(), key),
                )
                return {"key": key}
            if op == "remove":
                conn.execute("DELETE FROM verso_app.shortlist WHERE key = %s", (key,))
                return {"key": key}
        raise ValueError("op is add, note or remove.")

    def listing(self, records: PgRecordStore) -> list[dict[str, Any]]:
        items = self.items()
        titles = records.titles({i for item in items for i in item["ids"]})
        return [
            {**item, "records": [titles[i] for i in item["ids"] if i in titles], "missing": [i for i in item["ids"] if i not in titles]}
            for item in items
        ]


class PgOcrReviewStore:
    """PostgreSQL-backed human OCR verification & correction store (``verso_app.ocr_reviews``)."""

    def __init__(self, db: PgDatabase):
        self.pg = db

    def problem(self) -> str | None:
        return None

    def _fmt(self, r: dict[str, Any]) -> dict[str, Any]:
        fields = r["fields"] if isinstance(r["fields"], dict) else json.loads(r["fields"] or "{}")
        return {
            "record_id": r["record_id"],
            "status": r["status"],
            "fields": fields,
            "note": r["note"] or "",
            "adapter": r["adapter"] or "",
            "reviewer": r["reviewer"] or "",
            "user_id": str(r.get("user_id") or ""),
            "updated_at": r["updated_at"].strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

    def get(self, record_id: str) -> dict[str, Any] | None:
        with self.pg.pool.connection() as conn:
            row = conn.execute("SELECT * FROM verso_app.ocr_reviews WHERE record_id = %s", (record_id,)).fetchone()
        return self._fmt(row) if row else None

    def listing(self, status: str = "") -> list[dict[str, Any]]:
        with self.pg.pool.connection() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM verso_app.ocr_reviews WHERE status = %s ORDER BY updated_at DESC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM verso_app.ocr_reviews ORDER BY updated_at DESC").fetchall()
        return [self._fmt(r) for r in rows]

    def save(self, data: dict[str, Any], records: PgRecordStore | None = None) -> dict[str, Any]:
        if not isinstance(data, dict):
            raise ValueError("Payload must be a JSON object.")
        record_id = data.get("record_id")
        if not isinstance(record_id, str) or not record_id.strip() or len(record_id) > 200:
            raise ValueError("record_id must be a non-empty string.")
        record_id = record_id.strip()
        if records is not None and not records.titles([record_id]):
            raise ValueError("No record with this identifier exists in the loaded dataset.")

        status = data.get("status", "corrected")
        if status not in OCR.VALID_STATUSES:
            raise ValueError(f"status must be one of: {', '.join(sorted(OCR.VALID_STATUSES))}.")

        fields = data.get("fields")
        if not isinstance(fields, dict) or len(fields) > OCR.MAX_FIELDS:
            raise ValueError(f"fields must be an object with at most {OCR.MAX_FIELDS} keys.")
        clean_fields: dict[str, str] = {}
        for k, v in fields.items():
            if not isinstance(k, str) or not k.strip() or len(k) > 100:
                raise ValueError("Each field key must be a short string.")
            val = "" if v is None else str(v)
            if len(val) > OCR.MAX_FIELD_LEN:
                raise ValueError(f"Field {k!r} exceeds {OCR.MAX_FIELD_LEN} characters.")
            clean_fields[k.strip()] = val.strip()

        note = data.get("note", "")
        if not isinstance(note, str) or len(note) > OCR.MAX_NOTE_LEN:
            raise ValueError(f"note must be text of at most {OCR.MAX_NOTE_LEN} characters.")

        adapter = str(data.get("adapter") or "").strip()[:120]
        reviewer = str(data.get("reviewer") or "").strip()[:120]
        user_id = str(data.get("user_id") or "").strip()[:120]

        with self.pg.pool.connection() as conn:
            conn.execute("ALTER TABLE verso_app.ocr_reviews ADD COLUMN IF NOT EXISTS user_id TEXT NOT NULL DEFAULT ''")
            row = conn.execute(
                """
                INSERT INTO verso_app.ocr_reviews (record_id, status, fields, note, adapter, reviewer, user_id, updated_at)
                VALUES (%s, %s, %s::jsonb, %s, %s, %s, %s, now())
                ON CONFLICT (record_id) DO UPDATE SET
                    status = EXCLUDED.status,
                    fields = EXCLUDED.fields,
                    note = EXCLUDED.note,
                    adapter = EXCLUDED.adapter,
                    reviewer = EXCLUDED.reviewer,
                    user_id = EXCLUDED.user_id,
                    updated_at = now()
                RETURNING *
                """,
                (record_id, status, json.dumps(clean_fields, ensure_ascii=False), note.strip(), adapter, reviewer, user_id),
            ).fetchone()
        assert row is not None
        return self._fmt(row)

    def export_jsonl(self) -> str:
        rows = [r for r in self.listing() if r.get("status") in ("verified", "corrected")]
        return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def dsn_from_env(env: dict[str, str] | None = None) -> str | None:
    src = os.environ if env is None else env
    raw = (src.get("VERSO_PG_DSN") or "").strip()
    return raw or None
