#!/usr/bin/env python3
"""Polite, resumable harvester for:
  1. Heidelberg *German Sales 1901–1945* IIIF auction catalog manifests & sample annotated pages.
  2. German Lost Art Foundation (``lostart.de``) search/found-object research snapshots.

Writes structured JSONL snapshots ready for ``records.py`` (``heidelberg_sales.jsonl`` and
``lostart_de.jsonl``) with explicit ``terms_note`` and source URLs.

Usage::

    python deployment/mosaic/scripts/harvest_heidelberg_and_lostart.py \
      --out-dir /path/to/verso-data \
      --lostart-queries "Rembrandt,Rubens,Cranach,Dürer,Lange,Haberstock,Böhler,Goudstikker" \
      --lostart-pages 3 --pause 1.5
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
for sub in (REPO_ROOT / "deployment" / "provenance", REPO_ROOT / "akmon" / "src"):
    if sub.is_dir() and str(sub) not in sys.path:
        sys.path.insert(0, str(sub))

from provenance_sources import heidelberg_sales as hs
from provenance_sources import lostart_de as la

USER_AGENT = "Verso research (https://github.com/mitdbg/verso)"

# High-value 1933-1945 German/Austrian auction catalogs frequently cited on Munich CCP cards
# (Hans W. Lange Berlin, Adolf Weinmüller Munich, Rudolph Lepke Berlin, Paul Graupe Berlin,
# Math. Lempertz Cologne). Additional slugs can be passed via --heidelberg-slugs.
DEFAULT_HEIDELBERG_SLUGS = [
    "lange1942_05_12",
    "lange1941_04_07",
    "lange1940_12_03",
    "lange1940_05_18",
    "lange1939_11_18",
    "lange1939_04_12",
    "lange1938_11_18",
    "lange1938_05_19",
    "weinmueller1939_05_12",
    "weinmueller1938_10_14",
    "weinmueller1937_10_14",
    "weinmueller1936_10_14",
    "graupe1935_03_23",
    "graupe1935_01_25",
    "lepke1935_05_21",
    "lempertz1938_05_24",
    "lempertz1939_05_23",
    "lempertz1940_11_26",
]


def fetch_url(url: str, *, timeout: int = 30) -> str:
    proc = subprocess.run(
        ["curl", "-sSfL", "--max-time", str(timeout), "-A", USER_AGENT, url],
        capture_output=True,
        check=True,
    )
    return proc.stdout.decode("utf-8", errors="replace")


def harvest_heidelberg(
    slugs: list[str],
    out_dir: Path,
    *,
    download_sample_pages: int = 2,
    pause_s: float = 1.0,
) -> list[dict[str, Any]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    man_dir = out_dir / "manifests"
    page_dir = out_dir / "sample_pages"
    man_dir.mkdir(exist_ok=True)
    page_dir.mkdir(exist_ok=True)

    records: list[dict[str, Any]] = []
    ok = miss = 0
    for slug in slugs:
        mp = man_dir / f"{slug}.json"
        url = f"https://digi.ub.uni-heidelberg.de/diglit/iiif/{slug}/manifest.json"
        if mp.is_file():
            raw_txt = mp.read_text(encoding="utf-8", errors="replace")
        else:
            try:
                raw_txt = fetch_url(url)
                mp.write_text(raw_txt, encoding="utf-8")
                time.sleep(pause_s)
            except Exception:
                miss += 1
                continue
        try:
            manifest = json.loads(raw_txt)
        except ValueError:
            miss += 1
            continue
        parsed = hs.parse_iiif_manifest(manifest, catalog_id=slug)
        if not parsed:
            miss += 1
            continue
        records.append(parsed)
        ok += 1

        # Optionally download first few interior lot-page images for OCR evaluation/fine-tuning.
        if download_sample_pages > 0:
            canvases = ((manifest.get("sequences") or [{}])[0].get("canvases") or [])
            # Skip cover pages (start around page 10 where painted lots begin)
            pick = canvases[10 : 10 + download_sample_pages] if len(canvases) > 12 else canvases[:download_sample_pages]
            for pi, c in enumerate(pick):
                imgs = c.get("images") or []
                res_url = ((imgs[0].get("resource") or {}).get("@id")) if imgs else None
                if not res_url:
                    continue
                img_out = page_dir / f"{slug}_p{pi:02d}.jpg"
                if img_out.is_file() and img_out.stat().st_size > 1000:
                    continue
                try:
                    proc = subprocess.run(
                        ["curl", "-sSfL", "--max-time", "30", "-A", USER_AGENT, "-o", str(img_out), res_url],
                        capture_output=True,
                        check=True,
                    )
                    del proc
                    time.sleep(pause_s)
                except Exception:
                    continue

    out_jsonl = out_dir / "heidelberg_sales.jsonl"
    out_jsonl.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
    print(f"Heidelberg: harvested={ok} missing={miss} -> {out_jsonl}", flush=True)
    return records


def harvest_lostart(
    queries: list[str],
    out_dir: Path,
    *,
    pages_per_query: int = 2,
    pause_s: float = 1.5,
) -> list[dict[str, Any]]:
    out_dir.mkdir(parents=True, exist_ok=True)
    by_id: dict[str, dict[str, Any]] = {}
    for q in queries:
        for page in range(pages_per_query):
            params = urllib.parse.urlencode({"term": q, "page": page})
            url = f"https://www.lostart.de/de/suche?{params}"
            try:
                html_txt = fetch_url(url)
                hits = la.parse_lostart_search_html(html_txt)
                for rec in hits:
                    by_id.setdefault(rec["lostart_id"], rec)
                time.sleep(pause_s)
                if not hits:
                    break
            except Exception as exc:
                print(f"  [warn] lostart q={q!r} page={page}: {exc}", flush=True)
                break
        print(f"LostArt query={q!r}: unique_records={len(by_id)}", flush=True)

    records = sorted(by_id.values(), key=lambda r: int(r["lostart_id"]) if str(r["lostart_id"]).isdigit() else 0)
    out_jsonl = out_dir / "lostart_de.jsonl"
    out_jsonl.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
    print(f"LostArt: total_unique={len(records)} -> {out_jsonl}", flush=True)
    return records


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--heidelberg-slugs", default=",".join(DEFAULT_HEIDELBERG_SLUGS))
    parser.add_argument("--sample-pages", type=int, default=2)
    parser.add_argument("--lostart-queries", default="Rembrandt,Rubens,Cranach,Dürer,Lange,Haberstock,Böhler,Goudstikker")
    parser.add_argument("--lostart-pages", type=int, default=2)
    parser.add_argument("--pause", type=float, default=1.2)
    args = parser.parse_args()

    slugs = [s.strip() for s in args.heidelberg_slugs.split(",") if s.strip()]
    queries = [q.strip() for q in args.lostart_queries.split(",") if q.strip()]
    harvest_heidelberg(slugs, args.out_dir / "heidelberg", download_sample_pages=args.sample_pages, pause_s=args.pause)
    harvest_lostart(queries, args.out_dir / "lostart", pages_per_query=args.lostart_pages, pause_s=args.pause)


if __name__ == "__main__":
    main()
