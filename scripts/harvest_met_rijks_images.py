#!/usr/bin/env python3
"""Harvest CC0 public-domain image URLs for Metropolitan Museum of Art (``met_open``)
and Rijksmuseum Amsterdam (``rijksmuseum_lido``) records via their official public APIs,
backfill ``verso_serve.records``, and emit a visual-index manifest JSONL for GPU embedding.

Rights & politeness:
- Met Open Access API: only records with ``isPublicDomain == True`` receive CC0 URLs.
- Rijksmuseum Linked Art API: resolves persistent ``hdl.handle.net`` handles to
  ``id.rijksmuseum.nl`` Linked Art JSON-LD -> ``VisualItem`` -> ``DigitalObject`` IIIF URLs.
- Uses polite concurrency with automatic backoff on HTTP 429/5xx and commits in chunks so
  re-runs resume cleanly from remaining ``NOT has_image`` rows.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import psycopg

import threading

UA = "VersoResearchHarvest/1.0 (MIT CSAIL; CC0 museum provenance research)"
_MICRIO_MAX_RE = re.compile(r"/full/max/0/default\.jpg$")


class _RateLimiter:
    """Thread-safe polite rate limiter (requests per second)."""

    def __init__(self, rps: float) -> None:
        self._interval = 1.0 / max(rps, 0.5)
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            if now < self._next:
                sleep_for = self._next - now
                self._next += self._interval
            else:
                sleep_for = 0.0
                self._next = now + self._interval
        if sleep_for > 0:
            time.sleep(sleep_for)


def _get_json(
    url: str,
    *,
    accept: str = "application/json",
    timeout: float = 10.0,
    limiter: _RateLimiter | None = None,
) -> tuple[dict[str, Any] | None, int]:
    for attempt in range(3):
        if limiter is not None:
            limiter.wait()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                if resp.status != 200:
                    return None, int(resp.status)
                return json.loads(resp.read().decode("utf-8", errors="replace")), 200
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(1.0 * (attempt + 1))
                continue
            return None, int(exc.code)
        except Exception:
            if attempt < 2:
                time.sleep(0.4 * (attempt + 1))
                continue
            return None, 0
    return None, 0


def _resolve_handle(handle_url: str, *, timeout: float = 8.0) -> str | None:
    """Resolve ``http://hdl.handle.net/...`` to its canonical ``https://id.rijksmuseum.nl/...`` URI."""
    if not handle_url:
        return None
    if handle_url.startswith("https://id.rijksmuseum.nl/"):
        return handle_url

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None

    opener = urllib.request.build_opener(_NoRedirect())
    for attempt in range(2):
        try:
            req = urllib.request.Request(handle_url, headers={"User-Agent": UA}, method="HEAD")
            opener.open(req, timeout=timeout)
            return None
        except urllib.error.HTTPError as exc:
            loc = exc.headers.get("Location") if exc.headers else None
            if loc and "id.rijksmuseum.nl/" in loc:
                return loc.strip()
            return None
        except Exception:
            if attempt == 0:
                time.sleep(0.25)
                continue
            return None
    return None


def _fetch_met_image(
    row: tuple[str, str, str],
    limiter: _RateLimiter | None = None,
) -> tuple[dict[str, Any] | None, int]:
    rid, title, artist = row
    if not rid.startswith("met_open:"):
        return None, 0
    obj_id = rid.split(":", 1)[1].strip()
    if not obj_id.isdigit():
        return None, 0
    data, code = _get_json(
        f"https://collectionapi.metmuseum.org/public/collection/v1/objects/{obj_id}",
        limiter=limiter,
    )
    if not data or not data.get("isPublicDomain"):
        return None, code
    url = str(data.get("primaryImageSmall") or data.get("primaryImage") or "").strip()
    if not url.startswith("https://images.metmuseum.org/"):
        return None, code
    return {
        "record_id": rid,
        "kind": "met_open",
        "title": title or rid,
        "artist": artist or "",
        "url": url,
        "source_name": "Metropolitan Museum of Art Open Access",
        "licence": "CC0 1.0 Public Domain",
    }, 200


