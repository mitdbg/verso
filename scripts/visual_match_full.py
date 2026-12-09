#!/usr/bin/env python3
"""Full-Corpus Multi-Vector + Multi-Object Crop + Geometric Visual Matching Pipeline.

Scales Verso's 2-stage coarse-to-fine visual matching architecture across the entire
89k+ archival photo and open museum painting corpus on multi-GPU clusters (e.g.
submit75 3x V100-32GB), storing only compact float16 multi-vector embeddings and
thumbnails on CEPH.

Pipeline stages:
  1. **Multi-Object / Wall / Catalog Crop Detection (``detect_artwork_crops``):**
     Detects distinct framed artworks / catalog plates inside multi-object archival
     photographs using adaptive edge contours + rectangularity + NMS (up to 4 crops
     per image), addressing the MOSAIC challenge of walls, tables, and catalog pages.
  2. **Multi-GPU DINOv2-base Extraction (``--stage embed``):**
     Extracts both global CLS (768-d) and 4x4 spatial patch + CLS (17 x 768-d)
     float16 embeddings across shards (one process per GPU).
  3. **Coarse-to-Fine Symmetric ColBERT MaxSim Retrieval + Parallel RootSIFT/MAGSAC
     Verification (``--stage match``):**
     - Evaluates Dense Global vs Multi-Vector MaxSim on all gold cross-source pairs.
     - Retrieves top-K candidates across all 28k+ Munich CCP photos (+ sub-crops)
       against all 60k+ museum/Wikidata paintings on GPU.
     - Geometrically verifies top candidates in parallel across CPUs using RootSIFT
       + ``cv2.USAC_MAGSAC`` homography + convex-quad non-degeneracy checks.
     - Exports novel verified matches (strictly excluding already-linked pairs) as
       unmerged ``visual_candidate`` JSONL for Akmon ingestion (zero opaque scores).
"""
from __future__ import annotations

import argparse
import concurrent.futures
import io
import json
import math
import os
import tarfile
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image


class TarImageStore:
    """Thread/process-safe indexed reader over ``images.tar`` or ``images/`` directory."""

    def __init__(self, work_dir: Path) -> None:
        self.tar_path = work_dir / "images.tar"
        self.img_dir = work_dir / "images"
        self._offsets: dict[str, tuple[int, int]] = {}
        self._use_tar = self.tar_path.is_file()
        if self._use_tar:
            idx_path = work_dir / "images.tar.idx.json"
            if idx_path.is_file():
                self._offsets = json.loads(idx_path.read_text(encoding="utf-8"))
            else:
                with tarfile.open(self.tar_path, "r") as tf:
                    for m in tf.getmembers():
                        if m.isfile():
                            self._offsets[Path(m.name).name] = (m.offset_data, m.size)
                try:
                    idx_path.write_text(json.dumps(self._offsets), encoding="utf-8")
                except Exception:
                    pass

    def has(self, name: str) -> bool:
        if self._use_tar:
            return name in self._offsets
        return (self.img_dir / name).is_file()

    def read_bytes(self, name: str) -> bytes | None:
        if self._use_tar:
            loc = self._offsets.get(name)
            if loc is None:
                return None
            off, sz = loc
            with self.tar_path.open("rb") as fh:
                fh.seek(off)
                return fh.read(sz)
        p = self.img_dir / name
        return p.read_bytes() if p.is_file() else None

    def open_pil(self, name: str) -> Image.Image | None:
        raw = self.read_bytes(name)
        if not raw:
            return None
        with Image.open(io.BytesIO(raw)) as im:
            return im.convert("RGB")


def crop_foreground(img: Image.Image, margin: float = 0.05) -> Image.Image:
    w, h = img.size
    if w < 64 or h < 64:
        return img
    dx, dy = int(w * margin), int(h * margin)
    return img.crop((dx, dy, w - dx, h - dy))


