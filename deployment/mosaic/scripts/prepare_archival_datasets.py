#!/usr/bin/env python3
"""Prepare stratified image downloads and SFT JSONL manifests for Verso's archival OCR
and visual-matching pipelines from a harvested NARA RG 260 index (``cards.jsonl``):

  * ``wiesbaden_marburg`` — Wiesbaden CCP (2431627) + Marburg CCP (1560059/1560060) cards
  * ``err_card``          — ERR Card File (1560057, 18,065 confiscation cards)
  * ``munich_photos``     — Munich CCP Photographs (541599, 28,614 photo records) for DINOv2 index
  * ``dhm_weak_sft``      — Pairs 1:1 DHM Munich CCP transcripts with NARA card scans (excluding gold NAIDs)

Usage::

    python deployment/mosaic/scripts/prepare_archival_datasets.py \
      --cards-jsonl /path/to/verso-data/nara_rg260/cards/cards.jsonl \
      --out-dir /path/to/verso-data/families \
      --sample-per-family 100 --download-images --pause 0.3
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

MOSAIC_ROOT = Path(__file__).resolve().parents[1]
if str(MOSAIC_ROOT) not in sys.path:
    sys.path.insert(0, str(MOSAIC_ROOT))

from mosaic_sources import paddle_finetune

USER_AGENT = "Verso research (https://github.com/mitdbg/verso)"
ERR_CODE_RE = re.compile(r"\b(?:Ma-B|R|B|Ka|Go|D|Unb|Schloss|Rothschild|Seligmann|Wildenstein)[\s.-]*\d{1,5}(?:/\d+)?\b")


def stratified_sample(rows: list[dict[str, Any]], n: int, *, seed: int = 20261208) -> list[dict[str, Any]]:
    """Deterministic roll-stratified sample across microfilm rolls so no single roll dominates."""
    if len(rows) <= n:
        return list(rows)
    rng = random.Random(seed)
    by_roll: dict[Any, list[dict[str, Any]]] = {}
    for r in rows:
        by_roll.setdefault(r.get("roll"), []).append(r)
    for bucket in by_roll.values():
        rng.shuffle(bucket)
    rolls = sorted(by_roll.keys(), key=lambda x: (-1 if x is None else int(x)))
    chosen: list[dict[str, Any]] = []
    while len(chosen) < n:
        progressed = False
        for roll in rolls:
            if by_roll[roll] and len(chosen) < n:
                chosen.append(by_roll[roll].pop())
                progressed = True
        if not progressed:
            break
    return chosen


def extract_err_silver_target(card: dict[str, Any]) -> dict[str, Any]:
    """Build a best-effort silver/annotation stub for an ERR card from NARA metadata + extractedText."""
    texts = [str(im.get("extracted_text") or "") for im in (card.get("images") or [])]
    blob = "\n".join(texts).strip()
    m_code = ERR_CODE_RE.search(blob) or ERR_CODE_RE.search(str(card.get("title") or ""))
    return {
        "err_code": m_code.group(0) if m_code else None,
        "artist": None,
        "title": card.get("subject_verbatim") or card.get("title") or None,
        "medium": card.get("classification_verbatim") or None,
        "measurements": None,
        "owner": card.get("associated_name_verbatim") or None,
        "collection": None,
        "intake_place": "Jeu de Paume" if "jeu de paume" in blob.lower() else None,
        "intake_date": None,
        "transfers": None,
        "munich_no": card.get("munich_no") or None,
        "linz_no": None,
        "notes": blob[:600] or None,
    }


def download_card_images(
    cards: list[dict[str, Any]],
    img_dir: Path,
    *,
    max_sides: int = 2,
    pause_s: float = 0.3,
) -> tuple[int, int]:
    """Politely download up to ``max_sides`` images per card, skipping already-present files."""
    img_dir.mkdir(parents=True, exist_ok=True)
    ok, fail = 0, 0
    for card in cards:
        naid = int(card["naid"])
        for idx, im in enumerate((card.get("images") or [])[:max_sides]):
            url = im.get("download_url") or im.get("url")
            if not url:
                continue
            out_p = img_dir / f"{naid}_{idx}.jpg"
            if out_p.is_file() and out_p.stat().st_size > 1000:
                ok += 1
                continue
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=30) as resp:
                    data = resp.read()
                out_p.write_bytes(data)
                ok += 1
                if pause_s > 0:
                    time.sleep(pause_s)
            except Exception:
                fail += 1
    return ok, fail


def build_family_manifests(
    cards_jsonl: Path,
    out_dir: Path,
    *,
    sample_per_family: int = 100,
    download_images: bool = False,
    pause_s: float = 0.3,
) -> dict[str, int]:
    """Partition harvested RG 260 cards into family manifests and optional image caches."""
    out_dir.mkdir(parents=True, exist_ok=True)
    buckets: dict[str, list[dict[str, Any]]] = {
        "wiesbaden_marburg": [],
        "err_card": [],
        "munich_photos": [],
    }
    with cards_jsonl.open(encoding="utf-8") as fh:
        for ln in fh:
            if not ln.strip():
                continue
            card = json.loads(ln)
            series = str(card.get("series") or "")
            if series in ("wiesbaden_accessions", "marburg_1", "marburg_2"):
                buckets["wiesbaden_marburg"].append(card)
            elif series in ("err_cards", "err_card_file", "err"):
                buckets["err_card"].append(card)
            elif series in ("munich_photos", "munich_photographs"):
                buckets["munich_photos"].append(card)

    summary: dict[str, int] = {}
    for family, rows in buckets.items():
        fam_dir = out_dir / family
        fam_dir.mkdir(parents=True, exist_ok=True)
        chosen = stratified_sample(rows, sample_per_family)
        summary[f"{family}_total"] = len(rows)
        summary[f"{family}_sampled"] = len(chosen)

        img_dir = fam_dir / "images"
        if download_images and chosen:
            ok, fail = download_card_images(
                chosen, img_dir, max_sides=1 if family == "munich_photos" else 2, pause_s=pause_s
            )
            summary[f"{family}_images_ok"] = ok
            summary[f"{family}_images_fail"] = fail

        manifest_rows: list[dict[str, Any]] = []
        for card in chosen:
            naid = int(card["naid"])
            split = paddle_finetune.split_bucket(str(naid), val_fraction=0.25)
            if family == "munich_photos":
                im0 = (card.get("images") or [{}])[0]
                manifest_rows.append({
                    "id": f"munich-photo:{naid}",
                    "naid": naid,
                    "title": card.get("title_verbatim") or card.get("title"),
                    "image": str(img_dir / f"{naid}_0.jpg"),
                    "url": im0.get("download_url") or im0.get("url"),
                })
            elif family == "err_card":
                im0 = (card.get("images") or [{}])[0]
                manifest_rows.append({
                    "doc_id": str(naid),
                    "side": "front",
                    "split": split,
                    "image": str(img_dir / f"{naid}_0.jpg"),
                    "url": im0.get("download_url") or im0.get("url"),
                    "target": extract_err_silver_target(card),
                })
            else:
                for side, idx in (("front", 0), ("back", 1)):
                    if idx < len(card.get("images") or []):
                        im = (card.get("images") or [])[idx]
                        manifest_rows.append({
                            "doc_id": str(naid),
                            "series": card.get("series"),
                            "side": side,
                            "split": split,
                            "image": str(img_dir / f"{naid}_{idx}.jpg"),
                            "url": im.get("download_url") or im.get("url"),
                            "catalog_subject": card.get("subject_verbatim"),
                            "catalog_classification": card.get("classification_verbatim"),
                        })
        out_jsonl = fam_dir / f"{family}_manifest.jsonl"
        out_jsonl.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in manifest_rows), encoding="utf-8")

    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cards-jsonl", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--sample-per-family", type=int, default=100)
    parser.add_argument("--download-images", action="store_true")
    parser.add_argument("--pause", type=float, default=0.3)
    args = parser.parse_args()

    summary = build_family_manifests(
        args.cards_jsonl,
        args.out_dir,
        sample_per_family=args.sample_per_family,
        download_images=args.download_images,
        pause_s=args.pause,
    )
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