def _fetch_rijks_image(
    row: tuple[str, str, str, str],
    limiter: _RateLimiter | None = None,
) -> tuple[dict[str, Any] | None, int]:
    rid, title, artist, handle_url = row
    obj_uri = _resolve_handle(handle_url)
    if not obj_uri:
        return None, 0
    obj, code = _get_json(obj_uri, accept="application/ld+json", timeout=10.0, limiter=limiter)
    if not obj:
        return None, code
    shows = obj.get("shows") or []
    vis_uri = next((s.get("id") for s in shows if isinstance(s, dict) and s.get("id")), None)
    if not vis_uri:
        return None, 200
    vis, code = _get_json(str(vis_uri), accept="application/ld+json", timeout=10.0, limiter=limiter)
    if not vis:
        return None, code
    digs = vis.get("digitally_shown_by") or []
    dig_uri = next((d.get("id") for d in digs if isinstance(d, dict) and d.get("id")), None)
    if not dig_uri:
        return None, 200
    dig, code = _get_json(str(dig_uri), accept="application/ld+json", timeout=10.0, limiter=limiter)
    if not dig:
        return None, code
    aps = dig.get("access_point") or []
    raw_url = next((a.get("id") for a in aps if isinstance(a, dict) and a.get("id")), None)
    if not raw_url:
        return None, 200
    url = str(raw_url).strip()
    if url.startswith("http://"):
        url = "https://" + url[7:]
    if not (url.startswith("https://iiif.micr.io/") or url.startswith("https://lh3.googleusercontent.com/")):
        return None, 200
    url = _MICRIO_MAX_RE.sub("/full/600,/0/default.jpg", url)
    return {
        "record_id": rid,
        "kind": "rijksmuseum_lido",
        "title": title or rid,
        "artist": artist or "",
        "url": url,
        "source_name": "Rijksmuseum Amsterdam",
        "licence": "CC0 1.0 Public Domain",
    }, 200


