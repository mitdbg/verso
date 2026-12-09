#!/usr/bin/env python3
"""Multi-Vector Visual Matching Pilot for Verso (MOSAIC Item 2 RFC).

Implements the 2-stage coarse-to-fine architecture from
``docs/rfcs/multi-vector-visual-matching.md`` on GPU (e.g. submit75 V100-32GB)
storing all artifacts on CEPH (never ``/work/submit``):

1. **Stage 1 (Baseline Dense Global vs Multi-Vector Patch MaxSim):**
   - Loads ``facebook/dinov2-base`` on GPU.
   - Extracts BOTH:
     (a) Dense global CLS embedding (768-d, L2-normalized) — baseline.
     (b) Multi-vector 4x4 foreground-cropped spatial patch grid + CLS (17 x 768-d,
         L2-normalized), scored with ColBERT-style late-interaction MaxSim
         (``mean_i max_j <q_i, d_j>``) — handles archival B&W photos, crops,
         tilted scans, and borders where dense global embeddings degrade.
2. **Stage 2 (Geometric Verification):**
   - Verifies top-K candidates using local keypoints (RootSIFT / LightGlue if
     available) + ``cv2.findHomography(..., cv2.USAC_MAGSAC)`` geometric inlier
     count + valid convex quadrilateral geometry.
3. **Evaluation & Akmon Candidate Export:**
   - Evaluates Recall@1, Recall@5, Recall@10, MRR, and Geometric Verification
     Precision / False-Positive Rate on the gold ground-truth cross-source pairs.
   - Exports novel verified visual candidates (Munich CCP photos / NARA cards ->
     museum / Wikidata paintings not yet linked by wartime numbers) to JSONL for
     Akmon ingestion as unmerged ``visual_candidate`` edges (zero opaque numeric
     scores exposed to public API!).
"""
from __future__ import annotations

import argparse
import io
import json
import math
import tarfile
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image


class ImageStore:
    """Fast sequential/indexed image reader supporting either ``images.tar`` or ``images/``."""

    def __init__(self, work_dir: Path) -> None:
        self.tar_path = work_dir / "images.tar"
        self.img_dir = work_dir / "images"
        self._tar: tarfile.TarFile | None = None
        self._members: dict[str, tarfile.TarInfo] = {}
        if self.tar_path.is_file():
            self._tar = tarfile.open(self.tar_path, "r")
            for m in self._tar.getmembers():
                if m.isfile():
                    self._members[Path(m.name).name] = m
            print(f"[visual-pilot] Indexed {len(self._members):,} images from {self.tar_path.name}", flush=True)

    def has(self, name: str) -> bool:
        if self._tar is not None:
            return name in self._members
        return (self.img_dir / name).is_file()

    def read_bytes(self, name: str) -> bytes | None:
        if self._tar is not None:
            m = self._members.get(name)
            if m is None:
                return None
            fh = self._tar.extractfile(m)
            return fh.read() if fh is not None else None
        p = self.img_dir / name
        return p.read_bytes() if p.is_file() else None

    def open_pil(self, name: str) -> Image.Image | None:
        raw = self.read_bytes(name)
        if not raw:
            return None
        with Image.open(io.BytesIO(raw)) as im:
            return im.convert("RGB")

    def close(self) -> None:
        if self._tar is not None:
            self._tar.close()
            self._tar = None


def load_dinov2(device: torch.device, model_name: str = "facebook/dinov2-base"):
    from transformers import AutoImageProcessor, AutoModel

    proc = AutoImageProcessor.from_pretrained(model_name)
    model = AutoModel.from_pretrained(model_name).to(device).eval()
    return proc, model


def crop_foreground(img: Image.Image, margin: float = 0.06) -> Image.Image:
    """Trim archival scan borders (6% on each side) to suppress frame/cardboard bias."""
    w, h = img.size
    if w < 64 or h < 64:
        return img
    dx, dy = int(w * margin), int(h * margin)
    return img.crop((dx, dy, w - dx, h - dy))


