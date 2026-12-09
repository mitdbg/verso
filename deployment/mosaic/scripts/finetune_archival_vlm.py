#!/usr/bin/env python3
"""Unified multi-family LoRA fine-tuning harness for historical archival OCR in Verso.

Supports all four archival OCR document families with schema-enforced prompts, frozen-vision
LoRA targeting (compatible with PaddleOCR-VL, Qwen2.5-VL, Qwen3-VL, and olmOCR-2), BPE-safe
assistant target concatenation, and optional transfer initialization from an existing LoRA
adapter (e.g., Munich CCP -> Wiesbaden/Marburg CCP):

  * ``munich_ccp``        — Munich CCP property cards (10 front + 4 back fields)
  * ``wiesbaden_marburg`` — Wiesbaden / Marburg CCP property cards (transfer from Munich)
  * ``err_card``          — ERR Jeu de Paume confiscation cards (French/German + ERR codes)
  * ``heidelberg_sale``   — Heidelberg German Sales annotated auction catalog pages (lots + marginalia)

Input dataset format (JSONL, one record per image/side)::

    {
      "doc_id": "167640436",
      "side": "front",
      "image": "/path/to/167640436_0.jpg",
      "target": { ... schema dict ... },
      "split": "train" | "val"   # optional; falls back to leak-free hash split on doc_id
    }

Usage on a CUDA GPU node::

    CUDA_VISIBLE_DEVICES=0 python deployment/mosaic/scripts/finetune_archival_vlm.py \
      --family err_card \
      --model Qwen/Qwen2.5-VL-7B-Instruct \
      --dataset /path/to/verso-data/err_sft.jsonl \
      --out-dir /path/to/verso-data/results/err_lora \
      --epochs 4
"""
from __future__ import annotations

import argparse
import json
import random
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

FAMILY_PROMPTS: dict[tuple[str, str], str] = {
    ("munich_ccp", "front"): (
        "Transcribe this WWII Munich CCP property card FRONT into JSON with keys: "
        + ", ".join(FRONT_KEYS)
        + ". Copy text verbatim; use null for blank fields."
    ),
    ("munich_ccp", "back"): (
        "Transcribe this WWII Munich CCP property card BACK into JSON with keys: "
        + ", ".join(BACK_KEYS)
        + ". Copy text verbatim; use null for blank fields."
    ),
    ("wiesbaden_marburg", "front"): (
        "Transcribe this WWII US Army Wiesbaden/Marburg CCP property card FRONT into JSON with keys: "
        + ", ".join(FRONT_KEYS)
        + ". Copy text verbatim; use null for blank fields."
    ),
    ("wiesbaden_marburg", "back"): (
        "Transcribe this WWII US Army Wiesbaden/Marburg CCP property card BACK into JSON with keys: "
        + ", ".join(BACK_KEYS)
        + ". Copy text verbatim; use null for blank fields."
    ),
    ("err_card", "front"): (
        "Transcribe this WWII ERR Jeu de Paume confiscation card into JSON with keys: "
        "err_code, artist, title, medium, measurements, owner, collection, intake_place, "
        "intake_date, transfers, munich_no, linz_no, notes. Preserve French/German spelling verbatim; use null for blank fields."
    ),
    ("heidelberg_sale", "page"): (
        "Transcribe this historical German auction catalog page into JSON with keys: "
        "sale_house, sale_date, page_no, lots (list of objects with lot_no, artist, title, "
        "measurements, plate_or_frame, provenance_note, estimate, margin_price, margin_buyer). "
        "Keep printed provenance notes (e.g. 'Ehemals...', 'Aus Sammlung...') and plate/frame notes "
        "distinct from handwritten margin prices and buyer names; use null for blank fields."
    ),
}


def prompt_for(family: str, side: str) -> str:
    return FAMILY_PROMPTS.get((family, side)) or FAMILY_PROMPTS.get((family, "front")) or FAMILY_PROMPTS[(family, "page")]


