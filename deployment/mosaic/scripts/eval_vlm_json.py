#!/usr/bin/env python3
"""Evaluate any HuggingFace AutoModelForImageTextToText VLM (e.g. Qwen2.5-VL-7B-Instruct,
Qwen3-VL-8B-Instruct, PaddleOCR-VL + LoRA) on labeled archival card sets via direct JSON output.

Usage on a CUDA GPU node::

    CUDA_VISIBLE_DEVICES=0 python deployment/mosaic/scripts/eval_vlm_json.py \
      --model Qwen/Qwen2.5-VL-7B-Instruct \
      --data-dir /path/to/nara-pilot-data \
      --out results/qwen25_vl_7b_val12.json \
      --split val --max-img-dim 1288
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

MOSAIC_ROOT = Path(__file__).resolve().parents[1]
if str(MOSAIC_ROOT) not in sys.path:
    sys.path.insert(0, str(MOSAIC_ROOT))

from mosaic_sources import nara_pilot, nara_read, paddle_finetune, paddle_ocr

FRONT_KEYS = [f for f in nara_pilot.SCORED_FIELDS if f in nara_read.FRONT_FIELDS]
BACK_KEYS = [f for f in nara_pilot.SCORED_FIELDS if f in nara_read.BACK_FIELDS]

FRONT_PROMPT = (
    "You are transcribing a WWII Munich Central Collecting Point property card (FRONT side). "
    "Return ONLY a single valid JSON object with exact keys: "
    + ", ".join(FRONT_KEYS)
    + ". Copy typed and handwritten text verbatim (preserve German/French spelling, dates, and numbers); "
    "exclude printed form labels (e.g. 'L W H', 'Property Card Art', 'Declassified per Executive Order'); "
    "use null for blank fields."
)

BACK_PROMPT = (
    "You are transcribing a WWII Munich Central Collecting Point property card (BACK side). "
    "Return ONLY a single valid JSON object with exact keys: "
    + ", ".join(BACK_KEYS)
    + ". Copy typed and handwritten text verbatim (preserve German/French spelling, dates, stamps, and notes); "
    "exclude empty printed form labels ('House:', 'Floor:', 'Room:', '194'); "
    "use null for blank fields."
)


def load_vlm(model_id: str, adapter_path: str | None = None, device: str = "cuda"):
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


def infer_json_side(processor, model, image, prompt: str, *, max_new_tokens: int = 768) -> str:
    import torch

    msgs = [{"role": "user", "content": [{"type": "image", "image": image}, {"type": "text", "text": prompt}]}]
    text_prompt = processor.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    inputs = processor(text=[text_prompt], images=[image], return_tensors="pt").to(model.device)
    with torch.inference_mode():
        out_ids = model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False, use_cache=True)
    gen_ids = out_ids[0][inputs["input_ids"].shape[-1]:]
    return processor.decode(gen_ids, skip_special_tokens=True).strip()


def main() -> None:
    from PIL import Image

    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="Qwen/Qwen2.5-VL-7B-Instruct")
    parser.add_argument("--adapter", default=None)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--split", choices=("all", "val", "train"), default="val")
    parser.add_argument("--val-fraction", type=float, default=0.25)
    parser.add_argument("--max-img-dim", type=int, default=1288)
    parser.add_argument("--limit", type=int, default=60)
    args = parser.parse_args()

    labels = [json.loads(ln) for ln in (args.data_dir / "labels.jsonl").read_text().splitlines() if ln.strip()]
    img_dir = args.data_dir / "images"
    chosen = [lab for lab in labels if (img_dir / f"{lab['naid']}_0.jpg").is_file()]
    if args.split != "all":
        chosen = [
            lab for lab in chosen
            if paddle_finetune.split_bucket(str(lab["naid"]), val_fraction=args.val_fraction) == args.split
        ]
    chosen = chosen[: args.limit]
    print(f"Evaluating {len(chosen)} cards (split={args.split}, model={args.model})...", flush=True)

    processor, model, dtype = load_vlm(args.model, args.adapter)
    read: dict[int, dict[str, Any]] = {}
    raw_preds: list[dict[str, Any]] = []
    valid_json = 0
    total_sides = 0
    t0 = time.time()

    for idx, lab in enumerate(chosen, start=1):
        naid = int(lab["naid"])
        card_out: dict[str, dict[str, Any]] = {"front": {}, "back": {}}
        for side, suffix, prompt in (("front", "0", FRONT_PROMPT), ("back", "1", BACK_PROMPT)):
            img_p = img_dir / f"{naid}_{suffix}.jpg"
            if not img_p.is_file():
                continue
            total_sides += 1
            img = Image.open(img_p).convert("RGB")
            if max(img.size) > args.max_img_dim:
                img.thumbnail((args.max_img_dim, args.max_img_dim))
            raw = infer_json_side(processor, model, img, prompt)
            parsed_fields: dict[str, dict[str, Any]] = {}
            try:
                parsed = paddle_ocr.parse_vl_response(raw, model=args.model, adapter=args.adapter)
                parsed_fields = parsed["fields"]
                valid_json += 1
            except Exception:
                parsed_fields = {}
            card_out[side] = parsed_fields
            raw_preds.append({
                "naid": naid,
                "side": side,
                "raw": raw,
                "parsed": {k: v.get("original") for k, v in parsed_fields.items()},
            })
        read[naid] = card_out
        if idx % 3 == 0 or idx == len(chosen):
            print(f"[{idx}/{len(chosen)}] naid={naid} valid_json={valid_json}/{total_sides} elapsed={time.time()-t0:.1f}s", flush=True)

    scores = nara_pilot.score(chosen, read)
    report = {
        "model": args.model,
        "adapter": args.adapter,
        "dtype": str(dtype),
        "split": args.split,
        "cards_evaluated": len(chosen),
        "valid_json_sides": valid_json,
        "total_sides": total_sides,
        "elapsed_s": round(time.time() - t0, 1),
        "score": scores,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    args.out.with_suffix(".predictions.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in raw_preds),
        encoding="utf-8",
    )
    print(f"Wrote {args.out} (valid_json={valid_json}/{total_sides}, elapsed={report['elapsed_s']}s)", flush=True)
    print("=== by_hand ===", flush=True)
    print(json.dumps(scores.get("by_hand"), indent=2), flush=True)


if __name__ == "__main__":
    main()
