#!/usr/bin/env python3
"""Evaluate PaddlePaddle/PaddleOCR-VL (0.9B, Apache 2.0) on the 60-card NARA RG 260 gold set.

Runs two zero-shot modes (and optional LoRA adapter evaluation) on GPU (V100 fp16 / Ampere bf16):
  1. Full-card ``OCR:`` transcription -> scored both for "contains" recall (comparable to NARA's
     ``extractedText``) and label-delimited field parsing via ``nara_pilot.score``.
  2. Field-cropped ``OCR:`` -> crops Munich card field boxes (using printed form layout) and runs
     ``PaddleOCR-VL`` per field, scored directly with ``nara_pilot.score``.

Usage on a CUDA GPU node::

    CUDA_VISIBLE_DEVICES=0 python deployment/mosaic/scripts/eval_paddle_vl.py \
      --data-dir /path/to/nara-pilot-data \
      --out results/paddleocr_vl_baseline.json \
      --limit 60 --modes full
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path
from typing import Any

# Allow importing mosaic_sources.* when invoked from any working directory.
MOSAIC_ROOT = Path(__file__).resolve().parents[1]
if str(MOSAIC_ROOT) not in sys.path:
    sys.path.insert(0, str(MOSAIC_ROOT))

from mosaic_sources import nara_pilot, nara_read


# Printed form labels on Munich Central Collecting Point property cards (NARA M1946).
# Used strictly as section boundaries when parsing PaddleOCR-VL's full-card transcription
# into fields so multi-line values are preserved and empty fields return None.
_FRONT_STOP_HEADERS: tuple[tuple[str | None, re.Pattern[str]], ...] = (
    (None, re.compile(r"^\s*declassified\s+per\b", re.I)),
    (None, re.compile(r"^\s*nnd\s+project\s+number\b", re.I)),
    (None, re.compile(r"^\s*property\s+card\b", re.I)),
    ("card_number", re.compile(r"^\s*(?:mun\.?\s*(?:no\.?)?|münch\.?\s*(?:nr\.?)?)\s*:?\s*(.*)$", re.I)),
    ("classification", re.compile(r"^\s*classification\s*:?\s*(.*)$", re.I)),
    ("author", re.compile(r"^\s*author\s*:?\s*(.*)$", re.I)),
    ("subject", re.compile(r"^\s*subject\s*:?\s*(.*)$", re.I)),
    ("measurements", re.compile(r"^\s*measur(?:ements?|es?)\s*:?\s*(.*)$", re.I)),
    (None, re.compile(r"^\s*weight\s*:?\s*.*$", re.I)),
    ("material", re.compile(r"^\s*material\s*:?\s*(.*)$", re.I)),
    ("presumed_owner", re.compile(r"^\s*presumed\s+owner\s*:?\s*(.*)$", re.I)),
    (None, re.compile(r"^\s*(?:inv|cat)\.?\s*no\.?\s*:?\s*.*$", re.I)),
    ("depot_possessor", re.compile(r"^\s*(?:(?:depot|former)\s+)?possessor\s*:?\s*(.*)$", re.I)),
    (None, re.compile(r"^\s*depot\s+cat\.?\s*:?\s*.*$", re.I)),
    ("arrival_condition", re.compile(r"^\s*arrival\s+condition\s*:?\s*(.*)$", re.I)),
    ("identifying_marks", re.compile(r"^\s*identifying\s+marks?\s*:?\s*(.*)$", re.I)),
    (None, re.compile(r"^\s*description\s*:?\s*.*$", re.I)),
    (None, re.compile(r"^\s*bibliography\s*:?\s*.*$", re.I)),
    (None, re.compile(r"^\s*(?:photo|for\s+office\s+use|claim\s+no|other\s+photos|neg\.?\s*no|file\s+no|movements)\b.*$", re.I)),
)

_BACK_STOP_HEADERS: tuple[tuple[str | None, re.Pattern[str]], ...] = (
    (None, re.compile(r"^\s*declassified\s+per\b", re.I)),
    (None, re.compile(r"^\s*nnd\s+project\s+number\b", re.I)),
    (None, re.compile(r"^\s*copies\s+of\s+cards\b", re.I)),
    (None, re.compile(r"^\s*forwarded\s*:?\s*.*$", re.I)),
    ("arrival_date", re.compile(r"^\s*arrival\s*(?:date)?\s*:?\s*(.*)$", re.I)),
    ("exit", re.compile(r"^\s*exit\s*:?\s*(.*)$", re.I)),
    ("history_ownership", re.compile(r"^\s*history\s*(?:and|&)?\s*ownership\s*:?\s*(.*)$", re.I)),
    (None, re.compile(r"^\s*condition\s*(?:and|&)?\s*repair(?:\s+record)?\s*:?\s*.*$", re.I)),
    ("location", re.compile(r"^\s*location\s*:?\s*(.*)$", re.I)),
)

_FRONT_SCORED = [f for f in nara_pilot.SCORED_FIELDS if f in nara_read.FRONT_FIELDS]
_BACK_SCORED = [f for f in nara_pilot.SCORED_FIELDS if f in nara_read.BACK_FIELDS]


def _clean_field_value(field: str, lines: list[str]) -> str | None:
    cleaned: list[str] = []
    for ln in lines:
        s = " ".join(ln.split()).strip()
        if not s:
            continue
        if field == "measurements":
            # Drop printed sub-column headers ("L W H" / "L. W. H.")
            if re.fullmatch(r"[LWHlwh.,\s]+", s):
                continue
            s = re.sub(r"^(?:L\.?\s*W\.?\s*H\.?\s*)", "", s).strip()
            s = re.sub(r"\bL\.?\s+W\.?\s+H\.?\b", "", s).strip()
        elif field == "location":
            # Drop empty sub-labels ("House:", "Floor:", "Room:"), keep filled values.
            m = re.match(r"^(?:house|floor|room)\s*:?\s*(.*)$", s, re.I)
            if m:
                s = m.group(1).strip()
        if s:
            cleaned.append(s)
    val = " ".join(cleaned).strip(" :;-")
    return val or None


def parse_full_card_text(text: str, side: str) -> dict[str, dict[str, Any]]:
    """Parse Munich CCP card fields from full-card PaddleOCR-VL output using printed form labels."""
    headers = _FRONT_STOP_HEADERS if side == "front" else _BACK_STOP_HEADERS
    fields = _FRONT_SCORED if side == "front" else _BACK_SCORED
    buckets: dict[str, list[str]] = {f: [] for f in fields}
    active: str | None = None

    for raw_ln in (text or "").splitlines():
        ln = raw_ln.strip()
        if not ln:
            continue
        matched_header = False
        for fname, rx in headers:
            m = rx.match(ln)
            if m:
                active = fname
                if fname is not None and m.lastindex and m.group(1).strip():
                    buckets[fname].append(m.group(1).strip())
                matched_header = True
                break
        if matched_header:
            continue
        if active is not None:
            # On the back side, ignore standalone printed "194" year stubs left of Forwarded.
            if side == "back" and re.fullmatch(r"194\.?", ln):
                continue
            buckets[active].append(ln)

    return {f: {"original": _clean_field_value(f, buckets[f]), "confidence": None} for f in fields}


def crop_template_boxes(image, side: str) -> dict[str, Any]:
    """Crop Munich card field regions using proportional reference-template geometry."""
    w, h = image.size
    ref_w = nara_read.FRONT_WIDTH if side == "front" else nara_read.BACK_WIDTH
    # Reference card scan aspect ratio is roughly 2435 x 1900 (front) / 2457 x 1900 (back)
    sx = w / ref_w
    sy = sx  # keep square pixel scaling
    fields_def = nara_read.FRONT_FIELDS if side == "front" else nara_read.BACK_FIELDS
    anchors = nara_read.FRONT_ANCHORS if side == "front" else nara_read.BACK_ANCHORS
    crops: dict[str, Any] = {}
    for name in nara_pilot.SCORED_FIELDS:
        if name not in fields_def:
            continue
        anchor, rel_rects = fields_def[name]
        ax, ay = anchors[anchor]
        # Union bounding box of the field's rectangles, slightly padded for VLM context
        x0 = min(ax + r[0] for r in rel_rects) * sx
        y0 = min(ay + r[1] for r in rel_rects) * sy
        x1 = max(ax + r[2] for r in rel_rects) * sx
        y1 = max(ay + r[3] for r in rel_rects) * sy
        box = (
            max(0, int(x0 - 15 * sx)),
            max(0, int(y0 - 15 * sy)),
            min(w, int(x1 + 15 * sx)),
            min(h, int(y1 + 15 * sy)),
        )
        if box[2] - box[0] > 20 and box[3] - box[1] > 20:
            crops[name] = image.crop(box)
    return crops


def strip_field_prefix(name: str, text: str) -> str | None:
    """Drop the printed form label at the start of a field crop's OCR text."""
    if not text:
        return None
    s = " ".join(text.split()).strip()
    prefixes = {
        "classification": r"^classification\s*:?\s*",
        "card_number": r"^(?:mun\.?\s*(?:no\.?)?\s*)",
        "author": r"^author\s*:?\s*",
        "subject": r"^subject\s*:?\s*",
        "measurements": r"^measurements?\s*:?\s*",
        "material": r"^material\s*:?\s*",
        "presumed_owner": r"^presumed\s+owner\s*:?\s*",
        "depot_possessor": r"^(?:(?:depot|former)\s+)?possessor\s*:?\s*",
        "arrival_condition": r"^arrival\s+condition\s*:?\s*",
        "identifying_marks": r"^identifying\s+marks?\s*:?\s*",
        "arrival_date": r"^arrival\s*(?:date)?\s*:?\s*",
        "exit": r"^exit\s*:?\s*",
        "history_ownership": r"^history\s*(?:and|&)?\s*ownership\s*:?\s*",
        "location": r"^location\s*:?\s*",
    }
    rx = prefixes.get(name)
    if rx:
        s = re.sub(rx, "", s, flags=re.I).strip()
    # Clean trailing printed sub-labels (e.g. "Weight:", "L. W. H.")
    if name == "measurements":
        s = re.sub(r"\b(?:weight|l\.?\s*w\.?\s*h\.?)\b.*$", "", s, flags=re.I).strip()
    return s or None