def _box_iou(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    if inter == 0:
        return 0.0
    area_a = max(1, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / float(area_a + area_b - inter)


def detect_artwork_crops(
    raw_bytes: bytes,
    *,
    max_crops: int = 3,
    min_area_frac: float = 0.06,
    max_area_frac: float = 0.72,
) -> list[tuple[int, int, int, int]]:
    """Detect distinct framed artworks / catalog plates inside a multi-object image.

    Returns normalized pixel boxes ``(x1, y1, x2, y2)`` in original image coordinates
    when >= 2 distinct non-overlapping artwork regions exist (or 1 tight inner painting
    inside a wide archival mount / wall margin occupying < 72% of the frame).
    """
    arr = np.frombuffer(raw_bytes, np.uint8)
    gray = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    if gray is None:
        return []
    orig_h, orig_w = gray.shape
    if orig_w < 140 or orig_h < 140:
        return []

    scale = min(1.0, 512.0 / max(orig_w, orig_h))
    sw, sh = max(64, int(orig_w * scale)), max(64, int(orig_h * scale))
    small = cv2.resize(gray, (sw, sh), interpolation=cv2.INTER_AREA) if scale < 1.0 else gray
    img_area = float(sw * sh)

    blur = cv2.GaussianBlur(small, (5, 5), 0)
    v = float(np.median(blur))
    lo = int(max(15, 0.55 * v))
    hi = int(min(240, max(lo + 30, 1.35 * v)))
    edges = cv2.Canny(blur, lo, hi)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (5, 5))
    closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, kernel, iterations=2)

    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    candidates: list[tuple[float, tuple[int, int, int, int]]] = []
    for cnt in contours:
        x, y, w, h = cv2.boundingRect(cnt)
        area = float(w * h)
        frac = area / img_area
        if frac < min_area_frac or frac > max_area_frac:
            continue
        aspect = w / float(max(h, 1))
        if aspect < 0.30 or aspect > 3.2:
            continue
        # Require rectangularity / substantial contour fill (reject thin stray lines or text headers)
        c_area = cv2.contourArea(cnt)
        if c_area / max(area, 1.0) < 0.42:
            continue
        # Reject top-strip NARA microfilm header stamps
        if y < int(sh * 0.14) and h < int(sh * 0.22):
            continue
        # Require visual texture inside the box (reject blank cardboard margins)
        roi = small[y : y + h, x : x + w]
        if float(np.std(roi)) < 16.0:
            continue
        bx = (
            int(x / scale),
            int(y / scale),
            min(orig_w, int((x + w) / scale)),
            min(orig_h, int((y + h) / scale)),
        )
        candidates.append((frac * (c_area / max(area, 1.0)), bx))

    candidates.sort(key=lambda t: t[0], reverse=True)
    selected: list[tuple[int, int, int, int]] = []
    for _score, box in candidates:
        if any(_box_iou(box, prev) > 0.40 for prev in selected):
            continue
        selected.append(box)
        if len(selected) >= max_crops:
            break
    return selected


def load_dinov2(device: torch.device, model_name: str = "facebook/dinov2-base"):
    from transformers import AutoImageProcessor, AutoModel

    proc = AutoImageProcessor.from_pretrained(model_name)
    model = AutoModel.from_pretrained(model_name).to(device).eval()
    return proc, model


