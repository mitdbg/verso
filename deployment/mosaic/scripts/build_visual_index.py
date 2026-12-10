#!/usr/bin/env python3
"""Build a DINOv2 / SigLIP visual similarity candidate index between wartime archival
photographs (e.g., NARA Munich CCP Photographs NAID 541599) and museum painting images.

All matches are strictly surfaced as human-reviewable visual candidates — never as
automated provenance assertions.

Usage on a CUDA GPU node::

    CUDA_VISIBLE_DEVICES=0 python deployment/mosaic/scripts/build_visual_index.py \
      --query-manifest /path/to/munich_photos.jsonl \
      --gallery-manifest /path/to/museum_paintings.jsonl \
      --out /path/to/visual_candidates.jsonl \
      --model facebook/dinov2-large --top-k 10
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

CANDIDATE_LABEL = "Automated visual similarity candidate (DINOv2/SigLIP) — requires human verification."


def embed_images(
    rows: list[dict[str, Any]],
    *,
    model_id: str,
    batch_size: int = 32,
    device: str = "cuda",
):
    import torch
    import torch.nn.functional as F
    from PIL import Image
    from transformers import AutoImageProcessor, AutoModel

    major = torch.cuda.get_device_capability()[0] if torch.cuda.is_available() else 0
    dtype = torch.bfloat16 if major >= 8 else torch.float16
    processor = AutoImageProcessor.from_pretrained(model_id)
    model = AutoModel.from_pretrained(model_id, dtype=dtype).to(device).eval()

    kept: list[dict[str, Any]] = []
    vecs: list[torch.Tensor] = []
    for i in range(0, len(rows), batch_size):
        chunk = rows[i : i + batch_size]
        imgs = []
        valid_chunk = []
        for r in chunk:
            p = Path(r["image"])
            if not p.is_file():
                continue
            try:
                imgs.append(Image.open(p).convert("RGB"))
                valid_chunk.append(r)
            except Exception:
                continue
        if not imgs:
            continue
        inputs = processor(images=imgs, return_tensors="pt").to(device)
        if "pixel_values" in inputs:
            inputs["pixel_values"] = inputs["pixel_values"].to(dtype)
        with torch.inference_mode():
            out = model(**inputs)
            if hasattr(out, "pooler_output") and out.pooler_output is not None:
                emb = out.pooler_output
            else:
                emb = out.last_hidden_state[:, 0]
            emb = F.normalize(emb.float(), dim=-1).cpu()
        vecs.append(emb)
        kept.extend(valid_chunk)
    if not vecs:
        return kept, None
    return kept, torch.cat(vecs, dim=0)


def main() -> None:
    import torch

    parser = argparse.ArgumentParser()
    parser.add_argument("--query-manifest", type=Path, required=True, help="JSONL with {id, image, ...} (e.g. Munich CCP photos)")
    parser.add_argument("--gallery-manifest", type=Path, required=True, help="JSONL with {id, image, ...} (e.g. museum paintings)")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--model", default="facebook/dinov2-large")
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--min-score", type=float, default=0.55)
    parser.add_argument("--batch-size", type=int, default=32)
    args = parser.parse_args()

    t0 = time.time()
    queries = [json.loads(ln) for ln in args.query_manifest.read_text().splitlines() if ln.strip()]
    gallery = [json.loads(ln) for ln in args.gallery_manifest.read_text().splitlines() if ln.strip()]

    device = "cuda" if torch.cuda.is_available() else "cpu"
    q_rows, q_vecs = embed_images(queries, model_id=args.model, batch_size=args.batch_size, device=device)
    g_rows, g_vecs = embed_images(gallery, model_id=args.model, batch_size=args.batch_size, device=device)
    if q_vecs is None or g_vecs is None:
        raise SystemExit("No valid images found in query or gallery manifest.")

    sims = q_vecs @ g_vecs.T
    k = min(args.top_k, len(g_rows))
    top_scores, top_idx = torch.topk(sims, k=k, dim=1)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    written = 0
    with args.out.open("w", encoding="utf-8") as fh:
        for qi, q in enumerate(q_rows):
            cands = []
            for rank in range(k):
                sc = float(top_scores[qi, rank])
                if sc < args.min_score:
                    continue
                g = g_rows[int(top_idx[qi, rank])]
                cands.append({
                    "rank": rank + 1,
                    "gallery_id": g["id"],
                    "score": round(sc, 4),
                    "gallery_title": g.get("title"),
                    "gallery_institution": g.get("institution"),
                })
            if cands:
                written += 1
                fh.write(json.dumps({
                    "query_id": q["id"],
                    "model": args.model,
                    "label": CANDIDATE_LABEL,
                    "candidates": cands,
                }, ensure_ascii=False) + "\n")
    print(f"Indexed {len(q_rows)} queries x {len(g_rows)} gallery -> {written} matches in {time.time()-t0:.1f}s", flush=True)


if __name__ == "__main__":
    main()
