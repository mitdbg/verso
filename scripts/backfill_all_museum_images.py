#!/usr/bin/env python3
"""Backfill missing CC0 open-museum image URLs onto ``verso_serve.records`` from
local raw dumps (SMK Copenhagen, Rijksmuseum LIDO, Art Institute of Chicago,
Cleveland Museum of Art) plus Met Open Access API for linked Met records.

Runs strictly in low-memory streaming mode so it never spikes host RAM.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import glob
import json
import os
import re
import sys
import tarfile
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

import psycopg

UA = "VersoResearchHarvest/1.0 (MIT CSAIL; CC0 museum provenance)"


def _batch_update(conn: psycopg.Connection, updates: list[tuple[str, str, str, str]], *, label: str) -> int:
    """Apply ``(record_id, image_url, source_name, licence)`` updates in 1,000-row batches."""
    if not updates:
        return 0
    total = 0
    with conn.cursor() as cur:
        for i in range(0, len(updates), 1000):
            chunk = updates[i : i + 1000]
            rows = []
            for rid, url, src_name, lic in chunk:
                img_obj = {"file": "", "url": url, "caption": "", "source": src_name, "rights": lic}
                rows.append((json.dumps(img_obj, ensure_ascii=False), json.dumps([img_obj], ensure_ascii=False), rid))
            cur.executemany(
                """
                UPDATE verso_serve.records
                SET thumb = jsonb_set(%s::jsonb, '{caption}', to_jsonb(coalesce(title, id)), true),
                    body = jsonb_set(
                        coalesce(body, '{}'::jsonb),
                        '{images}',
                        jsonb_build_array(jsonb_set((%s::jsonb)->0, '{caption}', to_jsonb(coalesce(title, id)), true)),
                        true
                    ),
                    has_image = TRUE
                WHERE id = %s AND NOT has_image
                """,
                rows,
            )
            total += len(chunk)
        conn.commit()
    print(f"  [{label}] updated {total:,} records", flush=True)
    return total


def _missing_ids(conn: psycopg.Connection, kind: str) -> set[str]:
    rows = conn.execute("SELECT id FROM verso_serve.records WHERE kind = %s AND NOT has_image", (kind,)).fetchall()
    return {str(r[0]) for r in rows}


def backfill_smk(conn: psycopg.Connection, raw_root: Path) -> int:
    missing = _missing_ids(conn, "smk_open")
    if not missing:
        return 0
    pages = sorted(glob.glob(str(raw_root / "smk_full" / "pages" / "*.json")))
    print(f"[smk_open] {len(missing):,} missing images; scanning {len(pages)} raw pages...", flush=True)
    updates: list[tuple[str, str, str, str]] = []
    seen: set[str] = set()
    for p in pages:
        try:
            data = json.loads(Path(p).read_text(encoding="utf-8"))
        except Exception:
            continue
        for it in data.get("items") or []:
            oid = str(it.get("object_number") or it.get("id") or "").strip()
            if not oid:
                continue
            rid = f"smk_open:{oid}"
            if rid not in missing or rid in seen:
                continue
            url = str(it.get("image_thumbnail") or "").strip()
            if not url and it.get("image_iiif_info"):
                url = str(it["image_iiif_info"]).replace("/info.json", "/full/!600,600/0/default.jpg")
            if url.startswith("http://"):
                url = "https://" + url[7:]
            if url.startswith("https://"):
                seen.add(rid)
                updates.append((rid, url, "SMK — Statens Museum for Kunst", "CC0 1.0 Public Domain"))
    return _batch_update(conn, updates, label="smk_open")


def backfill_rijksmuseum(conn: psycopg.Connection, raw_root: Path) -> int:
    missing = _missing_ids(conn, "rijksmuseum_lido")
    if not missing:
        return 0
    zpath = raw_root / "rijksmuseum_lido2020" / "202001-rma-lido-collection.zip"
    if not zpath.is_file():
        return 0
    print(f"[rijksmuseum_lido] {len(missing):,} missing images; streaming {zpath.name}...", flush=True)
    inv_re = re.compile(r"<lido:workID[^>]*>([^<]+)</lido:workID>")
    recid_re = re.compile(r"<lido:lidoRecID[^>]*>([^<]+)</lido:lidoRecID>")
    img_re = re.compile(r"<lido:linkResource[^>]*>(https?://[^<]+)</lido:linkResource>")
    updates: list[tuple[str, str, str, str]] = []
    seen: set[str] = set()
    with zipfile.ZipFile(zpath) as zf:
        for info in zf.infolist():
            if not info.filename.endswith(".xml"):
                continue
            buf_lines: list[str] = []
            in_rec = False
            with zf.open(info) as raw_f:
                for raw_line in raw_f:
                    line = raw_line.decode("utf-8", errors="ignore")
                    if "<lido:lido>" in line or "<lido:lido " in line:
                        in_rec = True
                        buf_lines = [line]
                        continue
                    if not in_rec:
                        continue
                    buf_lines.append(line)
                    if "</lido:lido>" not in line:
                        continue
                    in_rec = False
                    chunk = "".join(buf_lines)
                    buf_lines = []
                    im = img_re.search(chunk)
                    if not im:
                        continue
                    url = im.group(1).strip()
                    if url.startswith("http://"):
                        url = "https://" + url[7:]
                    if "lh3.googleusercontent.com" in url and "=s0" in url:
                        url = url.replace("=s0", "=s800")
                    wm = inv_re.search(chunk)
                    rm = recid_re.search(chunk)
                    cands = []
                    if wm:
                        cands.append(f"rijks:{wm.group(1).strip().replace(' ', '_')}")
                    if rm:
                        slug = rm.group(1).strip().rsplit("/", 1)[-1]
                        cands.append(f"rijks:{slug}")
                    for rid in cands:
                        if rid in missing and rid not in seen:
                            seen.add(rid)
                            updates.append((rid, url, "Rijksmuseum Amsterdam", "CC0 1.0 Public Domain"))
                            if len(updates) >= 5000:
                                _batch_update(conn, updates, label="rijksmuseum_lido")
                                updates.clear()
                            break
                    if len(seen) >= len(missing):
                        break
            if len(seen) >= len(missing):
                break
    _batch_update(conn, updates, label="rijksmuseum_lido")
    return len(seen)


def backfill_aic(conn: psycopg.Connection, raw_root: Path) -> int:
    missing = _missing_ids(conn, "aic_open")
    if not missing:
        return 0
    tpath = raw_root / "aic_dump" / "artic-api-data.tar.bz2"
    if not tpath.is_file():
        return 0
    print(f"[aic_open] {len(missing):,} missing images; streaming {tpath.name}...", flush=True)
    updates: list[tuple[str, str, str, str]] = []
    seen: set[str] = set()
    with tarfile.open(tpath, "r|bz2") as tf:
        for member in tf:
            if not member.isfile() or not member.name.endswith(".json") or "/artworks/" not in member.name:
                continue
            stem = Path(member.name).stem
            rid = f"aic_open:{stem}"
            if rid not in missing or rid in seen:
                continue
            f = tf.extractfile(member)
            if f is None:
                continue
            try:
                d = json.loads(f.read().decode("utf-8", errors="ignore"))
            except Exception:
                continue
            img_id = str(d.get("image_id") or "").strip()
            if img_id:
                seen.add(rid)
                url = f"https://www.artic.edu/iiif/2/{img_id}/full/400,/0/default.jpg"
                updates.append((rid, url, "Art Institute of Chicago Open Access", "CC0 1.0 Public Domain"))
    return _batch_update(conn, updates, label="aic_open")


def backfill_cleveland(conn: psycopg.Connection, raw_root: Path) -> int:
    missing = _missing_ids(conn, "cleveland_open")
    if not missing:
        return 0
    dpath = raw_root / "cleveland_openaccess" / "data.json"
    if not dpath.is_file():
        return 0
    print(f"[cleveland_open] {len(missing):,} missing images; scanning {dpath.name}...", flush=True)
    # Stream chunks looking for "id": NNN and "web": {"url": "https://openaccess-cdn.clevelandart.org/..."}
    # data.json is a JSON array of objects; iterate via streaming incremental decoder
    updates: list[tuple[str, str, str, str]] = []
    seen: set[str] = set()
    dec = json.JSONDecoder()
    buf = ""
    in_array = False
    with dpath.open("r", encoding="utf-8", errors="ignore") as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            buf += chunk
            pos = 0
            if not in_array:
                idx = buf.find("[")
                if idx < 0:
                    buf = ""
                    continue
                pos = idx + 1
                in_array = True
            n = len(buf)
            while pos < n:
                while pos < n and buf[pos] in " \r\n\t,":
                    pos += 1
                if pos >= n or buf[pos] == "]":
                    break
                try:
                    obj, end = dec.raw_decode(buf, pos)
                except json.JSONDecodeError:
                    break
                pos = end
                if isinstance(obj, dict):
                    oid = str(obj.get("id") or "").strip()
                    rid = f"cma_open:{oid}"
                    if rid in missing and rid not in seen:
                        url = str(((obj.get("images") or {}).get("web") or {}).get("url") or "").strip()
                        if url.startswith("https://"):
                            seen.add(rid)
                            updates.append((rid, url, "Cleveland Museum of Art Open Access", "CC0 1.0 Public Domain"))
            buf = buf[pos:]
    return _batch_update(conn, updates, label="cleveland_open")


def backfill_met_linked(conn: psycopg.Connection) -> int:
    # Fetch official Met Open Access CC0 images for every met_open record that appears in record_links (e.g. Record Matches!)
    rows = conn.execute(
        """
        SELECT DISTINCT r.id
        FROM verso_serve.records r
        WHERE r.kind = 'met_open'
          AND NOT r.has_image
          AND EXISTS (
            SELECT 1 FROM verso_serve.record_links l WHERE l.a = r.id OR l.b = r.id
          )
        ORDER BY r.id
        LIMIT 600
        """
    ).fetchall()
    ids = [str(r[0]) for r in rows]
    if not ids:
        return 0
    print(f"[met_open] fetching Met CC0 image URLs for {len(ids)} cross-archive linked records...", flush=True)

    def fetch_one(rid: str) -> tuple[str, str, str, str] | None:
        oid = rid.split(":", 1)[1]
        url = f"https://collectionapi.metmuseum.org/public/collection/v1/objects/{oid}"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=12) as resp:
                d = json.loads(resp.read().decode("utf-8"))
            img = str(d.get("primaryImageSmall") or d.get("primaryImage") or "").strip()
            if img.startswith("https://"):
                return (rid, img, "Metropolitan Museum of Art Open Access", "CC0 1.0 Public Domain")
        except Exception:
            pass
        return None

    updates: list[tuple[str, str, str, str]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        for res in ex.map(fetch_one, ids):
            if res:
                updates.append(res)
    return _batch_update(conn, updates, label="met_open (linked)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn", default=os.environ.get("VERSO_PG_DSN", ""))
    ap.add_argument("--raw-root", type=Path, default=Path("/srv/almagest/raw/provenance/records"))
    args = ap.parse_args()
    if not args.dsn:
        print("ERROR: VERSO_PG_DSN required", file=sys.stderr)
        return 2
    t0 = time.perf_counter()
    total = 0
    with psycopg.connect(args.dsn) as conn:
        total += backfill_smk(conn, args.raw_root)
        total += backfill_rijksmuseum(conn, args.raw_root)
        total += backfill_cleveland(conn, args.raw_root)
        total += backfill_aic(conn, args.raw_root)
        total += backfill_met_linked(conn)
    print(f"ALL DONE: backfilled {total:,} open-museum CC0 image URLs in {time.perf_counter()-t0:.1f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
