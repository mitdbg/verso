#!/usr/bin/env python3
"""NARA Property Card Embedded-Photo Crop Detection + Multi-Vector Matching against Full Gallery.

Detects pasted artwork photographs inside NARA RG 260 property cards (Munich, Wiesbaden,
Marburg), embeds ONLY detected photographic sub-regions with DINOv2-base 4x4 spatial
patches + CLS, matches against the already-computed 60,538 museum/Wikidata painting
embeddings from ``verso-visual-full``, and geometrically verifies top candidates using
RootSIFT + ``cv2.USAC_MAGSAC`` homography.

Output: unmerged ``visual_candidate`` JSONL ready for Akmon ingestion (zero opaque scores).
"""
from __future__ import annotations

import argparse
import concurrent.futures
import io
import json
import math
import tarfile
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import torch
import torch.nn.functional as F
from PIL import Image


class IndexedTar:
    def __init__(self, tar_path: Path) -> None:
        self.tar_path = tar_path
        idx_path = tar_path.with_suffix(".tar.idx.json")
        if idx_path.is_file():
            self._offsets: dict[str, tuple[int, int]] = json.loads(idx_path.read_text(encoding="utf-8"))
        else:
            self._offsets = {}
            with tarfile.open(tar_path, "r") as tf:
                for m in tf.getmembers():
                    if m.isfile():
                        self._offsets[Path(m.name).name] = (m.offset_data, m.size)
            try:
                idx_path.write_text(json.dumps(self._offsets), encoding="utf-8")
            except Exception:
                pass

    def read_bytes(self, name: str) -> bytes | None:
        loc = self._offsets.get(name)
        if loc is None:
            return None
        off, sz = loc
        with self.tar_path.open("rb") as fh:
            fh.seek(off)
            return fh.read(sz)