def load_paddle_vl(model_id: str, adapter_path: str | None = None, device: str = "cuda"):
    import torch
    from transformers import AutoModelForImageTextToText, AutoProcessor

    major = torch.cuda.get_device_capability()[0] if torch.cuda.is_available() else 0
    dtype = torch.bfloat16 if major >= 8 else torch.float16
    print(f"Loading {model_id} on {device} with dtype={dtype} (sm_{major}x)...", flush=True)
    processor = AutoProcessor.from_pretrained(model_id, trust_remote_code=True)
    model = AutoModelForImageTextToText.from_pretrained(
        model_id,
        trust_remote_code=True,
        dtype=dtype,
    ).to(device).eval()
    if adapter_path:
        from peft import PeftModel

        print(f"Loading LoRA adapter from {adapter_path}...", flush=True)
        model = PeftModel.from_pretrained(model, adapter_path).to(device).eval()
    return processor, model, dtype


def infer_one(processor, model, image, prompt: str = "OCR:", max_new_tokens: int = 512) -> str:
    import torch

    messages = [
        {
            "role": "user",
            "content": [
                {"type": "image", "image": image},
                {"type": "text", "text": prompt},
            ],
        }
    ]
    inputs = processor.apply_chat_template(
        messages,
        tokenize=True,
        add_generation_prompt=True,
        return_dict=True,
        return_tensors="pt",
    ).to(model.device)
    with torch.inference_mode():
        out_ids = model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False, use_cache=True)
    gen_ids = out_ids[0][inputs["input_ids"].shape[-1]:]
    return processor.decode(gen_ids, skip_special_tokens=True).strip()