def _apply_batch(
    conn: psycopg.Connection,
    batch: list[dict[str, Any]],
    manifest_fh: Any | None,
) -> int:
    if not batch:
        return 0
    rows = []
    for item in batch:
        img_obj = {
            "file": "",
            "url": item["url"],
            "caption": item["title"],
            "source": item["source_name"],
            "rights": item["licence"],
        }
        rows.append((json.dumps(img_obj, ensure_ascii=False), json.dumps([img_obj], ensure_ascii=False), item["record_id"]))
    with conn.cursor() as cur:
        cur.executemany(
            """
            UPDATE verso_serve.records
            SET thumb = %s::jsonb,
                body = jsonb_set(coalesce(body, '{}'::jsonb), '{images}', %s::jsonb, true),
                has_image = TRUE
            WHERE id = %s AND NOT has_image
            """,
            rows,
        )
    conn.commit()
    if manifest_fh is not None:
        for item in batch:
            manifest_fh.write(
                json.dumps(
                    {
                        "record_id": item["record_id"],
                        "kind": item["kind"],
                        "title": item["title"],
                        "artist": item["artist"],
                        "url": item["url"],
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
        manifest_fh.flush()
    return len(batch)


def harvest_met(dsn: str, *, limit: int, workers: int, rps: float, manifest_fh: Any | None) -> int:
    t0 = time.perf_counter()
    with psycopg.connect(dsn) as conn:
        q = """
            SELECT id, coalesce(title, id), coalesce(artist, '')
            FROM verso_serve.records
            WHERE kind = 'met_open' AND NOT has_image
            ORDER BY id
        """
        if limit > 0:
            q += f" LIMIT {int(limit)}"
        rows = [(str(r[0]), str(r[1]), str(r[2])) for r in conn.execute(q).fetchall()]
    print(f"[met_open] Harvesting up to {len(rows):,} records ({workers} workers, {rps:.1f} req/s)...", flush=True)
    if not rows:
        return 0
    limiter = _RateLimiter(rps)
    updated = 0
    scanned = 0
    consec_blocked = 0
    buf: list[dict[str, Any]] = []
    with psycopg.connect(dsn) as conn:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(_fetch_met_image, r, limiter) for r in rows]
            for fut in futs:
                res, code = fut.result()
                scanned += 1
                if code in (403, 429):
                    consec_blocked += 1
                    if consec_blocked >= 25:
                        print(f"  [met_open] Upstream rate-limited (HTTP {code} x{consec_blocked}); stopping politely.", flush=True)
                        for rem in futs[scanned:]:
                            rem.cancel()
                        break
                else:
                    consec_blocked = 0
                if res is not None:
                    buf.append(res)
                if len(buf) >= 200:
                    updated += _apply_batch(conn, buf, manifest_fh)
                    buf.clear()
                if scanned % 500 == 0 or scanned == len(rows):
                    dt = time.perf_counter() - t0
                    print(
                        f"  [met_open] scanned={scanned:,}/{len(rows):,} found={updated + len(buf):,} ({scanned/max(dt,0.1):.1f} req/s)",
                        flush=True,
                    )
        if buf:
            updated += _apply_batch(conn, buf, manifest_fh)
    print(f"[met_open] DONE: {updated:,} CC0 images backfilled in {time.perf_counter()-t0:.1f}s", flush=True)
    return updated


def harvest_rijks(dsn: str, *, limit: int, workers: int, rps: float, manifest_fh: Any | None) -> int:
    t0 = time.perf_counter()
    with psycopg.connect(dsn) as conn:
        q = """
            SELECT id, coalesce(title, id), coalesce(artist, ''), coalesce(source->>'url', '')
            FROM verso_serve.records
            WHERE kind = 'rijksmuseum_lido' AND NOT has_image
              AND coalesce(source->>'url', '') LIKE 'http%%'
            ORDER BY CASE
                WHEN id LIKE 'rijks:SK-%%' THEN 0
                WHEN id LIKE 'rijks:NG-%%' THEN 1
                WHEN id LIKE 'rijks:BK-%%' THEN 2
                WHEN id LIKE 'rijks:AK-%%' THEN 3
                ELSE 4
            END, id
        """
        if limit > 0:
            q += f" LIMIT {int(limit)}"
        rows = [(str(r[0]), str(r[1]), str(r[2]), str(r[3])) for r in conn.execute(q).fetchall()]
    print(f"[rijksmuseum_lido] Harvesting up to {len(rows):,} records ({workers} workers, {rps:.1f} req/s)...", flush=True)
    if not rows:
        return 0
    limiter = _RateLimiter(rps)
    updated = 0
    scanned = 0
    consec_blocked = 0
    buf: list[dict[str, Any]] = []
    with psycopg.connect(dsn) as conn:
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futs = [pool.submit(_fetch_rijks_image, r, limiter) for r in rows]
            for fut in futs:
                res, code = fut.result()
                scanned += 1
                if code in (403, 429):
                    consec_blocked += 1
                    if consec_blocked >= 25:
                        print(f"  [rijksmuseum_lido] Upstream rate-limited (HTTP {code} x{consec_blocked}); stopping politely.", flush=True)
                        for rem in futs[scanned:]:
                            rem.cancel()
                        break
                else:
                    consec_blocked = 0
                if res is not None:
                    buf.append(res)
                if len(buf) >= 150:
                    updated += _apply_batch(conn, buf, manifest_fh)
                    buf.clear()
                if scanned % 250 == 0 or scanned == len(rows):
                    dt = time.perf_counter() - t0
                    print(
                        f"  [rijksmuseum_lido] scanned={scanned:,}/{len(rows):,} found={updated + len(buf):,} ({scanned/max(dt,0.1):.1f} rec/s)",
                        flush=True,
                    )
        if buf:
            updated += _apply_batch(conn, buf, manifest_fh)
    print(f"[rijksmuseum_lido] DONE: {updated:,} CC0 images backfilled in {time.perf_counter()-t0:.1f}s", flush=True)
    return updated


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dsn", default=os.environ.get("VERSO_PG_DSN", ""))
    ap.add_argument("--met-limit", type=int, default=17000, help="Max met_open records to query (0=skip)")
    ap.add_argument("--rijks-limit", type=int, default=3000, help="Max rijksmuseum_lido records to query (0=skip)")
    ap.add_argument("--met-workers", type=int, default=6)
    ap.add_argument("--rijks-workers", type=int, default=8)
    ap.add_argument("--met-rps", type=float, default=12.0)
    ap.add_argument("--rijks-rps", type=float, default=20.0)
    ap.add_argument("--out-manifest", type=Path, default=None, help="Optional JSONL manifest path for visual indexing")
    args = ap.parse_args()
    if not args.dsn:
        raise SystemExit("--dsn or VERSO_PG_DSN is required.")

    mfh = None
    if args.out_manifest:
        args.out_manifest.parent.mkdir(parents=True, exist_ok=True)
        mfh = args.out_manifest.open("a", encoding="utf-8")
    try:
        total = 0
        if args.rijks_limit > 0:
            total += harvest_rijks(args.dsn, limit=args.rijks_limit, workers=args.rijks_workers, rps=args.rijks_rps, manifest_fh=mfh)
        if args.met_limit > 0:
            total += harvest_met(args.dsn, limit=args.met_limit, workers=args.met_workers, rps=args.met_rps, manifest_fh=mfh)
        print(f"ALL DONE: {total:,} total museum CC0 images backfilled.", flush=True)
    finally:
        if mfh is not None:
            mfh.close()


if __name__ == "__main__":
    main()