@torch.inference_mode()
def embed_shard(
    work_dir: Path,
    *,
    device_str: str,
    model_name: str,
    shard_index: int,
    num_shards: int,
    batch_size: int = 96,
    grid_size: int = 4,
    detect_crops_for_kinds: set[str] | None = None,
) -> None:
    store = TarImageStore(work_dir)
    manifest = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8"))
    detect_crops_for_kinds = detect_crops_for_kinds or {"photo"}

    # Build deduplicated list of (file, detect_crops_bool)
    file_wants_crop: dict[str, bool] = {}
    for row in manifest:
        fn = row["file"]
        wants = row["kind"] in detect_crops_for_kinds
        file_wants_crop[fn] = file_wants_crop.get(fn, False) or wants

    all_files = sorted(file_wants_crop.keys())
    shard_files = [fn for i, fn in enumerate(all_files) if i % num_shards == shard_index]
    device = torch.device(device_str if torch.cuda.is_available() else "cpu")
    print(
        f"[embed-shard {shard_index}/{num_shards}] device={device}, files={len(shard_files):,}/{len(all_files):,}",
        flush=True,
    )
    proc, model = load_dinov2(device, model_name)

    globals_list: list[np.ndarray] = []
    multi_list: list[np.ndarray] = []
    keys_out: list[str] = []  # "file.jpg" or "file.jpg#crop0:x1,y1,x2,y2"
    buf_imgs: list[Image.Image] = []
    buf_keys: list[str] = []
    crop_count = 0

    def _flush() -> None:
        if not buf_imgs:
            return
        inputs = proc(images=buf_imgs, return_tensors="pt").to(device)
        with torch.amp.autocast("cuda", dtype=torch.float16, enabled=(device.type == "cuda")):
            out = model(**inputs).last_hidden_state
        out = out.float()
        cls_tok = F.normalize(out[:, 0, :], p=2, dim=-1)
        patch_toks = out[:, 1:, :]
        B, P, D = patch_toks.shape
        side = int(math.isqrt(P))
        if side * side == P:
            spatial = patch_toks.transpose(1, 2).reshape(B, D, side, side)
            pooled = F.adaptive_avg_pool2d(spatial, (grid_size, grid_size)).flatten(2).transpose(1, 2)
            mv = torch.cat([cls_tok.unsqueeze(1), F.normalize(pooled, p=2, dim=-1)], dim=1)
        else:
            mv = cls_tok.unsqueeze(1).repeat(1, 1 + grid_size * grid_size, 1)
        globals_list.append(cls_tok.cpu().numpy().astype(np.float16))
        multi_list.append(mv.cpu().numpy().astype(np.float16))
        keys_out.extend(buf_keys)
        buf_imgs.clear()
        buf_keys.clear()

    t0 = time.monotonic()
    for idx, fn in enumerate(shard_files, 1):
        raw = store.read_bytes(fn)
        if not raw:
            continue
        try:
            with Image.open(io.BytesIO(raw)) as im_raw:
                im = im_raw.convert("RGB")
        except Exception:
            continue
        buf_imgs.append(crop_foreground(im))
        buf_keys.append(fn)

        if file_wants_crop.get(fn):
            boxes = detect_artwork_crops(raw)
            for ci, (x1, y1, x2, y2) in enumerate(boxes):
                try:
                    sub = im.crop((x1, y1, x2, y2))
                    if sub.size[0] >= 48 and sub.size[1] >= 48:
                        buf_imgs.append(sub)
                        buf_keys.append(f"{fn}#crop{ci}:{x1},{y1},{x2},{y2}")
                        crop_count += 1
                except Exception:
                    continue

        if len(buf_imgs) >= batch_size:
            _flush()
        if idx % 3000 == 0:
            dt = time.monotonic() - t0
            print(
                f"  [shard {shard_index}] {idx:,}/{len(shard_files):,} files "
                f"({len(keys_out):,} embeds, {crop_count:,} crops, {len(keys_out)/max(dt,1e-3):.0f} emb/s)",
                flush=True,
            )
    _flush()

    g_arr = np.concatenate(globals_list, axis=0) if globals_list else np.zeros((0, 768), dtype=np.float16)
    m_arr = np.concatenate(multi_list, axis=0) if multi_list else np.zeros((0, 1 + grid_size * grid_size, 768), dtype=np.float16)
    out_path = work_dir / f"embeddings_shard{shard_index}.npz"
    np.savez(out_path, keys=np.array(keys_out, dtype=object), global_cls=g_arr, multi_vec=m_arr)
    dt = time.monotonic() - t0
    print(
        f"[embed-shard {shard_index}] SAVED {out_path.name}: {len(keys_out):,} embeds "
        f"({crop_count:,} multi-object crops) in {dt:.1f}s",
        flush=True,
    )


