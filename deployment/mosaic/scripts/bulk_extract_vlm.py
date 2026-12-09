#!/usr/bin/env python3
"""Resumable, multi-GPU sharded bulk VLM extractor for archival card corpora (Munich CCP,
Wiesbaden/Marburg CCP, ERR Card File, Heidelberg German Sales).

Reads an index JSONL (e.g. NARA RG 260 ``cards.jsonl``), shards deterministically across
``--num-shards`` GPU workers, skips any ``doc_id`` already written to the shard output JSONL
(crash/restart safe), downloads scan images on-the-fly if not cached locally, runs a
fine-tuned VLM + LoRA adapter (e.g. ``Qwen2.5-VL-7B-Instruct`` + Munich LoRA), and streams
structured JSON records with full provenance metadata (model, adapter, raw output, timing).

Usage across submit75/submit76 GPUs::

    HF_HUB_OFFLINE=1 HF_HOME=/path/to/hf-cache CUDA_VISIBLE_DEVICES=0 \
      python deployment/mosaic/scripts/bulk_extract_vlm.py \
        --family munich_ccp \
        --series munich_linz,munich_restitutions,munich_transfers,munich_accessions \
        --cards-jsonl /path/to/nara_rg260/cards/cards.jsonl \
        --model Qwen/Qwen2.5-VL-7B-Instruct \
        --adapter /path/to/qwen25_vl_7b_lora/adapter \
        --out-jsonl /path/to/extracted/munich_shard0.jsonl \
        --shard-index 0 --num-shards 4
"""
from __future__ import annotations

import argparse
import io
import json
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

MOSAIC_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
for p in (MOSAIC_ROOT, SCRIPTS_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import finetune_archival_vlm as fav
from mosaic_sources import paddle_ocr

USER_AGENT = "Verso research (https://github.com/mitdbg/verso)"


def load_done_ids(out_jsonl: Path) -> set[str]:
    done: set[str] = set()
    if not out_jsonl.is_file():
        return done
    with out_jsonl.open(encoding="utf-8") as fh:
        for ln in fh:
            if not ln.strip():
                continue
            try:
                row = json.loads(ln)
                if row.get("naid") is not None:
                    done.add(str(row["naid"]))
                elif row.get("doc_id") is not None:
                    done.add(str(row["doc_id"]))
            except ValueError:
                continue
    return done


def fetch_or_open_image(url: str | None, local_path: Path | None, *, pause_s: float = 0.05):
    from PIL import Image

    if local_path is not None and local_path.is_file() and local_path.stat().st_size > 1000:
        return Image.open(local_path).convert("RGB")
    if not url:
        return None
    url = url.replace("https://s3.amazonaws.com/NARAprodstorage/lz/", "https://catalog.archives.gov/medialz/")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = resp.read()
    if local_path is not None:
        local_path.parent.mkdir(parents=True, exist_ok=True)
        local_path.write_bytes(data)
    if pause_s > 0:
        time.sleep(pause_s)
    return Image.open(io.BytesIO(data)).convert("RGB")


def infer_one_side(
    processor,
    model,
    image,
    prompt: str,
    *,
    family: str = "munich_ccp",
    max_img_dim: int = 1288,
    max_new_tokens: int = 768,
) -> tuple[str, dict[str, Any]]:
    import torch

    im = image.copy()
    if max(im.size) > max_img_dim:
        im.thumbnail((max_img_dim, max_img_dim))
    msgs = [{"role": "user", "content": [{"type": "image", "image": im}, {"type": "text", "text": prompt}]}]
    text_prompt = processor.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    inputs = processor(text=[text_prompt], images=[im], return_tensors="pt").to(model.device)
    with torch.inference_mode():
        out_ids = model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False, use_cache=True)
    raw = processor.decode(out_ids[0][inputs["input_ids"].shape[-1]:], skip_special_tokens=True).strip()
    parsed: dict[str, Any] = {}
    if family in ("munich_ccp", "wiesbaden_marburg"):
        try:
            res = paddle_ocr.parse_vl_response(raw, model="bulk-vlm")
            parsed = {k: v.get("original") for k, v in res["fields"].items()}
            return raw, parsed
        except Exception:
            pass
    # Direct JSON parsing for non-Munich schemas (err_card, heidelberg_sale) and fallback.
    try:
        start, end = raw.find("{"), raw.rfind("}")
        if start >= 0 and end > start:
            obj = json.loads(raw[start : end + 1])
            if isinstance(obj, dict):
                parsed = obj
    except Exception:
        parsed = {}
    return raw, parsed


