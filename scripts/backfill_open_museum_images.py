#!/usr/bin/env python3
"""Backfill CC0 image URLs onto existing ``aic_open`` / ``cleveland_open`` rows in
``verso_serve.records`` from the visual index ``meta.json``, and verify + ingest
geometrically confirmed (RootSIFT + USAC_MAGSAC) cross-museum visual leads.

For any geometrically verified AIC or Cleveland match whose ``record_b`` is not yet
present in ``verso_serve.records``, fetches its official CC0 metadata from the
Art Institute of Chicago or Cleveland Museum of Art public open-access API and
upserts the record before inserting the unmerged ``visual_candidate`` link.

Strictly enforces Tier-0 epistemic invariants:
- Never auto-merges into ``verso_serve.works``.
- Never stores or exposes raw similarity / cosine scores (only RootSIFT/MAGSAC inlier counts).
"""
from __future__ import annotations

import argparse
import concurrent.futures
import hashlib
import json
import os
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import psycopg

UA = "VersoResearchHarvest/1.0 (MIT CSAIL; provenance research)"


def _fetch_bytes(url: str, timeout: float = 15.0) -> bytes | None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
        return data if len(data) > 512 else None
    except Exception:
        return None


def _decode_gray(raw: bytes | None, max_dim: int = 768) -> np.ndarray | None:
    if not raw:
        return None
    arr = np.frombuffer(raw, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    if img is None:
        return None
    h, w = img.shape[:2]
    if max(h, w) > max_dim:
        sc = max_dim / float(max(h, w))
        img = cv2.resize(img, (max(1, int(w * sc)), max(1, int(h * sc))), interpolation=cv2.INTER_AREA)
    return img


def _rootsift_verify(img_a: np.ndarray, img_b: np.ndarray) -> tuple[int, float]:
    sift = cv2.SIFT_create(nfeatures=2000)
    kp1, des1 = sift.detectAndCompute(img_a, None)
    kp2, des2 = sift.detectAndCompute(img_b, None)
    if des1 is None or des2 is None or len(kp1) < 16 or len(kp2) < 16:
        return 0, 0.0
    # RootSIFT normalization
    des1 = np.sqrt(des1 / (np.sum(des1, axis=1, keepdims=True) + 1e-7))
    des2 = np.sqrt(des2 / (np.sum(des2, axis=1, keepdims=True) + 1e-7))
    bf = cv2.BFMatcher(cv2.NORM_L2)
    matches = bf.knnMatch(des1, des2, k=2)
    good = []
    for pair in matches:
        if len(pair) == 2 and pair[0].distance < 0.75 * pair[1].distance:
            good.append(pair[0])
    if len(good) < 20:
        return 0, 0.0
    pts1 = np.float32([kp1[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    pts2 = np.float32([kp2[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    _, mask = cv2.findHomography(pts1, pts2, cv2.USAC_MAGSAC, 5.0)
    if mask is None:
        return 0, 0.0
    inliers = int(mask.ravel().sum())
    ratio = inliers / float(len(good))
    return inliers, ratio


def _fetch_aic_record(rec_id: str, fallback: dict[str, Any]) -> dict[str, Any]:
    num_id = rec_id.split(":", 1)[1]
    url = (
        f"https://api.artic.edu/api/v1/artworks/{num_id}"
        "?fields=id,title,artist_display,date_display,medium_display,dimensions,"
        "credit_line,provenance_text,department_title,artwork_type_title,image_id"
    )
    raw = _fetch_bytes(url, timeout=15.0)
    data = {}
    if raw:
        try:
            data = json.loads(raw.decode("utf-8")).get("data") or {}
        except Exception:
            data = {}
    title = str(data.get("title") or fallback.get("title_b") or rec_id).strip()
    artist = str(data.get("artist_display") or fallback.get("artist_b") or "").replace("\n", ", ").strip()
    img_url = str(fallback.get("image_url_b") or "").strip()
    if not img_url and data.get("image_id"):
        img_url = f"https://www.artic.edu/iiif/2/{data['image_id']}/full/600,/0/default.jpg"
    fields = []
    for lbl, key in (
        ("Date", "date_display"),
        ("Medium", "medium_display"),
        ("Dimensions", "dimensions"),
        ("Object type", "artwork_type_title"),
        ("Department", "department_title"),
        ("Credit line", "credit_line"),
        ("Provenance", "provenance_text"),
    ):
        val = str(data.get(key) or "").strip()
        if val:
            fields.append({"label": lbl, "value": val[:4000]})
    src = {
        "name": "Art Institute of Chicago Open Access",
        "ref": f"AIC {num_id}",
        "url": f"https://www.artic.edu/artworks/{num_id}",
        "licence": "CC0 1.0 Public Domain",
    }
    img_obj = {
        "file": "",
        "url": img_url,
        "caption": title,
        "source": src["name"],
        "rights": src["licence"],
    } if img_url else None
    body = {
        "id": rec_id,
        "kind": "aic_open",
        "kind_label": "Art Institute of Chicago",
        "title": title,
        "artist": artist,
        "source": src,
        "fields": fields,
        "images": [img_obj] if img_obj else [],
        "numbers": [],
        "reading": [],
        "checks": [],
        "findings": [],
    }
    return {
        "id": rec_id,
        "kind": "aic_open",
        "kind_label": "Art Institute of Chicago",
        "title": title,
        "artist": artist,
        "source": src,
        "thumb": img_obj,
        "body": body,
    }


def _fetch_cma_record(rec_id: str, fallback: dict[str, Any]) -> dict[str, Any]:
    num_id = rec_id.split(":", 1)[1]
    url = f"https://openaccess-api.clevelandart.org/api/artworks/{num_id}"
    raw = _fetch_bytes(url, timeout=15.0)
    data = {}
    if raw:
        try:
            data = json.loads(raw.decode("utf-8")).get("data") or {}
        except Exception:
            data = {}
    title = str(data.get("title") or fallback.get("title_b") or rec_id).strip()
    creators = data.get("creators") or []
    artist = ""
    if isinstance(creators, list) and creators:
        artist = ", ".join(str(c.get("description") or "").strip() for c in creators if isinstance(c, dict) and c.get("description"))
    if not artist:
        artist = str(fallback.get("artist_b") or "").strip()
    img_url = str(fallback.get("image_url_b") or "").strip()
    if not img_url:
        img_url = str(((data.get("images") or {}).get("web") or {}).get("url") or "").strip()
    fields = []
    for lbl, key in (
        ("Date", "creation_date"),
        ("Medium", "technique"),
        ("Dimensions", "measurements"),
        ("Object type", "type"),
        ("Department", "department"),
        ("Credit line", "creditline"),
    ):
        val = str(data.get(key) or "").strip()
        if val:
            fields.append({"label": lbl, "value": val[:4000]})
    prov = data.get("provenance") or []
    if isinstance(prov, list) and prov:
        ptext = " ; ".join(str(p.get("description") or "").strip() for p in prov if isinstance(p, dict) and p.get("description"))
        if ptext:
            fields.append({"label": "Provenance", "value": ptext[:4000]})
    src = {
        "name": "Cleveland Museum of Art Open Access",
        "ref": str(data.get("accession_number") or f"CMA {num_id}"),
        "url": str(data.get("url") or f"https://www.clevelandart.org/art/{num_id}"),
        "licence": "CC0 1.0 Public Domain",
    }
    img_obj = {
        "file": "",
        "url": img_url,
        "caption": title,
        "source": src["name"],
        "rights": src["licence"],
    } if img_url else None
    body = {
        "id": rec_id,
        "kind": "cleveland_open",
        "kind_label": "Cleveland Museum of Art",
        "title": title,
        "artist": artist,
        "source": src,
        "fields": fields,
        "images": [img_obj] if img_obj else [],
        "numbers": [],
        "reading": [],
        "checks": [],
        "findings": [],
    }
    return {
        "id": rec_id,
        "kind": "cleveland_open",
        "kind_label": "Cleveland Museum of Art",
        "title": title,
        "artist": artist,
        "source": src,
        "thumb": img_obj,
        "body": body,
    }


def backfill_images(dsn: str, meta_path: Path) -> int:
    t0 = time.perf_counter()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    url_map: dict[str, tuple[str, str, str]] = {}
    for m in meta:
        kind = m.get("kind")
        rid = m.get("record_id")
        u = m.get("image_url")
        if kind in ("aic_open", "cleveland_open") and rid and u:
            src_name = "Art Institute of Chicago Open Access" if kind == "aic_open" else "Cleveland Museum of Art Open Access"
            url_map[str(rid)] = (str(u), str(m.get("title") or rid), src_name)
    print(f"Loaded {len(url_map)} open-museum CC0 image URLs from {meta_path}", flush=True)

    updated = 0
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id FROM verso_serve.records
                WHERE kind IN ('aic_open', 'cleveland_open')
                  AND jsonb_array_length(coalesce(body->'images', '[]'::jsonb)) = 0
                """
            )
            missing_ids = [r[0] for r in cur.fetchall()]
            batch = []
            for rid in missing_ids:
                info = url_map.get(rid)
                if not info:
                    continue
                img_url, title, src_name = info
                img_obj = {
                    "file": "",
                    "url": img_url,
                    "caption": title,
                    "source": src_name,
                    "rights": "CC0 1.0 Public Domain",
                }
                batch.append((json.dumps(img_obj, ensure_ascii=False), json.dumps([img_obj], ensure_ascii=False), rid))
            print(f"Backfilling CC0 image URLs on {len(batch)} existing open-museum records...", flush=True)
            chunk = 1000
            for i in range(0, len(batch), chunk):
                cur.executemany(
                    """
                    UPDATE verso_serve.records
                    SET thumb = %s::jsonb,
                        body = jsonb_set(coalesce(body, '{}'::jsonb), '{images}', %s::jsonb, true),
                        has_image = TRUE
                    WHERE id = %s
                    """,
                    batch[i : i + chunk],
                )
                updated += len(batch[i : i + chunk])
            conn.commit()
    print(f"Backfilled {updated} existing open-museum records in {time.perf_counter()-t0:.1f}s", flush=True)
    return updated


def verify_and_ingest(
    dsn: str,
    shortlist_path: Path,
    *,
    local_img_base: str = "http://127.0.0.1:4176/api/atlas/provenance/images",
    min_inliers: int = 25,
    min_ratio: float = 0.35,
    workers: int = 10,
    out_verified: Path | None = None,
) -> int:
    t0 = time.perf_counter()
    cands = [json.loads(l) for l in shortlist_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    print(f"Verifying {len(cands)} cross-museum shortlist pairs (min_inliers={min_inliers}, min_ratio={min_ratio})...", flush=True)

    # Cache wartime photo bytes in memory (many shortlist items share a photo)
    img_cache: dict[str, np.ndarray | None] = {}

    def verify_one(c: dict[str, Any]) -> dict[str, Any] | None:
        fa = c.get("file_a") or ""
        ub = c.get("image_url_b") or ""
        if not fa or not ub:
            return None
        im_a = img_cache.get(fa)
        if fa not in img_cache:
            im_a = _decode_gray(_fetch_bytes(f"{local_img_base}/{urllib.request.quote(fa)}", timeout=10.0))
            img_cache[fa] = im_a
        if im_a is None:
            return None
        im_b = _decode_gray(_fetch_bytes(ub, timeout=12.0))
        if im_b is None:
            return None
        inliers, ratio = _rootsift_verify(im_a, im_b)
        if inliers >= min_inliers and ratio >= min_ratio:
            return {
                "record_a": c["record_a"],
                "kind_a": c["kind_a"],
                "title_a": c.get("title_a", ""),
                "record_b": c["record_b"],
                "kind_b": c["kind_b"],
                "title_b": c.get("title_b", ""),
                "artist_b": c.get("artist_b", ""),
                "image_url_b": ub,
                "inliers": inliers,
                "inlier_ratio": round(ratio, 3),
            }
        return None

    verified: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        for idx, res in enumerate(ex.map(verify_one, cands), start=1):
            if res is not None:
                key = tuple(sorted((res["record_a"], res["record_b"])))
                if key not in seen_pairs:
                    seen_pairs.add(key)
                    verified.append(res)
            if idx % 250 == 0 or idx == len(cands):
                print(f"  checked {idx}/{len(cands)} -> {len(verified)} verified ({time.perf_counter()-t0:.1f}s)", flush=True)

    verified.sort(key=lambda x: x["inliers"], reverse=True)
    if out_verified:
        out_verified.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in verified) + "\n", encoding="utf-8")
        print(f"Wrote {len(verified)} verified leads to {out_verified}", flush=True)

    if not verified:
        return 0
    return ingest_verified_leads(dsn, verified)


def ingest_verified_leads(dsn: str, verified: list[dict[str, Any]]) -> int:
    # Upsert any missing open-museum record_b + insert visual_candidate links
    with psycopg.connect(dsn) as conn:
        with conn.cursor() as cur:
            needed_b = {v["record_b"] for v in verified}
            cur.execute("SELECT id FROM verso_serve.records WHERE id = ANY(%s)", (list(needed_b),))
            existing = {r[0] for r in cur.fetchall()}
            missing_b = [v for v in verified if v["record_b"] not in existing]
            uniq_missing = {}
            for v in missing_b:
                uniq_missing.setdefault(v["record_b"], v)

            if uniq_missing:
                print(f"Fetching official CC0 metadata for {len(uniq_missing)} missing open-museum records...", flush=True)
                def _fetch_rec(kv: tuple[str, dict[str, Any]]) -> dict[str, Any]:
                    rid, fb = kv
                    if rid.startswith("aic_open:"):
                        return _fetch_aic_record(rid, fb)
                    return _fetch_cma_record(rid, fb)

                with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
                    fetched_recs = list(ex.map(_fetch_rec, uniq_missing.items()))

                for rec in fetched_recs:
                    cur.execute(
                        """
                        INSERT INTO verso_serve.records
                            (id, kind, kind_label, title, artist, source, thumb, picture_file, has_image, body, search_vec)
                        VALUES (
                            %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, '', %s, %s::jsonb,
                            to_tsvector('simple', coalesce(%s,'') || ' ' || coalesce(%s,'') || ' ' || %s)
                        )
                        ON CONFLICT (id) DO NOTHING
                        """,
                        (
                            rec["id"], rec["kind"], rec["kind_label"], rec["title"], rec["artist"],
                            json.dumps(rec["source"], ensure_ascii=False),
                            json.dumps(rec["thumb"], ensure_ascii=False) if rec["thumb"] else None,
                            bool(rec["thumb"]),
                            json.dumps(rec["body"], ensure_ascii=False),
                            rec["title"], rec["artist"], rec["id"],
                        ),
                    )
                print(f"Upserted {len(fetched_recs)} missing open-museum records into verso_serve.records.", flush=True)

            added = 0
            for v in verified:
                a_raw, b_raw = v["record_a"], v["record_b"]
                cur.execute("SELECT count(*) FROM verso_serve.records WHERE id = ANY(%s)", ([a_raw, b_raw],))
                if int(cur.fetchone()[0]) < 2:
                    continue
                a_id, b_id = sorted([a_raw, b_raw])
                lid = f"vislead:om:{hashlib.sha1(f'{a_id}|{b_id}'.encode()).hexdigest()[:16]}"
                inliers = int(v["inliers"])
                why = (
                    f"{inliers} matching geometric keypoints (RootSIFT/MAGSAC) between "
                    f"{v['kind_a']} and {v['kind_b']} — awaiting researcher review (kept unmerged)"
                )
                cur.execute(
                    """
                    INSERT INTO verso_serve.record_links
                        (id, a, b, link_type, identifier_kind, identifier_value, tier, disputed, why)
                    VALUES (%s, %s, %s, 'visual_candidate', 'visual_geometry', %s, 'visual_review', FALSE, %s)
                    ON CONFLICT DO NOTHING
                    """,
                    (lid, a_id, b_id, f"inliers:{inliers}", why),
                )
                if cur.rowcount:
                    added += 1
            conn.commit()
    print(f"Inserted {added} new verified cross-museum visual_candidate leads into verso_serve.record_links!", flush=True)
    return added


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsn", default=os.environ.get("VERSO_PG_DSN", ""))
    ap.add_argument("--meta", type=Path, default=Path("/srv/almagest/raw/verso-visual-index/meta.json"))
    ap.add_argument("--shortlist", type=Path, default=None)
    ap.add_argument("--ingest-verified", type=Path, default=None)
    ap.add_argument("--out-verified", type=Path, default=Path("/srv/almagest/raw/verso-visual-index/open_museum_verified_leads.jsonl"))
    ap.add_argument("--skip-backfill", action="store_true")
    args = ap.parse_args()
    if not args.dsn:
        print("ERROR: VERSO_PG_DSN required", file=sys.stderr)
        return 2
    if not args.skip_backfill and args.meta.is_file():
        backfill_images(args.dsn, args.meta)
    if args.ingest_verified and args.ingest_verified.is_file():
        rows = [json.loads(l) for l in args.ingest_verified.read_text(encoding="utf-8").splitlines() if l.strip()]
        ingest_verified_leads(args.dsn, rows)
    elif args.shortlist and args.shortlist.is_file():
        verify_and_ingest(args.dsn, args.shortlist, out_verified=args.out_verified)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