def detect_frozen_vision_lora_regex(model) -> str:
    """Freeze vision encoder parameters and return a LoRA regex matching only LLM + projector projections."""
    for attr in ("visual", "vision_tower", "vision_model"):
        mod = getattr(model, attr, None)
        if mod is not None:
            for p in mod.parameters():
                p.requires_grad = False
    # Matches both PaddleOCR-VL (model.layers.* + mlp_AR.*) and Qwen2.5-VL/Qwen3-VL (model.language_model.layers.* or model.layers.*).
    return (
        r"(?:(?:model\.(?:language_model\.)?layers\.\d+\."
        r"(?:self_attn\.(?:q|k|v|o)_proj|mlp\.(?:gate|up|down)_proj))"
        r"|mlp_AR\.linear_[12])"
    )


def prepare_batch_bpe_safe(processor, image, prompt: str, target_json: str, device):
    """Tokenize prompt and target JSON separately so BPE never merges the trailing space of
    the assistant prefix with the opening '{' token."""
    import torch

    msgs = [{"role": "user", "content": [{"type": "image", "image": image}, {"type": "text", "text": prompt}]}]
    text_prompt = processor.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
    prompt_inputs = processor(text=[text_prompt], images=[image], return_tensors="pt")

    target_ids = processor.tokenizer(target_json, add_special_tokens=False, return_tensors="pt")["input_ids"]
    eos_id = getattr(processor.tokenizer, "eos_token_id", None)
    if eos_id is not None and (target_ids.shape[-1] == 0 or int(target_ids[0, -1]) != int(eos_id)):
        target_ids = torch.cat([target_ids, torch.tensor([[eos_id]], dtype=target_ids.dtype)], dim=1)

    input_ids = torch.cat([prompt_inputs["input_ids"], target_ids], dim=1)
    prompt_len = prompt_inputs["input_ids"].shape[-1]
    labels = input_ids.clone()
    labels[:, :prompt_len] = -100

    batch = {k: v.to(device) for k, v in prompt_inputs.items() if k not in ("input_ids", "attention_mask")}
    batch["input_ids"] = input_ids.to(device)
    if "attention_mask" in prompt_inputs:
        batch["attention_mask"] = torch.cat([prompt_inputs["attention_mask"], torch.ones_like(target_ids)], dim=1).to(device)
    batch["labels"] = labels.to(device)
    return batch


def eval_exact_json(processor, model, val_rows: list[dict[str, Any]], *, max_img_dim: int = 1288) -> dict[str, Any]:
    """Generic held-out field exact/near evaluation across any document family."""
    from PIL import Image
    import torch

    model.eval()
    valid_json = 0
    field_exact = 0
    field_near = 0
    field_total = 0
    empty_exact = 0
    empty_total = 0
    preds: list[dict[str, Any]] = []

    for row in val_rows:
        img = Image.open(row["image"]).convert("RGB")
        if max(img.size) > max_img_dim:
            img.thumbnail((max_img_dim, max_img_dim))
        msgs = [{"role": "user", "content": [{"type": "image", "image": img}, {"type": "text", "text": row["prompt"]}]}]
        text_prompt = processor.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)
        inputs = processor(text=[text_prompt], images=[img], return_tensors="pt").to(model.device)
        with torch.inference_mode():
            out_ids = model.generate(**inputs, max_new_tokens=1024, do_sample=False, use_cache=True)
        raw = processor.decode(out_ids[0][inputs["input_ids"].shape[-1]:], skip_special_tokens=True).strip()
        parsed_obj: dict[str, Any] = {}
        try:
            cleaned = raw.strip()
            if cleaned.startswith("```"):
                import re
                cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.S).strip()
            start, end = cleaned.find("{"), cleaned.rfind("}")
            if start >= 0 and end > start:
                parsed_obj = json.loads(cleaned[start : end + 1])
                if isinstance(parsed_obj, dict):
                    valid_json += 1
        except Exception:
            parsed_obj = {}

        gold = row["target"]
        if isinstance(gold, dict):
            for k, gv in gold.items():
                if isinstance(gv, (list, dict)):
                    g_txt = json.dumps(gv, sort_keys=True, ensure_ascii=False)
                    pv = parsed_obj.get(k)
                    p_txt = json.dumps(pv, sort_keys=True, ensure_ascii=False) if pv is not None else ""
                else:
                    g_txt = str(gv) if gv is not None else ""
                    pv = parsed_obj.get(k)
                    p_txt = str(pv) if pv is not None else ""
                if not nara_pilot.norm_text(g_txt):
                    empty_total += 1
                    if not nara_pilot.norm_text(p_txt):
                        empty_exact += 1
                else:
                    field_total += 1
                    c = nara_pilot.cer(g_txt, p_txt)
                    if nara_pilot.norm_text(g_txt) == nara_pilot.norm_text(p_txt):
                        field_exact += 1
                    if c <= nara_pilot.NEAR_CER:
                        field_near += 1

        preds.append({"doc_id": row["doc_id"], "side": row["side"], "raw": raw, "parsed": parsed_obj})

    return {
        "val_examples": len(val_rows),
        "valid_json": valid_json,
        "field_total": field_total,
        "field_exact_rate": round(field_exact / max(1, field_total), 4),
        "field_near_rate": round(field_near / max(1, field_total), 4),
        "empty_total": empty_total,
        "empty_exact_rate": round(empty_exact / max(1, empty_total), 4),
        "preds": preds,
    }