def detect_card_photo_crops(raw_bytes: bytes, *, max_crops: int = 2) -> list[tuple[int, int, int, int]]:
    """Detect pasted artwork photograph regions inside a scanned NARA property card.

    Property cards (Munich CCP & Wiesbaden CCP) have uniform gray/sepia card paper plus
    thin typewriter text, surrounded by either a dark microfilm frame or a white scanner
    margin. Pasted artwork photographs live in the right-hand PHOTO box and appear as
    compact, continuous-tone regions significantly darker than the card's own paper
    brightness (card-relative thresholding handles both dark microfilm and bright scans).
    """
    arr = np.frombuffer(raw_bytes, np.uint8)
    gray = cv2.imdecode(arr, cv2.IMREAD_GRAYSCALE)
    if gray is None:
        return []
    orig_h, orig_w = gray.shape
    if orig_w < 180 or orig_h < 180:
        return []

    scale = min(1.0, 512.0 / max(orig_w, orig_h))
    sw, sh = max(64, int(orig_w * scale)), max(64, int(orig_h * scale))
    small = cv2.resize(gray, (sw, sh), interpolation=cv2.INTER_AREA) if scale < 1.0 else gray
    img_area = float(sw * sh)

    # Estimate this specific card's paper brightness from its strict central-left interior
    # (never touches the top declassification strip, outer black microfilm frame, or white Wiesbaden scanner margin)
    interior = small[int(sh * 0.38) : int(sh * 0.68), int(sw * 0.18) : int(sw * 0.60)]
    if interior.size < 64:
        return []
    paper = float(np.percentile(interior, 55))
    if paper < 90.0:
        return []

    # Restrict search to the right-half card body (where PHOTO box lives on Munich & Wiesbaden cards),
    # excluding the outer 2% scanner border and top 25% header/declassification area.
    rx0, rx1 = int(sw * 0.56), int(sw * 0.985)
    ry0, ry1 = int(sh * 0.28), int(sh * 0.84)
    sub = small[ry0:ry1, rx0:rx1]
    if sub.size < 64:
        return []

    blur = cv2.GaussianBlur(sub, (5, 5), 0)
    dark_thresh = max(30.0, paper - 32.0)
    dark_mask = (blur < dark_thresh).astype(np.uint8) * 255
    # Open dissolves thin typewriter characters and printed form borders; close solidifies photo interior
    k_open = cv2.getStructuringElement(cv2.MORPH_RECT, (7, 7))
    k_close = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9))
    cleaned = cv2.morphologyEx(dark_mask, cv2.MORPH_OPEN, k_open, iterations=1)
    cleaned = cv2.morphologyEx(cleaned, cv2.MORPH_CLOSE, k_close, iterations=2)

    contours, _ = cv2.findContours(cleaned, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cands: list[tuple[float, tuple[int, int, int, int]]] = []
    for cnt in contours:
        x, y, w, h = cv2.boundingRect(cnt)
        # Reject dark border bleed touching the outer right edge of the sub-window with huge height
        if (x + w) >= (rx1 - rx0 - 2) and h > int((ry1 - ry0) * 0.78):
            continue
        if w < 28 or h < 28:
            continue
        area = float(w * h)
        frac = area / img_area
        # Wiesbaden pasted thumbnails are ~1% of scan area; Munich pasted photos up to ~25%
        if frac < 0.007 or frac > 0.32:
            continue
        aspect = w / float(max(h, 1))
        if aspect < 0.38 or aspect > 2.6:
            continue
        c_area = cv2.contourArea(cnt)
        fill_ratio = c_area / max(area, 1.0)
        if fill_ratio < 0.55:
            continue
        roi = sub[y : y + h, x : x + w]
        std = float(np.std(roi))
        mean_v = float(np.mean(roi))
        # Must have genuine photographic tonal variation and be darker than the card paper
        if std < 22.0 or mean_v > (paper - 22.0) or mean_v < 15.0:
            continue
        # Require substantial non-saturated midtone content (rejects solid black borders / stamps)
        mid_frac = float(np.mean((roi >= 25) & (roi <= (paper - 18.0))))
        if mid_frac < 0.35:
            continue
        gx0, gy0 = rx0 + x, ry0 + y
        bx = (
            int(gx0 / scale),
            int(gy0 / scale),
            min(orig_w, int((gx0 + w) / scale)),
            min(orig_h, int((gy0 + h) / scale)),
        )
        cands.append((frac * std * fill_ratio, bx))

    cands.sort(key=lambda t: t[0], reverse=True)
    return [b for _s, b in cands[:max_crops]]


@torch.inference_mode()
def embed_card_shard(
    work_dir: Path,
    *,
    device_str: str,
    model_name: str,
    shard_index: int,
    num_shards: int,
    batch_size: int = 96,
    grid_size: int = 4,
) -> None:
    from transformers import AutoImageProcessor, AutoModel

    store = IndexedTar(work_dir / "cards.tar")
    manifest = json.loads((work_dir / "cards_manifest.json").read_text(encoding="utf-8"))
    shard_rows = [r for i, r in enumerate(manifest) if i % num_shards == shard_index]
    device = torch.device(device_str if torch.cuda.is_available() else "cpu")
    print(f"[card-embed {shard_index}/{num_shards}] device={device}, cards={len(shard_rows):,}", flush=True)

    proc = AutoImageProcessor.from_pretrained(model_name)
    model = AutoModel.from_pretrained(model_name).to(device).eval()

    globals_list: list[np.ndarray] = []
    multi_list: list[np.ndarray] = []
    meta_out: list[dict[str, Any]] = []
    buf_imgs: list[Image.Image] = []
    buf_meta: list[dict[str, Any]] = []
    cards_with_photo = 0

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
        meta_out.extend(buf_meta)
        buf_imgs.clear()
        buf_meta.clear()

    t0 = time.monotonic()
    for idx, row in enumerate(shard_rows, 1):
        raw = store.read_bytes(row["file"])
        if not raw:
            continue
        boxes = detect_card_photo_crops(raw)
        if not boxes:
            continue
        cards_with_photo += 1
        try:
            with Image.open(io.BytesIO(raw)) as im_raw:
                im = im_raw.convert("RGB")
        except Exception:
            continue
        for ci, (x1, y1, x2, y2) in enumerate(boxes):
            sub = im.crop((x1, y1, x2, y2))
            if sub.size[0] >= 48 and sub.size[1] >= 48:
                buf_imgs.append(sub)
                buf_meta.append({**row, "crop_idx": ci, "crop_bbox": [x1, y1, x2, y2]})
        if len(buf_imgs) >= batch_size:
            _flush()
        if idx % 2000 == 0:
            print(
                f"  [card-shard {shard_index}] {idx:,}/{len(shard_rows):,} cards scanned "
                f"(cards_with_photo={cards_with_photo:,}, crops={len(meta_out):,})",
                flush=True,
            )
    _flush()

    g_arr = np.concatenate(globals_list, axis=0) if globals_list else np.zeros((0, 768), dtype=np.float16)
    m_arr = np.concatenate(multi_list, axis=0) if multi_list else np.zeros((0, 1 + grid_size * grid_size, 768), dtype=np.float16)
    np.savez(work_dir / f"card_embeddings_shard{shard_index}.npz", global_cls=g_arr, multi_vec=m_arr)
    (work_dir / f"card_meta_shard{shard_index}.json").write_text(json.dumps(meta_out), encoding="utf-8")
    print(
        f"[card-embed {shard_index}] DONE: {cards_with_photo:,}/{len(shard_rows):,} cards had pasted photos "
        f"({len(meta_out):,} crops) in {time.monotonic()-t0:.1f}s",
        flush=True,
    )


_W_STORES: dict[str, IndexedTar] = {}


def _init_card_worker(cards_tar: str, gal_tar: str) -> None:
    _W_STORES["cards"] = IndexedTar(Path(cards_tar))
    _W_STORES["gallery"] = IndexedTar(Path(gal_tar))


def _verify_card_pair(args: tuple[str, list[int], str]) -> dict[str, Any]:
    card_file, bbox, gal_file = args
    raw_c = _W_STORES["cards"].read_bytes(card_file)
    raw_g = _W_STORES["gallery"].read_bytes(gal_file)
    if not raw_c or not raw_g:
        return {"verified": False, "inliers": 0, "good_matches": 0, "inlier_ratio": 0.0}
    im_c = cv2.imdecode(np.frombuffer(raw_c, np.uint8), cv2.IMREAD_GRAYSCALE)
    im_g = cv2.imdecode(np.frombuffer(raw_g, np.uint8), cv2.IMREAD_GRAYSCALE)
    if im_c is None or im_g is None:
        return {"verified": False, "inliers": 0, "good_matches": 0, "inlier_ratio": 0.0}
    h, w = im_c.shape
    x1, y1, x2, y2 = bbox
    g1 = im_c[max(0, y1) : min(h, y2), max(0, x1) : min(w, x2)]
    hg, wg = im_g.shape
    g2 = im_g[int(hg * 0.04) : max(int(hg * 0.96), 1), int(wg * 0.04) : max(int(wg * 0.96), 1)]
    if g1.shape[0] < 32 or g1.shape[1] < 32 or g2.shape[0] < 32 or g2.shape[1] < 32:
        return {"verified": False, "inliers": 0, "good_matches": 0, "inlier_ratio": 0.0}
    for arr_ref_idx, im in enumerate((g1, g2)):
        sc = 640.0 / float(max(im.shape))
        if sc < 1.0:
            im = cv2.resize(im, (max(int(im.shape[1] * sc), 32), max(int(im.shape[0] * sc), 32)), interpolation=cv2.INTER_AREA)
        if arr_ref_idx == 0:
            g1 = im
        else:
            g2 = im

    sift = cv2.SIFT_create(nfeatures=1500)
    kp1, des1 = sift.detectAndCompute(g1, None)
    kp2, des2 = sift.detectAndCompute(g2, None)
    if des1 is None or des2 is None or len(kp1) < 12 or len(kp2) < 12:
        return {"verified": False, "inliers": 0, "good_matches": 0, "inlier_ratio": 0.0}
    des1 = np.sqrt(des1 / (des1.sum(axis=1, keepdims=True) + 1e-7)).astype(np.float32)
    des2 = np.sqrt(des2 / (des2.sum(axis=1, keepdims=True) + 1e-7)).astype(np.float32)
    raw_m = cv2.BFMatcher(cv2.NORM_L2).knnMatch(des1, des2, k=2)
    good = [m for pair in raw_m if len(pair) == 2 for m, n in [pair] if m.distance < 0.78 * n.distance]
    if len(good) < 14:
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
    if geom_ok:
        h1, w1 = g1.shape
        corners = np.float32([[0, 0], [w1, 0], [w1, h1], [0, h1]]).reshape(-1, 1, 2)
        proj = cv2.perspectiveTransform(corners, H)
        if proj is None or not cv2.isContourConvex(proj.astype(np.float32)):
            geom_ok = False
    verified = bool(geom_ok and inliers >= 30 and ratio >= 0.40)
    return {"verified": verified, "inliers": inliers, "good_matches": len(good), "inlier_ratio": round(ratio, 3)}


@torch.inference_mode()
def match_cards_to_gallery(
    work_dir: Path,
    gallery_dir: Path,
    *,
    device_str: str,
    num_shards: int = 3,
    min_mv_sim: float = 0.58,
    max_verify_pairs: int = 10000,
    workers: int = 16,
) -> None:
    t0 = time.monotonic()
    # 1. Load pre-computed 60,538 painting gallery embeddings from verso-visual-full
    gal_manifest = json.loads((gallery_dir / "manifest.json").read_text(encoding="utf-8"))
    gal_keys: list[str] = []
    gg_parts: list[np.ndarray] = []
    gm_parts: list[np.ndarray] = []
    for s in range(3):
        d = np.load(gallery_dir / f"embeddings_shard{s}.npz", allow_pickle=True)
        gal_keys.extend(str(k) for k in d["keys"].tolist())
        gg_parts.append(d["global_cls"])
        gm_parts.append(d["multi_vec"])
    gg_all = np.concatenate(gg_parts, axis=0)
    gm_all = np.concatenate(gm_parts, axis=0)
    gkey_idx = {k: i for i, k in enumerate(gal_keys)}

    gallery_kinds = {"museum_open", "museum", "wikidata_entry", "wikidata"}
    gallery_items: list[dict[str, Any]] = []
    seen_gf: set[str] = set()
    for row in gal_manifest:
        fn = row["file"]
        if row["kind"] in gallery_kinds and fn in gkey_idx and fn not in seen_gf:
            seen_gf.add(fn)
            gallery_items.append(row)
    g_indices = np.array([gkey_idx[g["file"]] for g in gallery_items], dtype=np.int64)

    # 2. Load card crop embeddings
    q_meta: list[dict[str, Any]] = []
    qg_parts: list[np.ndarray] = []
    qm_parts: list[np.ndarray] = []
    for s in range(num_shards):
        m_path = work_dir / f"card_meta_shard{s}.json"
        e_path = work_dir / f"card_embeddings_shard{s}.npz"
        if not m_path.is_file() or not e_path.is_file():
            continue
        q_meta.extend(json.loads(m_path.read_text(encoding="utf-8")))
        ed = np.load(e_path)
        qg_parts.append(ed["global_cls"])
        qm_parts.append(ed["multi_vec"])
    qg_all = np.concatenate(qg_parts, axis=0) if qg_parts else np.zeros((0, 768), dtype=np.float16)
    qm_all = np.concatenate(qm_parts, axis=0) if qm_parts else np.zeros((0, 17, 768), dtype=np.float16)

    existing_raw = json.loads((work_dir / "existing_card_links.json").read_text(encoding="utf-8"))
    existing_set = {(a, b) for a, bs in existing_raw.items() for b in bs}

    Q = len(q_meta)
    print(f"[card-match] Card photo crops={Q:,} vs Gallery={len(gallery_items):,} paintings", flush=True)
    if Q == 0:
        (work_dir / "card_visual_candidates.jsonl").write_text("", encoding="utf-8")
        return

    device = torch.device(device_str if torch.cuda.is_available() else "cpu")
    gg_t = torch.from_numpy(gg_all[g_indices]).to(device=device, dtype=torch.float16)
    gm_t = torch.from_numpy(gm_all[g_indices]).to(device=device, dtype=torch.float16)

    top_mv_idx = np.zeros((Q, 5), dtype=np.int32)
    top_mv_sim = np.zeros((Q, 5), dtype=np.float32)
    for start in range(0, Q, 256):
        end = min(start + 256, Q)
        qg = torch.from_numpy(qg_all[start:end]).to(device=device, dtype=torch.float16)
        qm = torch.from_numpy(qm_all[start:end]).to(device=device, dtype=torch.float16)
        d_scores = torch.matmul(qg, gg_t.T)
        _, d_inds = torch.topk(d_scores.float(), k=min(48, len(gallery_items)), dim=1)
        cand_gm = gm_t[d_inds]
        sim = torch.einsum("bmd,bknd->bkmn", qm, cand_gm)
        mv = (0.5 * (sim.max(dim=3).values.mean(dim=2) + sim.max(dim=2).values.mean(dim=2))).float()
        vals, rel = torch.topk(mv, k=min(5, d_inds.shape[1]), dim=1)
        top_mv_idx[start:end] = torch.gather(d_inds, 1, rel).cpu().numpy().astype(np.int32)
        top_mv_sim[start:end] = vals.cpu().numpy().astype(np.float32)
    del gg_t, gm_t
    if device.type == "cuda":
        torch.cuda.empty_cache()

    pool: list[tuple[float, int, int]] = []
    seen_p: set[tuple[str, str]] = set()
    for qi in range(Q):
        qrid = q_meta[qi]["record_id"]
        for rnk in range(3):
            sv = float(top_mv_sim[qi, rnk])
            if sv < min_mv_sim:
                continue
            gi = int(top_mv_idx[qi, rnk])
            grid = gallery_items[gi]["record_id"]
            if (qrid, grid) in existing_set or (qrid, grid) in seen_p:
                continue
            seen_p.add((qrid, grid))
            pool.append((sv, qi, gi))
    pool.sort(key=lambda t: t[0], reverse=True)
    pool = pool[:max_verify_pairs]
    print(f"[card-verify] Verifying {len(pool):,} candidate card-photo pairs across {workers} CPUs...", flush=True)

    jobs = [(q_meta[qi]["file"], q_meta[qi]["crop_bbox"], gallery_items[gi]["file"]) for _sv, qi, gi in pool]
    with concurrent.futures.ProcessPoolExecutor(
        max_workers=workers,
        initializer=_init_card_worker,
        initargs=(str(work_dir / "cards.tar"), str(gallery_dir / "images.tar")),
    ) as ex:
        results = list(ex.map(_verify_card_pair, jobs, chunksize=32))

    verified: list[dict[str, Any]] = []
    q_cap: dict[str, int] = {}
    g_cap: dict[str, int] = {}
    for (_sv, qi, gi), gres in zip(pool, results):
        if not gres["verified"]:
            continue
        qm_row = q_meta[qi]
        gm_row = gallery_items[gi]
        qrid, grid = qm_row["record_id"], gm_row["record_id"]
        if q_cap.get(qrid, 0) >= 2 or g_cap.get(grid, 0) >= 3:
            continue
        q_cap[qrid] = q_cap.get(qrid, 0) + 1
        g_cap[grid] = g_cap.get(grid, 0) + 1
        verified.append({
            "a_record_id": qrid,
            "b_record_id": grid,
            "a_kind": "card",
            "b_kind": gm_row["kind"],
            "a_title": qm_row["title"],
            "b_title": gm_row["title"],
            "b_artist": gm_row["artist"],
            "crop_bbox": qm_row["crop_bbox"],
            "inliers": gres["inliers"],
            "inlier_ratio": gres["inlier_ratio"],
            "public_why": (
                f"Multi-vector visual + geometric keypoint match between pasted photograph on NARA "
                f"property card and {gm_row['kind']} — verified by {gres['inliers']} RootSIFT/MAGSAC "
                f"inliers; awaiting side-by-side review (kept unmerged)"
            ),
        })

    out_jsonl = work_dir / "card_visual_candidates.jsonl"
    out_jsonl.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in verified), encoding="utf-8")
    report = {
        "card_photo_crops_embedded": Q,
        "gallery_paintings": len(gallery_items),
        "candidates_verified_geom": len(pool),
        "novel_card_matches_verified": len(verified),
        "elapsed_s": round(time.monotonic() - t0, 1),
    }
    (work_dir / "card_match_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("[card-match] COMPLETE:\n" + json.dumps(report, indent=2), flush=True)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--gallery-dir", type=Path, default=Path("/ceph/submit/data/user/m/mohoney/verso-visual-full"))
    parser.add_argument("--stage", choices=("embed", "match"), required=True)
    parser.add_argument("--device", default="cuda:0")
    parser.add_argument("--model", default="facebook/dinov2-base")
    parser.add_argument("--shard-index", type=int, default=0)
    parser.add_argument("--num-shards", type=int, default=3)
    parser.add_argument("--batch-size", type=int, default=96)
    parser.add_argument("--workers", type=int, default=16)
    args = parser.parse_args()

    if args.stage == "embed":
        embed_card_shard(
            args.work_dir,
            device_str=args.device,
            model_name=args.model,
            shard_index=args.shard_index,
            num_shards=args.num_shards,
            batch_size=args.batch_size,
        )
    else:
        match_cards_to_gallery(
            args.work_dir,
            args.gallery_dir,
            device_str=args.device,
            num_shards=args.num_shards,
            workers=args.workers,
        )


if __name__ == "__main__":
    main()