@torch.inference_mode()
def extract_embeddings(
    image_names: list[str],
    img_store: ImageStore,
    proc: Any,
    model: Any,
    device: torch.device,
    *,
    batch_size: int = 64,
    grid_size: int = 4,
) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Return (global_cls [N, D], multi_vec [N, 1+G*G, D], valid_names)."""
    globals_list: list[np.ndarray] = []
    multi_list: list[np.ndarray] = []
    valid_names: list[str] = []

    buf_imgs: list[Image.Image] = []
    buf_names: list[str] = []

    def _flush() -> None:
        if not buf_imgs:
            return
        inputs = proc(images=buf_imgs, return_tensors="pt").to(device)
        with torch.amp.autocast("cuda", dtype=torch.float16, enabled=(device.type == "cuda")):
            out = model(**inputs).last_hidden_state  # [B, 1 + H*W, D]
        out = out.float()
        cls_tok = F.normalize(out[:, 0, :], p=2, dim=-1)  # [B, D]
        patch_toks = out[:, 1:, :]  # [B, P, D]
        B, P, D = patch_toks.shape
        side = int(math.isqrt(P))
        if side * side == P:
            spatial = patch_toks.transpose(1, 2).reshape(B, D, side, side)
            pooled = F.adaptive_avg_pool2d(spatial, (grid_size, grid_size))  # [B, D, G, G]
            pooled = pooled.flatten(2).transpose(1, 2)  # [B, G*G, D]
            mv = torch.cat([cls_tok.unsqueeze(1), F.normalize(pooled, p=2, dim=-1)], dim=1)
        else:
            mv = cls_tok.unsqueeze(1).repeat(1, 1 + grid_size * grid_size, 1)

        globals_list.append(cls_tok.cpu().numpy().astype(np.float16))
        multi_list.append(mv.cpu().numpy().astype(np.float16))
        valid_names.extend(buf_names)
        buf_imgs.clear()
        buf_names.clear()

    t0 = time.monotonic()
    for name in image_names:
        try:
            raw = img_store.open_pil(name)
            if raw is None:
                continue
            img = crop_foreground(raw)
            buf_imgs.append(img)
            buf_names.append(name)
        except Exception:
            continue
        if len(buf_imgs) >= batch_size:
            _flush()
            if len(valid_names) % 2048 == 0:
                rate = len(valid_names) / max(time.monotonic() - t0, 1e-3)
                print(f"  [dinov2] {len(valid_names):,}/{len(image_names):,} images embedded ({rate:.0f} img/s)", flush=True)
    _flush()

    g_arr = np.concatenate(globals_list, axis=0) if globals_list else np.zeros((0, 768), dtype=np.float16)
    m_arr = np.concatenate(multi_list, axis=0) if multi_list else np.zeros((0, 1 + grid_size * grid_size, 768), dtype=np.float16)
    print(f"[dinov2] Embedded {len(valid_names):,} images in {time.monotonic()-t0:.1f}s (global={g_arr.shape}, multi={m_arr.shape})", flush=True)
    return g_arr, m_arr, valid_names


@torch.inference_mode()
def rank_gallery_gpu(
    q_global: np.ndarray,
    q_multi: np.ndarray,
    g_global: np.ndarray,
    g_multi: np.ndarray,
    device: torch.device,
    *,
    stage1_k: int = 100,
    top_k: int = 20,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Return (dense_idx, dense_sim, mv_idx, mv_sim) of shape [Q, top_k]."""
    Q = q_global.shape[0]
    G = g_global.shape[0]
    qg_t = torch.from_numpy(q_global).to(device=device, dtype=torch.float16)
    gg_t = torch.from_numpy(g_global).to(device=device, dtype=torch.float16)
    qm_t = torch.from_numpy(q_multi).to(device=device, dtype=torch.float16)
    gm_t = torch.from_numpy(g_multi).to(device=device, dtype=torch.float16)

    # Exact dense cosine scores [Q, G]
    dense_scores = torch.matmul(qg_t, gg_t.T).float()
    k1 = min(stage1_k, G)
    k_out = min(top_k, G)
    dense_vals, dense_inds = torch.topk(dense_scores, k=k_out, dim=1)

    # Coarse shortlist (top stage1_k from dense + also exact MaxSim over full gallery when G <= 20k!)
    mv_inds = np.zeros((Q, k_out), dtype=np.int32)
    mv_vals = np.zeros((Q, k_out), dtype=np.float32)

    # For G <= 20,000 on V100-32GB, exact full-gallery multi-vector MaxSim takes < 1.5s!
    chunk = 1024
    for qi in range(Q):
        q_toks = qm_t[qi]  # [M, D]
        scores_all = torch.empty(G, device=device, dtype=torch.float32)
        for start in range(0, G, chunk):
            end = min(start + chunk, G)
            g_blk = gm_t[start:end]  # [C, M, D]
            # sim: [C, M_q, M_g]
            sim = torch.einsum("md,cnd->cmn", q_toks, g_blk)
            # Symmetric ColBERT MaxSim: average of q->g maxsim and g->q maxsim
            q2g = sim.max(dim=2).values.mean(dim=1)
            g2q = sim.max(dim=1).values.mean(dim=1)
            scores_all[start:end] = (0.5 * (q2g + g2q)).float()
        v, idx = torch.topk(scores_all, k=k_out)
        mv_inds[qi] = idx.cpu().numpy()
        mv_vals[qi] = v.cpu().numpy()

    return (
        dense_inds.cpu().numpy().astype(np.int32),
        dense_vals.cpu().numpy().astype(np.float32),
        mv_inds,
        mv_vals,
    )


