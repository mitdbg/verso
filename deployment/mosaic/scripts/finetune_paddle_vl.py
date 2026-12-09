#!/usr/bin/env python3
"""LoRA fine-tuning script for PaddlePaddle/PaddleOCR-VL (0.9B) on labeled NARA property cards.

Trains a lightweight LoRA adapter (r=16, alpha=32) on full-card images -> strict JSON
field transcription (front and back sides separately), using a leak-free card-level
train/val split so validation cards are never seen during training.

Runs on a single Tesla V100-32GB (fp16) in a few minutes.

Usage on a CUDA GPU node::

    CUDA_VISIBLE_DEVICES=0 python deployment/mosaic/scripts/finetune_paddle_vl.py \
      --data-dir /path/to/nara-pilot-data \
      --out-dir results/paddleocr_vl_lora \
      --epochs 6 --eval-every 2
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
    "Transcribe this WWII Munich CCP property card FRONT into JSON with keys: "
    + ", ".join(FRONT_KEYS)
    + ". Copy text verbatim; use null for blank fields."
)
BACK_PROMPT = (
    "Transcribe this WWII Munich CCP property card BACK into JSON with keys: "
    + ", ".join(BACK_KEYS)
    + ". Copy text verbatim; use null for blank fields."
)


def build_examples(data_dir: Path, *, val_fraction: float = 0.25) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    labels = [json.loads(ln) for ln in (data_dir / "labels.jsonl").read_text().splitlines() if ln.strip()]
    img_dir = data_dir / "images"
    train_ex: list[dict[str, Any]] = []
    val_ex: list[dict[str, Any]] = []
    val_labels: list[dict[str, Any]] = []

    for lab in labels:
        naid = int(lab["naid"])
        front_p = img_dir / f"{naid}_0.jpg"
        back_p = img_dir / f"{naid}_1.jpg"
        if not front_p.is_file():
            continue
        bucket = paddle_finetune.split_bucket(str(naid), val_fraction=val_fraction)
        if bucket == "val":
            val_labels.append(lab)
        target_list = val_ex if bucket == "val" else train_ex

        front_target = {k: (lab["fields"].get(k) or {}).get("text") for k in FRONT_KEYS}
        target_list.append({
            "naid": naid,
            "side": "front",
            "image": str(front_p),
            "prompt": FRONT_PROMPT,
            "target_json": json.dumps(front_target, ensure_ascii=False),
        })
        if back_p.is_file():
            back_target = {k: (lab["fields"].get(k) or {}).get("text") for k in BACK_KEYS}
            target_list.append({
                "naid": naid,
                "side": "back",
                "image": str(back_p),
                "prompt": BACK_PROMPT,
                "target_json": json.dumps(back_target, ensure_ascii=False),
            })
    return train_ex, val_ex, val_labels


def prepare_training_batch(processor, image, prompt: str, target_json: str, device):
    import torch

    prompt_msgs = [{"role": "user", "content": [{"type": "image", "image": image}, {"type": "text", "text": prompt}]}]
    prompt_inputs = processor.apply_chat_template(
        prompt_msgs, tokenize=True, add_generation_prompt=True, return_dict=True, return_tensors="pt"
    )
    # Tokenize the assistant JSON separately and concatenate so BPE never merges the
    # trailing space of "Assistant: " with the opening '{"' token (which would otherwise
    # cause labels[:, :prompt_len] = -100 to mask out '{"'!).
    target_ids = processor.tokenizer(
        target_json, add_special_tokens=False, return_tensors="pt"
    )["input_ids"]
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
        attn = torch.cat([prompt_inputs["attention_mask"], torch.ones_like(target_ids)], dim=1)
        batch["attention_mask"] = attn.to(device)
    batch["labels"] = labels.to(device)
    return batch


def evaluate_val(processor, model, val_ex: list[dict[str, Any]], val_labels: list[dict[str, Any]], *, max_img_dim: int = 1288) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    from PIL import Image
    import torch

    model.eval()
    read: dict[int, dict[str, Any]] = {}
    raw_preds: list[dict[str, Any]] = []
    for ex in val_ex:
        naid = ex["naid"]
        side = ex["side"]
        img = Image.open(ex["image"]).convert("RGB")
        if max(img.size) > max_img_dim:
            img.thumbnail((max_img_dim, max_img_dim))
        msgs = [{"role": "user", "content": [{"type": "image", "image": img}, {"type": "text", "text": ex["prompt"]}]}]
        inputs = processor.apply_chat_template(
            msgs, tokenize=True, add_generation_prompt=True, return_dict=True, return_tensors="pt"
        ).to(model.device)
        with torch.inference_mode():
            out_ids = model.generate(**inputs, max_new_tokens=768, do_sample=False, use_cache=True)
        text = processor.decode(out_ids[0][inputs["input_ids"].shape[-1]:], skip_special_tokens=True).strip()
        parsed_fields: dict[str, dict[str, Any]] = {}
        try:
            parsed = paddle_ocr.parse_vl_response(text, model="PaddleOCR-VL-LoRA")
            parsed_fields = parsed["fields"]
        except Exception:
            parsed_fields = {}
        read.setdefault(naid, {"front": {}, "back": {}})[side] = parsed_fields
        raw_preds.append({"naid": naid, "side": side, "raw": text, "parsed": {k: v.get("original") for k, v in parsed_fields.items()}})
    return nara_pilot.score(val_labels, read), raw_preds


def main() -> None:
    import torch
    from PIL import Image
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForImageTextToText, AutoProcessor

    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--model", default="PaddlePaddle/PaddleOCR-VL")
    parser.add_argument("--epochs", type=int, default=8)
    parser.add_argument("--lr", type=float, default=1.5e-4)
    parser.add_argument("--grad-accum", type=int, default=4)
    parser.add_argument("--val-fraction", type=float, default=0.25)
    parser.add_argument("--max-img-dim", type=int, default=1288)
    parser.add_argument("--eval-every", type=int, default=4)
    args = parser.parse_args()

    train_ex, val_ex, val_labels = build_examples(args.data_dir, val_fraction=args.val_fraction)
    print(f"Split: {len(train_ex)} train sides, {len(val_ex)} val sides ({len(val_labels)} val cards)", flush=True)

    device = "cuda" if torch.cuda.is_available() else "cpu"
    major = torch.cuda.get_device_capability()[0] if torch.cuda.is_available() else 0
    dtype = torch.bfloat16 if major >= 8 else torch.float16
    print(f"Loading {args.model} on {device} with dtype={dtype} (sm_{major}x)...", flush=True)
    processor = AutoProcessor.from_pretrained(args.model, trust_remote_code=True)
    base_model = AutoModelForImageTextToText.from_pretrained(
        args.model, trust_remote_code=True, dtype=dtype
    ).to(device)
    base_model.config.use_cache = False
    # Freeze the 27-layer vision encoder so backprop stays inside the LLM + multimodal projector
    # (10x faster, ~5x less VRAM on V100, and avoids overfitting vision features on small card sets).
    if hasattr(base_model, "visual"):
        for p in base_model.visual.parameters():
            p.requires_grad = False

    lora_cfg = LoraConfig(
        r=16,
        lora_alpha=32,
        lora_dropout=0.05,
        bias="none",
        target_modules=r"(?:model\.layers\.\d+\.(?:self_attn\.(?:q|k|v|o)_proj|mlp\.(?:gate|up|down)_proj)|mlp_AR\.linear_[12])",
        task_type="CAUSAL_LM",
    )
    model = get_peft_model(base_model, lora_cfg)
    # Keep trainable LoRA weights in float32 so GradScaler works cleanly on fp16 GPUs (e.g. V100).
    for p in model.parameters():
        if p.requires_grad and p.dtype != torch.float32:
            p.data = p.data.float()
    model.print_trainable_parameters()
    sys.stdout.flush()

    optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=args.lr, weight_decay=0.01)
    scaler = torch.amp.GradScaler("cuda", enabled=(dtype == torch.float16))

    args.out_dir.mkdir(parents=True, exist_ok=True)
    best_exact = -1.0
    best_epoch = 0
    best_val_score: dict[str, Any] = {}
    best_val_preds: list[dict[str, Any]] = []
    history: list[dict[str, Any]] = []

    import random

    t0 = time.time()
    for epoch in range(1, args.epochs + 1):
        model.train()
        model.config.use_cache = False
        optimizer.zero_grad(set_to_none=True)
        loss_sum = 0.0
        steps = 0
        epoch_ex = list(train_ex)
        random.Random(2026 + epoch).shuffle(epoch_ex)
        for i, ex in enumerate(epoch_ex, start=1):
            img = Image.open(ex["image"]).convert("RGB")
            if max(img.size) > args.max_img_dim:
                img.thumbnail((args.max_img_dim, args.max_img_dim))
            batch = prepare_training_batch(processor, img, ex["prompt"], ex["target_json"], device)
            with torch.amp.autocast("cuda", enabled=(dtype == torch.float16), dtype=dtype):
                out = model(**batch)
                loss = out.loss / args.grad_accum
            scaler.scale(loss).backward()
            loss_sum += float(out.loss.detach().cpu())
            steps += 1
            if i % args.grad_accum == 0 or i == len(epoch_ex):
                scaler.unscale_(optimizer)
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                scaler.step(optimizer)
                scaler.update()
                optimizer.zero_grad(set_to_none=True)
            if i % 32 == 0:
                print(f"  epoch {epoch} step {i}/{len(epoch_ex)} loss={loss_sum/steps:.4f} ({time.time()-t0:.1f}s)", flush=True)
        mean_loss = loss_sum / max(1, steps)
        print(f"Epoch {epoch}/{args.epochs}: mean_loss={mean_loss:.4f} elapsed={time.time()-t0:.1f}s", flush=True)
        ep_entry: dict[str, Any] = {"epoch": epoch, "train_loss": round(mean_loss, 4), "elapsed_s": round(time.time() - t0, 1)}

        if epoch % args.eval_every == 0 or epoch == args.epochs:
            model.config.use_cache = True
            val_score, val_preds = evaluate_val(processor, model, val_ex, val_labels, max_img_dim=args.max_img_dim)
            typed_exact = (val_score.get("by_hand") or {}).get("typed", {}).get("exact_rate", 0.0)
            typed_near = (val_score.get("by_hand") or {}).get("typed", {}).get("near_rate", 0.0)
            empty_exact = (val_score.get("by_hand") or {}).get("empty", {}).get("exact_rate", 0.0)
            print(
                f"  -> Val @ epoch {epoch}: typed_exact={typed_exact:.3f} typed_near={typed_near:.3f} empty={empty_exact:.3f}",
                flush=True,
            )
            ep_entry["val_typed_exact"] = typed_exact
            ep_entry["val_typed_near"] = typed_near
            ep_entry["val_empty_exact"] = empty_exact
            if typed_exact > best_exact:
                best_exact = typed_exact
                best_epoch = epoch
                best_val_score = val_score
                best_val_preds = val_preds
                model.save_pretrained(args.out_dir / "adapter")
        history.append(ep_entry)

    report = {
        "model": args.model,
        "epochs": args.epochs,
        "best_epoch": best_epoch,
        "train_sides": len(train_ex),
        "val_cards": len(val_labels),
        "val_naids": [int(lab["naid"]) for lab in val_labels],
        "train_elapsed_s": round(time.time() - t0, 1),
        "history": history,
        "val_score": best_val_score,
    }
    (args.out_dir / "val_report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    (args.out_dir / "val_preds.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in best_val_preds), encoding="utf-8"
    )
    print(f"=== Best Held-out Validation Score (epoch {best_epoch}, {len(val_labels)} val cards) ===", flush=True)
    print(json.dumps(best_val_score.get("by_hand"), indent=2), flush=True)


if __name__ == "__main__":
    main()
