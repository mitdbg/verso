"""Dataset preparation for fine-tuning open-source PaddleOCR and PaddleOCR-VL on property cards.

Produces two deterministic, card-level split datasets (so front and back of the same card
never leak across train and validation):

1. **PaddleOCR-VL / VLM LoRA SFT JSONL** (``train.jsonl`` / ``val.jsonl``):
   Pairs each card image with strict-JSON target fields from hand-labeled gold sets and/or
   DHM Munich CCP ground-truth transcripts.

2. **PP-OCRv5 recognition label lists** (``rec_gt_train.txt`` / ``rec_gt_val.txt``):
   Tab-separated ``<image_path>\\t<verbatim_text>`` files for fine-tuning PaddleOCR's
   recognition head on wartime typewriter fonts and handwritten annotations.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from .paddle_ocr import CARD_FIELD_PROMPT, CARD_FIELDS


def split_bucket(card_id: str, *, val_fraction: float = 0.2, salt: str = "verso-card-split-v1") -> str:
    """Deterministic card-level split ('train' or 'val') by SHA-256 hash."""
    if not 0.0 <= val_fraction <= 1.0:
        raise ValueError("val_fraction must be between 0 and 1")
    digest = hashlib.sha256(f"{salt}:{card_id}".encode("utf-8")).digest()
    unit = int.from_bytes(digest[:4], "big") / float(1 << 32)
    return "val" if unit < val_fraction else "train"


def export_vl_sft_jsonl(
    examples: Iterable[Mapping[str, Any]],
    out_dir: Path,
    *,
    val_fraction: float = 0.2,
    prompt: str = CARD_FIELD_PROMPT,
) -> dict[str, int]:
    """Export card-image + labeled-field examples into PaddleOCR-VL / Qwen-VL LoRA SFT JSONL.

    Each input example expects:
    - ``card_id`` (str): card identifier used for leak-free train/val splitting
    - ``image`` (str | Path): path to card scan
    - ``side`` ('front' | 'back' | None): card side
    - ``fields`` (Mapping[str, str | None]): target field values (verbatim)
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    buckets: dict[str, list[dict[str, Any]]] = {"train": [], "val": []}

    for ex in examples:
        cid = str(ex["card_id"])
        img = str(ex["image"])
        raw_fields = ex.get("fields") or {}
        target = {"side": ex.get("side")}
        for field in CARD_FIELDS:
            if field in raw_fields:
                val = raw_fields[field]
                target[field] = str(val).strip() if val is not None and str(val).strip() else None
        row = {
            "card_id": cid,
            "image": img,
            "messages": [
                {"role": "user", "content": prompt},
                {"role": "assistant", "content": json.dumps(target, ensure_ascii=False, sort_keys=True)},
            ],
        }
        buckets[split_bucket(cid, val_fraction=val_fraction)].append(row)

    counts = {}
    for split, rows in buckets.items():
        path = out_dir / f"{split}.jsonl"
        path.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows),
            encoding="utf-8",
        )
        counts[split] = len(rows)
    return counts


def export_paddle_rec_labels(
    crops: Iterable[Mapping[str, Any]],
    out_dir: Path,
    *,
    val_fraction: float = 0.2,
) -> dict[str, int]:
    """Export field-crop recognition labels in PaddleOCR ``rec_gt_{train,val}.txt`` format.

    Each item expects ``card_id``, ``crop_path``, and ``text``. Tabs/newlines in labels are
    collapsed to single spaces as required by PaddleOCR's ``SimpleDataSet``.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    buckets: dict[str, list[str]] = {"train": [], "val": []}

    for item in crops:
        text = " ".join(str(item.get("text") or "").split()).strip()
        if not text:
            continue
        cid = str(item["card_id"])
        crop_path = str(item["crop_path"])
        buckets[split_bucket(cid, val_fraction=val_fraction)].append(f"{crop_path}\t{text}\n")

    counts = {}
    for split, lines in buckets.items():
        (out_dir / f"rec_gt_{split}.txt").write_text("".join(lines), encoding="utf-8")
        counts[split] = len(lines)
    return counts


def pair_nara_with_dhm_transcripts(
    nara_cards: Iterable[Mapping[str, Any]],
    dhm_transcripts: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Pair NARA M1946 card records with matching DHM Munich CCP transcripts by Munich number.

    Produces weak-supervision training examples (keeping ``source: 'dhm_ccp'`` explicit) that
    can supplement hand-labeled cards for PaddleOCR-VL fine-tuning.
    """
    paired: list[dict[str, Any]] = []
    for card in nara_cards:
        mu = str(card.get("munich_no") or "").lstrip("0").strip()
        if not mu or mu not in dhm_transcripts:
            continue
        dhm = dhm_transcripts[mu]
        images = card.get("images") or []
        if not images:
            continue
        front_path = images[0].get("local_path") or images[0].get("path")
        if not front_path:
            continue
        paired.append({
            "card_id": f"nara:{card.get('naid', mu)}",
            "source": "dhm_ccp",
            "image": str(front_path),
            "side": "front",
            "fields": {
                "card_number": dhm.get("munich_no_verbatim") or mu,
                "classification": dhm.get("object_type"),
                "author": dhm.get("artist"),
                "subject": dhm.get("title"),
                "measurements": dhm.get("measurements"),
                "material": dhm.get("material"),
                "depot_possessor": dhm.get("depot"),
                "presumed_owner": dhm.get("former_owner"),
            },
        })
    return paired