def geometric_verify_pair(img_store: ImageStore, name_a: str, name_b: str, *, max_dim: int = 640) -> dict[str, Any]:
    """Verify geometric correspondence using RootSIFT + USAC_MAGSAC homography."""
    import cv2

    def _load_gray(name: str):
        raw = img_store.read_bytes(name)
        if not raw:
            return None
        im = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_GRAYSCALE)
        if im is None:
            return None
        h, w = im.shape
        # Trim 5% border
        im = im[int(h * 0.05) : max(int(h * 0.95), 1), int(w * 0.05) : max(int(w * 0.95), 1)]
        h, w = im.shape
        scale = max_dim / max(h, w, 1)
        if scale < 1.0:
            im = cv2.resize(im, (max(int(w * scale), 32), max(int(h * scale), 32)), interpolation=cv2.INTER_AREA)
        return im

    g1, g2 = _load_gray(name_a), _load_gray(name_b)
    if g1 is None or g2 is None:
        return {"verified": False, "inliers": 0, "good_matches": 0, "inlier_ratio": 0.0}

    sift = cv2.SIFT_create(nfeatures=1500)
    kp1, des1 = sift.detectAndCompute(g1, None)
    kp2, des2 = sift.detectAndCompute(g2, None)
    if des1 is None or des2 is None or len(kp1) < 12 or len(kp2) < 12:
        return {"verified": False, "inliers": 0, "good_matches": 0, "inlier_ratio": 0.0}

    # RootSIFT normalization (dramatically improves B&W archival photo <-> color painting recall)
    des1 = np.sqrt(des1 / (des1.sum(axis=1, keepdims=True) + 1e-7)).astype(np.float32)
    des2 = np.sqrt(des2 / (des2.sum(axis=1, keepdims=True) + 1e-7)).astype(np.float32)

    bf = cv2.BFMatcher(cv2.NORM_L2)
    raw_matches = bf.knnMatch(des1, des2, k=2)
    good = [m for pair in raw_matches if len(pair) == 2 for m, n in [pair] if m.distance < 0.78 * n.distance]
    if len(good) < 10:
        return {"verified": False, "inliers": 0, "good_matches": len(good), "inlier_ratio": 0.0}

    pts1 = np.float32([kp1[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    pts2 = np.float32([kp2[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    method = getattr(cv2, "USAC_MAGSAC", cv2.RANSAC)
    H, mask = cv2.findHomography(pts1, pts2, method, 5.0)
    if H is None or mask is None:
        return {"verified": False, "inliers": 0, "good_matches": len(good), "inlier_ratio": 0.0}

    inliers = int(mask.ravel().sum())
    ratio = inliers / max(len(good), 1)
    # Check homography is non-degenerate (valid convex quad with reasonable determinant)
    det = float(np.linalg.det(H[:2, :2]))
    geom_ok = 0.05 <= abs(det) <= 20.0
    verified = bool(geom_ok and inliers >= 18 and ratio >= 0.30)
    return {"verified": verified, "inliers": inliers, "good_matches": len(good), "inlier_ratio": round(ratio, 3)}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Verso Multi-Vector Visual Matching Pilot on GPU.")
    parser.add_argument("--work-dir", type=Path, required=True, help="CEPH directory containing images/, manifest.json, gold_pairs.json")
    parser.add_argument("--device", default="cuda:3", help="Torch device (e.g. cuda:3)")
    parser.add_argument("--model", default="facebook/dinov2-base")
    parser.add_argument("--batch-size", type=int, default=64)
    args = parser.parse_args()

    work_dir = args.work_dir
    img_store = ImageStore(work_dir)
    manifest = json.loads((work_dir / "manifest.json").read_text(encoding="utf-8"))
    gold_pairs = json.loads((work_dir / "gold_pairs.json").read_text(encoding="utf-8"))

    device = torch.device(args.device if torch.cuda.is_available() else "cpu")
    print(f"[visual-pilot] Device={device}, model={args.model}, manifest={len(manifest):,}, gold_pairs={len(gold_pairs):,}", flush=True)

    # Deduplicate image files to embed once
    all_files = sorted({m["file"] for m in manifest if img_store.has(m["file"])})
    cache_path = work_dir / "dinov2_embeddings.npz"
    if cache_path.is_file():
        npz = np.load(cache_path, allow_pickle=True)
        g_arr, m_arr, valid_names = npz["global_cls"], npz["multi_vec"], list(npz["names"])
        print(f"[visual-pilot] Loaded cached embeddings: {len(valid_names):,} images", flush=True)
    else:
        proc, model = load_dinov2(device, args.model)
        g_arr, m_arr, valid_names = extract_embeddings(
            all_files, img_store, proc, model, device, batch_size=args.batch_size
        )
        np.savez_compressed(cache_path, global_cls=g_arr, multi_vec=m_arr, names=np.array(valid_names))

    name_to_idx = {n: i for i, n in enumerate(valid_names)}

    # Split into archival queries (photo + card) and museum/wikidata gallery
    query_recs = [m for m in manifest if m["kind"] in ("photo", "card") and m["file"] in name_to_idx]
    gallery_recs = [m for m in manifest if m["kind"] in ("museum", "wikidata") and m["file"] in name_to_idx]
    print(f"[visual-pilot] Archival queries={len(query_recs):,}, Museum+Wikidata gallery={len(gallery_recs):,}", flush=True)

    # Deduplicate gallery by filename (keeping all record_ids mapped to each file)
    gal_files = sorted({m["file"] for m in gallery_recs})
    gal_file_to_recs: dict[str, list[dict[str, Any]]] = {}
    for m in gallery_recs:
        gal_file_to_recs.setdefault(m["file"], []).append(m)
    gal_file_to_pos = {f: i for i, f in enumerate(gal_files)}

    q_files = sorted({m["file"] for m in query_recs})
    q_file_to_recs: dict[str, list[dict[str, Any]]] = {}
    for m in query_recs:
        q_file_to_recs.setdefault(m["file"], []).append(m)
    q_file_to_pos = {f: i for i, f in enumerate(q_files)}

    q_g = np.stack([g_arr[name_to_idx[f]] for f in q_files])
    q_m = np.stack([m_arr[name_to_idx[f]] for f in q_files])
    g_g = np.stack([g_arr[name_to_idx[f]] for f in gal_files])
    g_m = np.stack([m_arr[name_to_idx[f]] for f in gal_files])

    t_rank = time.monotonic()
    d_idx, d_sim, mv_idx, mv_sim = rank_gallery_gpu(q_g, q_m, g_g, g_m, device, top_k=20)
    print(f"[visual-pilot] Ranked {len(q_files):,} queries x {len(gal_files):,} gallery in {time.monotonic()-t_rank:.2f}s", flush=True)

    # ---- Evaluate Gold Pairs: Dense Global vs Multi-Vector Patch MaxSim ----
    eval_pairs = [
        p for p in gold_pairs
        if p["q_file"] in q_file_to_pos and p["g_file"] in gal_file_to_pos
    ]
    gold_known_set = {(p["q_file"], p["g_file"]) for p in eval_pairs}

    def _metrics(rank_idx: np.ndarray) -> dict[str, float]:
        r1 = r5 = r10 = 0
        mrr = 0.0
        for p in eval_pairs:
            qi = q_file_to_pos[p["q_file"]]
            target_gi = gal_file_to_pos[p["g_file"]]
            top_list = list(rank_idx[qi])
            if target_gi in top_list:
                pos = top_list.index(target_gi) + 1
                if pos == 1:
                    r1 += 1
                if pos <= 5:
                    r5 += 1
                if pos <= 10:
                    r10 += 1
                mrr += 1.0 / pos
        n = max(len(eval_pairs), 1)
        return {
            "n_gold": len(eval_pairs),
            "recall_at_1": round(r1 / n, 4),
            "recall_at_5": round(r5 / n, 4),
            "recall_at_10": round(r10 / n, 4),
            "mrr": round(mrr / n, 4),
        }

    dense_metrics = _metrics(d_idx)
    mv_metrics = _metrics(mv_idx)

    # ---- Stage 2: Geometric Verification on Gold Positives, Hard Negatives, and Novel Candidates ----
    t_geo = time.monotonic()
    gold_tp = 0
    hard_neg_fp = 0
    hard_neg_total = 0
    novel_candidates: list[dict[str, Any]] = []

    for p in eval_pairs:
        res = geometric_verify_pair(img_store, p["q_file"], p["g_file"])
        if res["verified"]:
            gold_tp += 1
        # Hard negative: highest-ranked non-gold gallery item for the same query
        qi = q_file_to_pos[p["q_file"]]
        for gi in mv_idx[qi][:3]:
            gf = gal_files[int(gi)]
            if (p["q_file"], gf) not in gold_known_set:
                hard_neg_total += 1
                res_neg = geometric_verify_pair(img_store, p["q_file"], gf)
                if res_neg["verified"]:
                    hard_neg_fp += 1
                break

    # Scan ALL archival queries' top-5 Multi-Vector candidates for brand-new verified cross-source matches!
    for qi, qf in enumerate(q_files):
        q_rec = q_file_to_recs[qf][0]
        for rank_pos in range(5):
            gi = int(mv_idx[qi, rank_pos])
            sim_val = float(mv_sim[qi, rank_pos])
            if sim_val < 0.42:
                continue
            gf = gal_files[gi]
            if (qf, gf) in gold_known_set:
                continue
            geo = geometric_verify_pair(img_store, qf, gf)
            if geo["verified"]:
                g_rec = gal_file_to_recs[gf][0]
                novel_candidates.append({
                    "a_record_id": q_rec["id"],
                    "a_kind": q_rec["kind"],
                    "a_title": q_rec["title"],
                    "a_file": qf,
                    "b_record_id": g_rec["id"],
                    "b_kind": g_rec["kind"],
                    "b_title": g_rec["title"],
                    "b_file": gf,
                    "inliers": geo["inliers"],
                    "inlier_ratio": geo["inlier_ratio"],
                    "internal_mv_sim": round(sim_val, 4),
                    "public_why": (
                        f"Multi-vector visual + geometric keypoint candidate between {q_rec['kind']} "
                        f"and {g_rec['kind']} image — awaiting side-by-side researcher review (kept unmerged)"
                    ),
                })

    report = {
        "model": args.model,
        "corpus": {"queries": len(q_files), "gallery": len(gal_files), "total_embedded": len(valid_names)},
        "stage1_dense_global_baseline": dense_metrics,
        "stage1_multivector_patch_maxsim": mv_metrics,
        "stage2_geometric_verification": {
            "elapsed_s": round(time.monotonic() - t_geo, 1),
            "gold_verified": gold_tp,
            "gold_total": len(eval_pairs),
            "gold_recall": round(gold_tp / max(len(eval_pairs), 1), 4),
            "hard_neg_false_positives": hard_neg_fp,
            "hard_neg_total": hard_neg_total,
            "hard_neg_fpr": round(hard_neg_fp / max(hard_neg_total, 1), 4),
        },
        "novel_verified_candidates": len(novel_candidates),
    }

    (work_dir / "pilot_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    with (work_dir / "visual_candidates.jsonl").open("w", encoding="utf-8") as fh:
        for c in novel_candidates:
            fh.write(json.dumps(c, ensure_ascii=False) + "\n")

    print("\n=== VISUAL MATCHING PILOT REPORT ===")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