def _geo_verify_worker(args: tuple[str, str, str, tuple[int, int, int, int] | None]) -> dict[str, Any]:
    """ProcessPool worker: RootSIFT + USAC_MAGSAC geometric verification."""
    tar_path_str, name_a, name_b, crop_box = args
    # Use process-local cached index
    store: TarImageStore = _WORKER_STORE["store"]

    def _load_gray(name: str, box: tuple[int, int, int, int] | None = None, max_dim: int = 640):
        raw = store.read_bytes(name)
        if not raw:
            return None
        im = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_GRAYSCALE)
        if im is None:
            return None
        h, w = im.shape
        if box is not None:
            x1, y1, x2, y2 = box
            im = im[max(0, y1) : min(h, y2), max(0, x1) : min(w, x2)]
        else:
            im = im[int(h * 0.04) : max(int(h * 0.96), 1), int(w * 0.04) : max(int(w * 0.96), 1)]
        h, w = im.shape
        if h < 32 or w < 32:
            return None
        scale = max_dim / float(max(h, w))
        if scale < 1.0:
            im = cv2.resize(im, (max(int(w * scale), 32), max(int(h * scale), 32)), interpolation=cv2.INTER_AREA)
        return im

    g1 = _load_gray(name_a, crop_box)
    g2 = _load_gray(name_b, None)
    if g1 is None or g2 is None:
        return {"verified": False, "inliers": 0, "good_matches": 0, "inlier_ratio": 0.0}

    sift = cv2.SIFT_create(nfeatures=1500)
    kp1, des1 = sift.detectAndCompute(g1, None)
    kp2, des2 = sift.detectAndCompute(g2, None)
    if des1 is None or des2 is None or len(kp1) < 12 or len(kp2) < 12:
        return {"verified": False, "inliers": 0, "good_matches": 0, "inlier_ratio": 0.0}

    des1 = np.sqrt(des1 / (des1.sum(axis=1, keepdims=True) + 1e-7)).astype(np.float32)
    des2 = np.sqrt(des2 / (des2.sum(axis=1, keepdims=True) + 1e-7)).astype(np.float32)

    bf = cv2.BFMatcher(cv2.NORM_L2)
    raw_matches = bf.knnMatch(des1, des2, k=2)
    good = [m for pair in raw_matches if len(pair) == 2 for m, n in [pair] if m.distance < 0.78 * n.distance]
    if len(good) < 12:
        return {"verified": False, "inliers": 0, "good_matches": len(good), "inlier_ratio": 0.0}

    pts1 = np.float32([kp1[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    pts2 = np.float32([kp2[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    method = getattr(cv2, "USAC_MAGSAC", cv2.RANSAC)
    H, mask = cv2.findHomography(pts1, pts2, method, 5.0)
    if H is None or mask is None:
        return {"verified": False, "inliers": 0, "good_matches": len(good), "inlier_ratio": 0.0}

    inliers = int(mask.ravel().sum())
    ratio = inliers / max(len(good), 1)
    det = float(np.linalg.det(H[:2, :2]))
    geom_ok = 0.08 <= abs(det) <= 15.0
    # Verify projected corners form a convex non-collapsed quadrilateral
    if geom_ok:
        h1, w1 = g1.shape
        corners = np.float32([[0, 0], [w1, 0], [w1, h1], [0, h1]]).reshape(-1, 1, 2)
        proj = cv2.perspectiveTransform(corners, H)
        if proj is None or not cv2.isContourConvex(proj.astype(np.float32)):
            geom_ok = False
    verified = bool(geom_ok and inliers >= 22 and ratio >= 0.32)
    return {"verified": verified, "inliers": inliers, "good_matches": len(good), "inlier_ratio": round(ratio, 3)}


_WORKER_STORE: dict[str, Any] = {}


def _init_worker(work_dir_str: str) -> None:
    _WORKER_STORE["store"] = TarImageStore(Path(work_dir_str))


@torch.inference_mode()
def run_match_and_verify(
    work_dir: Path,
    *,
    device_str: str,
    num_shards: int,
    stage1_k: int = 48,
    top_k_verify: int = 3,
    min_mv_sim: float = 0.56,
    max_verify_pairs: int = 12000,
    workers: int = 16,
) -> None:
    t0 = time.monotonic()
    manifest = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8"))
    gold_pairs = json.loads((work_dir / "gold_pairs.json").read_text(encoding="utf-8"))
    existing_edges_raw = json.loads((work_dir / "existing_edges.json").read_text(encoding="utf-8"))
    existing_set: set[tuple[str, str]] = set()
    for a, bs in existing_edges_raw.items():
        for b in bs:
            existing_set.add((a, b))
            existing_set.add((b, a))

    # Load all embedded shards
    keys_all: list[str] = []
    g_parts: list[np.ndarray] = []
    m_parts: list[np.ndarray] = []
    for s in range(num_shards):
        p = work_dir / f"embeddings_shard{s}.npz"
        d = np.load(p, allow_pickle=True)
        keys_all.extend(str(k) for k in d["keys"].tolist())
        g_parts.append(d["global_cls"])
        m_parts.append(d["multi_vec"])
    g_all = np.concatenate(g_parts, axis=0)
    m_all = np.concatenate(m_parts, axis=0)
    key_to_idx = {k: i for i, k in enumerate(keys_all)}
    print(
        f"[match] Loaded {len(keys_all):,} embeddings across {num_shards} shards "
        f"(global={g_all.shape}, multi={m_all.shape})",
        flush=True,
    )

    # Index crops per filename
    crops_by_file: dict[str, list[str]] = {}
    for k in keys_all:
        if "#crop" in k:
            base = k.split("#crop", 1)[0]
            crops_by_file.setdefault(base, []).append(k)

    # Partition queries (Munich CCP photos + sub-crops) vs gallery (museum_open, museum, wikidata, wikidata_entry)
    gallery_kinds = {"museum_open", "museum", "wikidata_entry", "wikidata"}
    query_items: list[dict[str, Any]] = []
    gallery_items: list[dict[str, Any]] = []
    seen_gal_file: set[str] = set()
    for row in manifest:
        fn = row["file"]
        if fn not in key_to_idx:
            continue
        if row["kind"] == "photo":
            query_items.append({**row, "emb_key": fn, "crop_box": None, "is_crop": False})
            for ck in crops_by_file.get(fn, []):
                box_s = ck.split(":", 1)[1]
                box = tuple(int(v) for v in box_s.split(","))
                query_items.append({**row, "emb_key": ck, "crop_box": box, "is_crop": True})
        elif row["kind"] in gallery_kinds:
            # Keep one representative record per unique gallery file (prefer museum / wikidata over dupes)
            if fn not in seen_gal_file:
                seen_gal_file.add(fn)
                gallery_items.append({**row, "emb_key": fn})

    # Map every gallery file to all its record_ids for gold checking
    file_to_gal_idx = {g["file"]: i for i, g in enumerate(gallery_items)}
    q_indices = np.array([key_to_idx[q["emb_key"]] for q in query_items], dtype=np.int64)
    g_indices = np.array([key_to_idx[g["emb_key"]] for g in gallery_items], dtype=np.int64)
    print(
        f"[match] Queries={len(query_items):,} (including {sum(1 for q in query_items if q['is_crop']):,} multi-object crops) "
        f"vs Gallery={len(gallery_items):,} paintings",
        flush=True,
    )

    device = torch.device(device_str if torch.cuda.is_available() else "cpu")
    gg_t = torch.from_numpy(g_all[g_indices]).to(device=device, dtype=torch.float16)  # [G, 768]
    gm_t = torch.from_numpy(m_all[g_indices]).to(device=device, dtype=torch.float16)  # [G, 17, 768]

    Q = len(query_items)
    top_dense_idx = np.zeros((Q, 10), dtype=np.int32)
    top_mv_idx = np.zeros((Q, 10), dtype=np.int32)
    top_mv_sim = np.zeros((Q, 10), dtype=np.float32)

    q_chunk = 256
    t_ret = time.monotonic()
    for start in range(0, Q, q_chunk):
        end = min(start + q_chunk, Q)
        sub_idx = q_indices[start:end]
        qg = torch.from_numpy(g_all[sub_idx]).to(device=device, dtype=torch.float16)  # [B, 768]
        qm = torch.from_numpy(m_all[sub_idx]).to(device=device, dtype=torch.float16)  # [B, 17, 768]

        # Stage 1a: Exact dense cosine shortlist [B, G] -> top stage1_k
        d_scores = torch.matmul(qg, gg_t.T)  # [B, G] fp16
        d_vals, d_inds = torch.topk(d_scores.float(), k=min(stage1_k, len(gallery_items)), dim=1)
        top_dense_idx[start:end] = d_inds[:, :10].cpu().numpy().astype(np.int32)

        # Stage 1b: Exact symmetric ColBERT 4x4 MaxSim on the top stage1_k shortlist [B, K, 17, 768]
        B_cur, K_cur = d_inds.shape
        cand_gm = gm_t[d_inds]  # [B, K, 17, 768]
        # sim: [B, K, M_q, M_g]
        sim = torch.einsum("bmd,bknd->bkmn", qm, cand_gm)
        q2g = sim.max(dim=3).values.mean(dim=2)
        g2q = sim.max(dim=2).values.mean(dim=2)
        mv_scores = (0.5 * (q2g + g2q)).float()  # [B, K]

        mv_vals, mv_rel = torch.topk(mv_scores, k=min(10, K_cur), dim=1)
        mv_abs = torch.gather(d_inds, 1, mv_rel)
        top_mv_idx[start:end] = mv_abs.cpu().numpy().astype(np.int32)
        top_mv_sim[start:end] = mv_vals.cpu().numpy().astype(np.float32)

        if end % 8192 == 0 or end == Q:
            print(f"  [retrieve] {end:,}/{Q:,} queries ranked in {time.monotonic()-t_ret:.1f}s", flush=True)

    # Free GPU tensors before CPU verification
    del gg_t, gm_t
    if device.type == "cuda":
        torch.cuda.empty_cache()

    # Evaluate on Gold Cross-Source Pairs (full-frame query rows)
    full_q_by_rec: dict[str, int] = {
        q["record_id"]: i for i, q in enumerate(query_items) if not q["is_crop"]
    }
    eval_stats = {"gold_evaluated": 0, "dense_r1": 0, "dense_r5": 0, "dense_r10": 0, "mv_r1": 0, "mv_r5": 0, "mv_r10": 0, "mv_mrr_sum": 0.0, "dense_mrr_sum": 0.0}
    gold_verify_jobs: list[tuple[str, str, str, None]] = []
    hard_neg_jobs: list[tuple[str, str, str, None]] = []
    for gp in gold_pairs:
        qi = full_q_by_rec.get(gp["query_record_id"])
        gi = file_to_gal_idx.get(gp["gallery_file"])
        if qi is None or gi is None:
            continue
        eval_stats["gold_evaluated"] += 1
        d_list = top_dense_idx[qi].tolist()
        m_list = top_mv_idx[qi].tolist()
        if gi in d_list:
            rk = d_list.index(gi) + 1
            eval_stats["dense_mrr_sum"] += 1.0 / rk
            if rk == 1:
                eval_stats["dense_r1"] += 1
            if rk <= 5:
                eval_stats["dense_r5"] += 1
            if rk <= 10:
                eval_stats["dense_r10"] += 1
        if gi in m_list:
            rk = m_list.index(gi) + 1
            eval_stats["mv_mrr_sum"] += 1.0 / rk
            if rk == 1:
                eval_stats["mv_r1"] += 1
            if rk <= 5:
                eval_stats["mv_r5"] += 1
            if rk <= 10:
                eval_stats["mv_r10"] += 1
        gold_verify_jobs.append((str(work_dir), gp["query_file"], gp["gallery_file"], None))
        # Hard negative: highest-ranked non-gold gallery item
        for cand_g in m_list:
            if cand_g != gi:
                hard_neg_jobs.append((str(work_dir), gp["query_file"], gallery_items[cand_g]["file"], None))
                break

    # Collect novel high-scoring candidate pairs to geometrically verify (deduplicated by record_a, record_b)
    novel_pool: list[tuple[float, int, int]] = []
    seen_pair: set[tuple[str, str]] = set()
    for qi in range(Q):
        qrow = query_items[qi]
        q_rid = qrow["record_id"]
        for rnk in range(top_k_verify):
            sim_v = float(top_mv_sim[qi, rnk])
            if sim_v < min_mv_sim:
                continue
            gi = int(top_mv_idx[qi, rnk])
            grow = gallery_items[gi]
            g_rid = grow["record_id"]
            if (q_rid, g_rid) in existing_set:
                continue
            pk = (q_rid, g_rid)
            if pk in seen_pair:
                continue
            seen_pair.add(pk)
            novel_pool.append((sim_v, qi, gi))

    novel_pool.sort(key=lambda t: t[0], reverse=True)
    novel_pool = novel_pool[:max_verify_pairs]
    print(
        f"[verify] Verifying {len(gold_verify_jobs):,} gold + {len(hard_neg_jobs):,} hard-neg + "
        f"{len(novel_pool):,} novel candidates across {workers} CPU workers...",
        flush=True,
    )

    novel_jobs = [
        (str(work_dir), query_items[qi]["file"], gallery_items[gi]["file"], query_items[qi]["crop_box"])
        for _sim, qi, gi in novel_pool
    ]
    with concurrent.futures.ProcessPoolExecutor(
        max_workers=workers, initializer=_init_worker, initargs=(str(work_dir),)
    ) as ex:
        gold_res = list(ex.map(_geo_verify_worker, gold_verify_jobs, chunksize=16))
        neg_res = list(ex.map(_geo_verify_worker, hard_neg_jobs, chunksize=16))
        novel_res = list(ex.map(_geo_verify_worker, novel_jobs, chunksize=32))

    gold_tp = sum(1 for r in gold_res if r["verified"])
    neg_fp = sum(1 for r in neg_res if r["verified"])

    verified_candidates: list[dict[str, Any]] = []
    # Cap at <= 2 verified matches per photo & <= 3 per gallery painting to guarantee cleanliness
    q_cap: dict[str, int] = {}
    g_cap: dict[str, int] = {}
    crop_hits = 0
    for (sim_v, qi, gi), gres in zip(novel_pool, novel_res):
        if not gres["verified"]:
            continue
        qrow = query_items[qi]
        grow = gallery_items[gi]
        q_rid, g_rid = qrow["record_id"], grow["record_id"]
        if q_cap.get(q_rid, 0) >= 2 or g_cap.get(g_rid, 0) >= 3:
            continue
        q_cap[q_rid] = q_cap.get(q_rid, 0) + 1
        g_cap[g_rid] = g_cap.get(g_rid, 0) + 1
        is_crop = bool(qrow["is_crop"])
        if is_crop:
            crop_hits += 1
        region_note = " (detected artwork crop region)" if is_crop else ""
        verified_candidates.append({
            "a_record_id": q_rid,
            "b_record_id": g_rid,
            "a_kind": qrow["kind"],
            "b_kind": grow["kind"],
            "a_title": qrow["title"],
            "b_title": grow["title"],
            "b_artist": grow["artist"],
            "a_file": qrow["file"],
            "b_file": grow["file"],
            "is_crop_match": is_crop,
            "crop_bbox": list(qrow["crop_box"]) if qrow["crop_box"] else None,
            "inliers": gres["inliers"],
            "good_matches": gres["good_matches"],
            "inlier_ratio": gres["inlier_ratio"],
            "public_why": (
                f"Multi-vector visual + geometric keypoint candidate between {qrow['kind']} and "
                f"{grow['kind']}{region_note} — verified by {gres['inliers']} RootSIFT/MAGSAC "
                f"inliers; awaiting side-by-side researcher review (kept unmerged)"
            ),
        })

    n_gold = max(eval_stats["gold_evaluated"], 1)
    report = {
        "corpus_queries": Q,
        "corpus_query_crops": sum(1 for q in query_items if q["is_crop"]),
        "corpus_gallery": len(gallery_items),
        "gold_evaluated": eval_stats["gold_evaluated"],
        "dense_recall_at_1": round(eval_stats["dense_r1"] / n_gold, 4),
        "dense_recall_at_5": round(eval_stats["dense_r5"] / n_gold, 4),
        "dense_recall_at_10": round(eval_stats["dense_r10"] / n_gold, 4),
        "dense_mrr": round(eval_stats["dense_mrr_sum"] / n_gold, 4),
        "multivec_recall_at_1": round(eval_stats["mv_r1"] / n_gold, 4),
        "multivec_recall_at_5": round(eval_stats["mv_r5"] / n_gold, 4),
        "multivec_recall_at_10": round(eval_stats["mv_r10"] / n_gold, 4),
        "multivec_mrr": round(eval_stats["mv_mrr_sum"] / n_gold, 4),
        "geometric_gold_recall": round(gold_tp / max(len(gold_res), 1), 4),
        "geometric_gold_tp": gold_tp,
        "geometric_hard_neg_fpr": round(neg_fp / max(len(neg_res), 1), 4),
        "geometric_hard_neg_fp": neg_fp,
        "novel_candidates_verified": len(verified_candidates),
        "novel_crop_region_matches": crop_hits,
        "elapsed_s": round(time.monotonic() - t0, 1),
    }
    out_jsonl = work_dir / "visual_candidates_full.jsonl"
    out_jsonl.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in verified_candidates),
        encoding="utf-8",
    )
    (work_dir / "full_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("[match] COMPLETE:\n" + json.dumps(report, indent=2), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Full-corpus Verso multi-vector visual matching pipeline.")
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--stage", choices=("embed", "match"), required=True)
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--model", default="facebook/dinov2-base")
    parser.add_argument("--shard-index", type=int, default=0)
    parser.add_argument("--num-shards", type=int, default=3)
    parser.add_argument("--batch-size", type=int, default=96)
    parser.add_argument("--min-mv-sim", type=float, default=0.56)
    parser.add_argument("--max-verify-pairs", type=int, default=12000)
    parser.add_argument("--workers", type=int, default=16)
    args = parser.parse_args()

    if args.stage == "embed":
        embed_shard(
            args.work_dir,
            device_str=args.device,
            model_name=args.model,
            shard_index=args.shard_index,
            num_shards=args.num_shards,
            batch_size=args.batch_size,
        )
    else:
        run_match_and_verify(
            args.work_dir,
            device_str=args.device,
            num_shards=args.num_shards,
            min_mv_sim=args.min_mv_sim,
            max_verify_pairs=args.max_verify_pairs,
            workers=args.workers,
        )


if __name__ == "__main__":
    main()