def main() -> None:
    import torch
    from PIL import Image
    from peft import LoraConfig, PeftModel, get_peft_model
    from transformers import AutoModelForImageTextToText, AutoProcessor

    parser = argparse.ArgumentParser()
    parser.add_argument("--family", choices=("munich_ccp", "wiesbaden_marburg", "err_card", "heidelberg_sale"), required=True)
    parser.add_argument("--model", default="PaddlePaddle/PaddleOCR-VL")
    parser.add_argument("--init-adapter", default=None, help="Optional LoRA adapter to transfer-initialize from")
    parser.add_argument("--dataset", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--epochs", type=int, default=4)
    parser.add_argument("--eval-every", type=int, default=2)
    parser.add_argument("--lr", type=float, default=1.5e-4)
    parser.add_argument("--grad-accum", type=int, default=4)
    parser.add_argument("--val-fraction", type=float, default=0.2)
    parser.add_argument("--max-img-dim", type=int, default=1288)
    args = parser.parse_args()

    raw_rows = [json.loads(ln) for ln in args.dataset.read_text(encoding="utf-8").splitlines() if ln.strip()]
    train_rows, val_rows = [], []
    for r in raw_rows:
        side = str(r.get("side") or ("page" if args.family == "heidelberg_sale" else "front"))
        item = {
            "doc_id": str(r["doc_id"]),
            "side": side,
            "image": str(r["image"]),
            "prompt": r.get("prompt") or prompt_for(args.family, side),
            "target": r["target"],
            "target_json": json.dumps(r["target"], ensure_ascii=False),
        }
        bucket = r.get("split") or paddle_finetune.split_bucket(item["doc_id"], val_fraction=args.val_fraction)
        (val_rows if bucket == "val" else train_rows).append(item)
    print(f"Family={args.family} model={args.model} split: {len(train_rows)} train, {len(val_rows)} val", flush=True)

    device = "cuda" if torch.cuda.is_available() else "cpu"
    major = torch.cuda.get_device_capability()[0] if torch.cuda.is_available() else 0
    dtype = torch.bfloat16 if major >= 8 else torch.float16
    processor = AutoProcessor.from_pretrained(args.model, trust_remote_code=True)
    base_model = AutoModelForImageTextToText.from_pretrained(
        args.model, trust_remote_code=True, dtype=dtype
    ).to(device)
    base_model.config.use_cache = False

    target_regex = detect_frozen_vision_lora_regex(base_model)
    total_params = sum(p.numel() for p in base_model.parameters())
    if total_params > 2_000_000_000:
        # Enable gradient checkpointing on the LLM decoder for 7B+ VLMs so training fits comfortably in 32 GB V100 VRAM.
        lm = getattr(getattr(base_model, "model", base_model), "language_model", None) or base_model
        if hasattr(lm, "gradient_checkpointing_enable"):
            lm.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
            print("Enabled LLM gradient checkpointing for >2B VLM.", flush=True)
    if args.init_adapter:
        print(f"Transfer-initializing LoRA from {args.init_adapter}...", flush=True)
        model = PeftModel.from_pretrained(base_model, args.init_adapter, is_trainable=True)
    else:
        lora_cfg = LoraConfig(
            r=16, lora_alpha=32, lora_dropout=0.05, bias="none", target_modules=target_regex, task_type="CAUSAL_LM"
        )
        model = get_peft_model(base_model, lora_cfg)

    for p in model.parameters():
        if p.requires_grad and p.dtype != torch.float32:
            p.data = p.data.float()
    model.print_trainable_parameters()
    sys.stdout.flush()

    optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=args.lr, weight_decay=0.01)
    scaler = torch.amp.GradScaler("cuda", enabled=(dtype == torch.float16))

    args.out_dir.mkdir(parents=True, exist_ok=True)
    best_exact = -1.0
    best_metrics: dict[str, Any] = {}
    history: list[dict[str, Any]] = []
    t0 = time.time()

    for epoch in range(1, args.epochs + 1):
        model.train()
        model.config.use_cache = False
        optimizer.zero_grad(set_to_none=True)
        loss_sum, steps = 0.0, 0
        order = list(train_rows)
        random.Random(2026 + epoch).shuffle(order)
        for i, ex in enumerate(order, start=1):
            img = Image.open(ex["image"]).convert("RGB")
            if max(img.size) > args.max_img_dim:
                img.thumbnail((args.max_img_dim, args.max_img_dim))
            batch = prepare_batch_bpe_safe(processor, img, ex["prompt"], ex["target_json"], device)
            with torch.amp.autocast("cuda", enabled=(dtype == torch.float16), dtype=dtype):
                out = model(**batch)
                loss = out.loss / args.grad_accum
            scaler.scale(loss).backward()
            loss_sum += float(out.loss.detach().cpu())
            steps += 1
            if i % args.grad_accum == 0 or i == len(order):
                scaler.unscale_(optimizer)
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                scaler.step(optimizer)
                scaler.update()
                optimizer.zero_grad(set_to_none=True)
        mean_loss = loss_sum / max(1, steps)
        print(f"Epoch {epoch}/{args.epochs}: mean_loss={mean_loss:.4f} elapsed={time.time()-t0:.1f}s", flush=True)
        entry: dict[str, Any] = {"epoch": epoch, "train_loss": round(mean_loss, 4)}

        if val_rows and (epoch % args.eval_every == 0 or epoch == args.epochs):
            model.config.use_cache = True
            metrics = eval_exact_json(processor, model, val_rows, max_img_dim=args.max_img_dim)
            print(
                f"  -> Val @ epoch {epoch}: valid_json={metrics['valid_json']}/{metrics['val_examples']} "
                f"exact={metrics['field_exact_rate']:.3f} near={metrics['field_near_rate']:.3f} "
                f"empty={metrics['empty_exact_rate']:.3f}",
                flush=True,
            )
            entry |= {k: v for k, v in metrics.items() if k != "preds"}
            if metrics["field_exact_rate"] > best_exact:
                best_exact = metrics["field_exact_rate"]
                best_metrics = metrics
                model.save_pretrained(args.out_dir / "adapter")
        elif not val_rows and epoch == args.epochs:
            model.save_pretrained(args.out_dir / "adapter")
        history.append(entry)

    report = {
        "family": args.family,
        "model": args.model,
        "init_adapter": args.init_adapter,
        "train_examples": len(train_rows),
        "val_examples": len(val_rows),
        "elapsed_s": round(time.time() - t0, 1),
        "history": history,
        "best_val": {k: v for k, v in best_metrics.items() if k != "preds"},
    }
    (args.out_dir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    if best_metrics.get("preds"):
        (args.out_dir / "val_preds.jsonl").write_text(
            "".join(json.dumps(p, ensure_ascii=False) + "\n" for p in best_metrics["preds"]), encoding="utf-8"
        )
    print(f"Saved report -> {args.out_dir / 'report.json'}", flush=True)


if __name__ == "__main__":
    main()