def main() -> None:
    from PIL import Image

    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", default="PaddlePaddle/PaddleOCR-VL")
    parser.add_argument("--adapter", default=None)
    parser.add_argument("--limit", type=int, default=60)
    parser.add_argument("--modes", default="full,crop", help="Comma-separated: full,crop")
    parser.add_argument("--max-img-dim", type=int, default=1568, help="Max width/height for full-card inference")
    parser.add_argument("--shard-index", type=int, default=0)
    parser.add_argument("--num-shards", type=int, default=1)
    parser.add_argument("--rescore-predictions", nargs="*", type=Path, default=None, help="Merge & rescore existing .predictions.jsonl files without GPU inference")
    args = parser.parse_args()

    labels = [json.loads(ln) for ln in (args.data_dir / "labels.jsonl").read_text().splitlines() if ln.strip()]
    records = {
        int(r["naId"]): r
        for r in (json.loads(ln) for ln in (args.data_dir / "gold_nara_records.jsonl").read_text().splitlines() if ln.strip())
    }
    img_dir = args.data_dir / "images"
    modes = {m.strip() for m in args.modes.split(",") if m.strip()}

    if args.rescore_predictions:
        raw_by_naid: dict[int, dict[str, Any]] = {}
        for p in args.rescore_predictions:
            for ln in p.read_text(encoding="utf-8").splitlines():
                if ln.strip():
                    row = json.loads(ln)
                    raw_by_naid[int(row["naid"])] = row
        chosen = [lab for lab in labels if int(lab["naid"]) in raw_by_naid]
        full_read = {}
        full_contains_input = {}
        for lab in chosen:
            naid = int(lab["naid"])
            row = raw_by_naid[naid]
            ft = row.get("full_front", "")
            bt = row.get("full_back", "")
            full_read[naid] = {
                "front": parse_full_card_text(ft, "front"),
                "back": parse_full_card_text(bt, "back"),
            }
            full_contains_input[naid] = {"images": [{"extracted_text": ft}, {"extracted_text": bt}]}
        summary: dict[str, Any] = {
            "model": args.model,
            "adapter": args.adapter,
            "cards_evaluated": len(chosen),
            "full_contains": nara_pilot.score(chosen, full_contains_input, nara_text=True),
            "full_parsed": nara_pilot.score(chosen, full_read),
        }
        nara_in = {}
        for lab in chosen:
            rec = records.get(int(lab["naid"]), {})
            objs = rec.get("digitalObjects") or []
            nara_in[int(lab["naid"])] = {"images": [{"extracted_text": o.get("extractedText", "")} for o in objs[:2]]}
        summary["nara_extracted_text_contains"] = nara_pilot.score(chosen, nara_in, nara_text=True)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Rescored {len(chosen)} cards -> {args.out}", flush=True)
        for key in ("full_contains", "full_parsed", "nara_extracted_text_contains"):
            print(f"=== {key} ===")
            print(json.dumps(summary[key].get("by_hand"), indent=2))
        return

    processor, model, dtype = load_paddle_vl(args.model, args.adapter)

    full_read: dict[int, dict[str, Any]] = {}
    full_contains_input: dict[int, dict[str, Any]] = {}
    crop_read: dict[int, dict[str, Any]] = {}
    raw_outputs: list[dict[str, Any]] = []

    t0 = time.time()
    all_chosen = [lab for lab in labels if (img_dir / f"{lab['naid']}_0.jpg").is_file()][: args.limit]
    chosen = [lab for i, lab in enumerate(all_chosen) if i % args.num_shards == args.shard_index]
    print(
        f"Evaluating {len(chosen)} cards (shard {args.shard_index}/{args.num_shards}, modes={sorted(modes)}, max_img_dim={args.max_img_dim})...",
        flush=True,
    )

    for idx, lab in enumerate(chosen, start=1):
        naid = int(lab["naid"])
        front_p = img_dir / f"{naid}_0.jpg"
        back_p = img_dir / f"{naid}_1.jpg"
        front_img = Image.open(front_p).convert("RGB")
        back_img = Image.open(back_p).convert("RGB") if back_p.is_file() else None

        card_t0 = time.time()
        entry: dict[str, Any] = {"naid": naid}

        if "full" in modes:
            f_in = front_img.copy()
            if max(f_in.size) > args.max_img_dim:
                f_in.thumbnail((args.max_img_dim, args.max_img_dim))
            front_txt = infer_one(processor, model, f_in, "OCR:", max_new_tokens=1024)
            back_txt = ""
            if back_img is not None:
                b_in = back_img.copy()
                if max(b_in.size) > args.max_img_dim:
                    b_in.thumbnail((args.max_img_dim, args.max_img_dim))
                back_txt = infer_one(processor, model, b_in, "OCR:", max_new_tokens=1024)
            full_read[naid] = {
                "front": parse_full_card_text(front_txt, "front"),
                "back": parse_full_card_text(back_txt, "back"),
            }
            full_contains_input[naid] = {
                "images": [{"extracted_text": front_txt}, {"extracted_text": back_txt}],
            }
            entry["full_front"] = front_txt
            entry["full_back"] = back_txt

        if "crop" in modes:
            c_front: dict[str, dict[str, Any]] = {}
            for fname, cimg in crop_template_boxes(front_img, "front").items():
                raw_txt = infer_one(processor, model, cimg, "OCR:", max_new_tokens=256)
                c_front[fname] = {"original": strip_field_prefix(fname, raw_txt), "raw": raw_txt}
            c_back: dict[str, dict[str, Any]] = {}
            if back_img is not None:
                for fname, cimg in crop_template_boxes(back_img, "back").items():
                    raw_txt = infer_one(processor, model, cimg, "OCR:", max_new_tokens=384)
                    c_back[fname] = {"original": strip_field_prefix(fname, raw_txt), "raw": raw_txt}
            crop_read[naid] = {"front": c_front, "back": c_back}
            entry["crop_front"] = {k: v["original"] for k, v in c_front.items()}
            entry["crop_back"] = {k: v["original"] for k, v in c_back.items()}

        raw_outputs.append(entry)
        dt = time.time() - card_t0
        if idx % 5 == 0 or idx == len(chosen):
            print(f"[{idx}/{len(chosen)}] naid={naid} ({dt:.1f}s, elapsed={time.time()-t0:.1f}s)", flush=True)

    summary: dict[str, Any] = {
        "model": args.model,
        "adapter": args.adapter,
        "dtype": str(dtype),
        "cards_evaluated": len(chosen),
        "elapsed_s": round(time.time() - t0, 1),
    }
    if "full" in modes:
        summary["full_contains"] = nara_pilot.score(chosen, full_contains_input, nara_text=True)
        summary["full_parsed"] = nara_pilot.score(chosen, full_read)
    if "crop" in modes:
        summary["crop_template"] = nara_pilot.score(chosen, crop_read)

    # Include NARA extractedText baseline on the exact same subset for apples-to-apples comparison
    nara_in = {}
    for lab in chosen:
        rec = records.get(int(lab["naid"]), {})
        objs = rec.get("digitalObjects") or []
        nara_in[int(lab["naid"])] = {"images": [{"extracted_text": o.get("extractedText", "")} for o in objs[:2]]}
    summary["nara_extracted_text_contains"] = nara_pilot.score(chosen, nara_in, nara_text=True)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    (args.out.with_suffix(".predictions.jsonl")).write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in raw_outputs),
        encoding="utf-8",
    )
    print(f"Wrote benchmark report to {args.out}", flush=True)
    for key in ("full_contains", "full_parsed", "crop_template", "nara_extracted_text_contains"):
        if key in summary:
            print(f"=== {key} ===")
            print(json.dumps(summary[key].get("by_hand"), indent=2))


if __name__ == "__main__":
    main()