def main() -> None:
    import torch
    from peft import PeftModel
    from transformers import AutoModelForImageTextToText, AutoProcessor

    parser = argparse.ArgumentParser()
    parser.add_argument("--family", choices=("munich_ccp", "wiesbaden_marburg", "err_card", "heidelberg_sale"), required=True)
    parser.add_argument("--series", default="", help="Comma-separated NARA series filter (ordered by priority)")
    parser.add_argument("--cards-jsonl", type=Path, required=True)
    parser.add_argument("--image-cache-dir", type=Path, default=None, help="Optional directory to read/cache downloaded JPEGs")
    parser.add_argument("--model", default="Qwen/Qwen2.5-VL-7B-Instruct")
    parser.add_argument("--adapter", default=None)
    parser.add_argument("--out-jsonl", type=Path, required=True)
    parser.add_argument("--shard-index", type=int, default=0)
    parser.add_argument("--num-shards", type=int, default=1)
    parser.add_argument("--limit", type=int, default=0, help="Optional max cards per shard (0 = all)")
    parser.add_argument("--max-img-dim", type=int, default=1288)
    parser.add_argument("--download-pause", type=float, default=0.05)
    args = parser.parse_args()

    series_order = [s.strip() for s in args.series.split(",") if s.strip()]
    series_rank = {s: i for i, s in enumerate(series_order)}

    cards: list[dict[str, Any]] = []
    with args.cards_jsonl.open(encoding="utf-8") as fh:
        for ln in fh:
            if not ln.strip():
                continue
            row = json.loads(ln)
            if series_order and str(row.get("series") or "") not in series_rank:
                continue
            cards.append(row)

    if series_order:
        cards.sort(key=lambda c: (series_rank.get(str(c.get("series")), 99), int(c.get("naid") or 0)))

    done_ids = load_done_ids(args.out_jsonl)
    shard_cards = [
        c for i, c in enumerate(cards)
        if i % args.num_shards == args.shard_index and str(c.get("naid") or c.get("doc_id")) not in done_ids
    ]
    if args.limit > 0:
        shard_cards = shard_cards[: args.limit]

    print(
        f"Shard {args.shard_index}/{args.num_shards}: {len(shard_cards)} pending "
        f"(total_matching={len(cards)}, already_done={len(done_ids)}, family={args.family})",
        flush=True,
    )
    if not shard_cards:
        return

    device = "cuda" if torch.cuda.is_available() else "cpu"
    major = torch.cuda.get_device_capability()[0] if torch.cuda.is_available() else 0
    dtype = torch.bfloat16 if major >= 8 else torch.float16
    print(f"Loading {args.model} (adapter={args.adapter}) on {device} dtype={dtype}...", flush=True)
    processor = AutoProcessor.from_pretrained(args.model, trust_remote_code=True)
    model = AutoModelForImageTextToText.from_pretrained(
        args.model, trust_remote_code=True, dtype=dtype
    ).to(device).eval()
    if args.adapter:
        model = PeftModel.from_pretrained(model, args.adapter).to(device).eval()

    args.out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    sides = (("front", 0),) if args.family == "err_card" else (("front", 0), ("back", 1))
    t0 = time.time()
    ok = fail = 0

    with args.out_jsonl.open("a", encoding="utf-8") as out_fh:
        for idx, card in enumerate(shard_cards, start=1):
            naid = str(card.get("naid") or card.get("doc_id"))
            imgs = card.get("images") or []
            merged_fields: dict[str, Any] = {}
            raw_sides: dict[str, str] = {}
            side_errors: list[str] = []

            row_sides = ((str(card["side"]), 0),) if (card.get("side") and card.get("image") and not imgs) else sides
            for side_name, side_idx in row_sides:
                local_p = (args.image_cache_dir / f"{naid}_{side_idx}.jpg") if args.image_cache_dir else None
                url = None
                if side_idx < len(imgs):
                    url = imgs[side_idx].get("download_url") or imgs[side_idx].get("url")
                elif side_idx == 0 and card.get("image"):
                    local_p = Path(card["image"])
                try:
                    img = fetch_or_open_image(url, local_p, pause_s=args.download_pause)
                    if img is None:
                        continue
                    prompt = fav.prompt_for(args.family, side_name)
                    raw, parsed = infer_one_side(
                        processor, model, img, prompt, family=args.family, max_img_dim=args.max_img_dim
                    )
                    raw_sides[side_name] = raw
                    for k, v in parsed.items():
                        if v is not None or k not in merged_fields:
                            merged_fields[k] = v
                except Exception as exc:
                    side_errors.append(f"{side_name}: {exc}")

            record = {
                "naid": int(naid) if naid.isdigit() else naid,
                "series": card.get("series"),
                "family": args.family,
                "munich_no": card.get("munich_no"),
                "model": args.model,
                "adapter": str(args.adapter) if args.adapter else None,
                "lora_fields": merged_fields,
                "raw_sides": raw_sides,
                "errors": side_errors,
            }
            out_fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            if idx % 5 == 0 or idx == len(shard_cards):
                out_fh.flush()
            if merged_fields:
                ok += 1
            else:
                fail += 1
            if idx % 10 == 0 or idx == len(shard_cards):
                rate = idx / max(0.1, time.time() - t0)
                print(
                    f"[shard {args.shard_index}] {idx}/{len(shard_cards)} ok={ok} fail={fail} "
                    f"rate={rate*60:.1f} cards/min elapsed={time.time()-t0:.1f}s",
                    flush=True,
                )


if __name__ == "__main__":
    main()
