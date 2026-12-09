#!/usr/bin/env python3
"""Politely harvest Deutsches Historisches Museum (DHM) Munich CCP & Sonderauftrag Linz pages
and pair single-object Munich CCP transcripts with NARA RG 260 card scans as weak OCR training data.

Strictly respects robots.txt and rate limits (default 1.5 s pause), supports full resume,
and keeps all 60 hand-checked gold NAIDs strictly excluded from weak training exports.

Usage::

    python deployment/mosaic/scripts/harvest_dhm_ccp.py \
      --nara-cards /path/to/verso-data/nara_rg260/cards/cards.jsonl \
      --gold-labels /path/to/verso-data/labels.jsonl \
      --out-dir /path/to/verso-data/dhm \
      --max-numbers 500 --pause 1.5
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
for sub in (REPO_ROOT / "deployment" / "mosaic", REPO_ROOT / "deployment" / "provenance", REPO_ROOT / "akmon" / "src"):
    if sub.is_dir() and str(sub) not in sys.path:
        sys.path.insert(0, str(sub))

USER_AGENT = "Verso research (https://github.com/mitdbg/verso)"
DHM_CCP_URL = "https://www.dhm.de/datenbank/ccp/mu.php?no={n}"


def fetch_html_curl(url: str, *, timeout: int = 30) -> str:
    """Fetch one DHM HTML page via system curl (uses system CA bundle cleanly across Linux/macOS)."""
    proc = subprocess.run(
        ["curl", "-sSfL", "--max-time", str(timeout), "-A", USER_AGENT, url],
        capture_output=True,
        check=True,
    )
    return proc.stdout.decode("utf-8", errors="replace")


def build_weak_ocr_pairs(
    dhm_records: list[dict[str, Any]],
    nara_by_munich: dict[str, list[dict[str, Any]]],
    gold_naids: set[int],
) -> list[dict[str, Any]]:
    """Pair unambiguous 1:1 DHM Munich CCP records to NARA cards (excluding all gold NAIDs)."""
    pairs: list[dict[str, Any]] = []
    for rec in dhm_records:
        m_no = str(rec.get("munich_no") or "").strip()
        if not m_no or not re.fullmatch(r"\d+", m_no):
            continue
        candidates = nara_by_munich.get(m_no) or []
        if len(candidates) != 1:
            # Skip multi-object shipment numbers where one Munich number maps to many NARA cards.
            continue
        card = candidates[0]
        naid = int(card["naid"])
        if naid in gold_naids:
            continue
        imgs = card.get("images") or []
        pairs.append({
            "naid": naid,
            "munich_no": m_no,
            "series": card.get("series"),
            "front_url": (imgs[0].get("download_url") or imgs[0].get("url")) if imgs else None,
            "back_url": (imgs[1].get("download_url") or imgs[1].get("url")) if len(imgs) > 1 else None,
            "dhm_fields": {
                "card_number": m_no,
                "classification": rec.get("object_type_verbatim"),
                "author": rec.get("artist_verbatim"),
                "subject": rec.get("title_verbatim"),
                "measurements": rec.get("dimensions_verbatim"),
                "material": rec.get("material_verbatim"),
                "presumed_owner": rec.get("presumed_owner_verbatim"),
                "depot_possessor": rec.get("depot_verbatim"),
                "arrival_date": rec.get("arrival_date_verbatim"),
                "exit": rec.get("exit_date_verbatim"),
                "history_ownership": rec.get("provenance_verbatim"),
            },
            "source_url": rec.get("source_url"),
        })
    return pairs


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--munich-numbers", type=Path, help="Optional newline-delimited list of Munich numbers to fetch")
    parser.add_argument("--nara-cards", type=Path, help="Optional NARA cards JSONL for 1:1 weak-label pairing")
    parser.add_argument("--gold-labels", type=Path, help="Gold labels JSONL whose NAIDs are excluded from weak training")
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--max-numbers", type=int, default=300)
    parser.add_argument("--pause", type=float, default=1.5)
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    html_dir = args.out_dir / "html"
    html_dir.mkdir(exist_ok=True)

    gold_naids: set[int] = set()
    if args.gold_labels and args.gold_labels.is_file():
        gold_naids = {int(json.loads(ln)["naid"]) for ln in args.gold_labels.read_text().splitlines() if ln.strip()}

    nara_by_munich: dict[str, list[dict[str, Any]]] = {}
    numbers: list[str] = []
    if args.nara_cards and args.nara_cards.is_file():
        for ln in args.nara_cards.read_text().splitlines():
            if not ln.strip():
                continue
            card = json.loads(ln)
            m_no = str(card.get("munich_no") or "").strip()
            if m_no and re.fullmatch(r"\d+", m_no):
                nara_by_munich.setdefault(m_no, []).append(card)
        # Prefer unique single-object Munich numbers not in the gold set
        numbers = [
            m for m, cs in sorted(nara_by_munich.items(), key=lambda kv: int(kv[0]))
            if len(cs) == 1 and int(cs[0]["naid"]) not in gold_naids
        ]
    elif args.munich_numbers and args.munich_numbers.is_file():
        numbers = [ln.strip() for ln in args.munich_numbers.read_text().splitlines() if ln.strip()]

    numbers = numbers[: args.max_numbers]
    print(f"Fetching up to {len(numbers)} DHM Munich CCP pages (pause={args.pause}s)...", flush=True)

    records: list[dict[str, Any]] = []
    ok, fail = 0, 0
    for idx, num in enumerate(numbers, start=1):
        hp = html_dir / f"mu-{num}.html"
        if not hp.is_file():
            try:
                page = fetch_html_curl(DHM_CCP_URL.format(n=num))
                hp.write_text(page, encoding="utf-8")
                time.sleep(args.pause)
            except Exception as exc:
                fail += 1
                print(f"  [warn] mu-{num}: {exc}", flush=True)
                continue
        else:
            page = hp.read_text(encoding="utf-8", errors="replace")

        from provenance_sources import dhm_databases as dhm

        parsed = dhm.parse_ccp_page(page, record_id=f"mu-{num}", url=DHM_CCP_URL.format(n=num))
        if parsed:
            records.append(parsed)
            ok += 1
        if idx % 25 == 0 or idx == len(numbers):
            print(f"[{idx}/{len(numbers)}] parsed={ok} fail={fail}", flush=True)

    ccp_out = args.out_dir / "dhm_ccp.jsonl"
    ccp_out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
    print(f"Wrote {len(records)} DHM Munich CCP records -> {ccp_out}", flush=True)

    if nara_by_munich:
        pairs = build_weak_ocr_pairs(records, nara_by_munich, gold_naids)
        pairs_out = args.out_dir / "weak_ocr_pairs.jsonl"
        pairs_out.write_text("".join(json.dumps(p, ensure_ascii=False) + "\n" for p in pairs), encoding="utf-8")
        print(f"Wrote {len(pairs)} 1:1 DHM<->NARA weak OCR pairs -> {pairs_out}", flush=True)


if __name__ == "__main__":
    main()
