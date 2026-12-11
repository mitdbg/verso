"""Reverse image search ("Search by Photo") over Verso's DINOv2 multi-vector artwork index.

Given any uploaded painting photograph or archival scan:
1. Extracts L2-normalized DINOv2-base global CLS (768-d) + 4x4 pooled patch descriptors (16x768)
   on CPU (~120-250ms per query image).
2. Runs exact Stage-1 cosine shortlist over ``global_f16.npy`` (98,187 vectors, ~12ms).
3. Runs exact Stage-2 multi-vector 4x4 Patch MaxSim over mmap'd ``patches_f16.npy`` (~8ms).
4. Runs optional Stage-3 RootSIFT + ``USAC_MAGSAC`` geometric keypoint verification on top candidates
   whose archival images are present on disk (~200ms).

Epistemic Tier-0 rule: raw numeric similarity / cosine scores are NEVER exposed in API responses.
Results are ordered leads with optional geometric keypoint verification counts only.
"""
from __future__ import annotations

import io
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import numpy as np

MAX_UPLOAD_BYTES = 12 * 1024 * 1024
MODEL_NAME = "facebook/dinov2-base"
_GRID_SIZE = 4
_GEOM_MIN_INLIERS = 25
_GEOM_MIN_RATIO = 0.35
_ENCODE_MAX_CONCURRENT = max(1, int(os.environ.get("VERSO_VISUAL_MAX_CONCURRENT", "2")))
_ENCODE_SEM = threading.Semaphore(_ENCODE_MAX_CONCURRENT)


class VisualSearchEngine:
    """Thread-safe lazy loader for Verso's mmap DINOv2 multi-vector visual search index."""

    def __init__(
        self,
        index_dir: Path | None = None,
        images_dir: Path | None = None,
        hf_home: Path | None = None,
    ) -> None:
        env_idx = os.environ.get("VERSO_VISUAL_INDEX_DIR", "").strip()
        self.index_dir = index_dir or (Path(env_idx) if env_idx else None)
        env_img = os.environ.get("VERSO_IMAGES_DIR", "").strip()
        self.images_dir = images_dir or (Path(env_img) if env_img else None)
        env_hf = os.environ.get("VERSO_VISUAL_HF_HOME", "").strip() or os.environ.get("HF_HOME", "").strip()
        self.hf_home = hf_home or (Path(env_hf) if env_hf else None)

        self._lock = threading.Lock()
        self._global_f32: np.ndarray | None = None
        self._patches_mmap: np.ndarray | None = None
        self._meta: list[dict[str, Any]] | None = None
        self._by_record: dict[str, list[int]] | None = None
        self._processor: Any = None
        self._model: Any = None
        self._runtime_checked = False
        self._runtime_ok = False
        self._runtime_reason = ""

    def _index_files_present(self) -> bool:
        if not self.index_dir:
            return False
        return (
            (self.index_dir / "global_f16.npy").is_file()
            and (self.index_dir / "patches_f16.npy").is_file()
            and (self.index_dir / "meta.json").is_file()
        )

    def _ensure_pylib(self) -> None:
        extra = os.environ.get("VERSO_VISUAL_PYLIB", "").strip()
        if extra and os.path.isdir(extra) and extra not in sys.path:
            # Append (never prepend) so venv core libraries (anyio/httpx/pydantic) are never shadowed.
            sys.path.append(extra)

    def _check_runtime(self) -> tuple[bool, str]:
        if self._runtime_checked:
            return self._runtime_ok, self._runtime_reason
        if not self._index_files_present():
            self._runtime_checked = True
            self._runtime_ok = False
            self._runtime_reason = "Visual search index is not configured on this server."
            return False, self._runtime_reason
        self._ensure_pylib()
        try:
            import PIL.Image  # noqa: F401
            import torch  # noqa: F401
            import transformers  # noqa: F401
        except Exception as exc:
            self._runtime_checked = True
            self._runtime_ok = False
            self._runtime_reason = f"Visual search runtime unavailable ({type(exc).__name__})."
            return False, self._runtime_reason
        self._runtime_checked = True
        self._runtime_ok = True
        self._runtime_reason = ""
        return True, ""

    def status(self) -> dict[str, Any]:
        ok, reason = self._check_runtime()
        count = len(self._meta) if self._meta is not None else None
        if ok and count is None and self.index_dir and (self.index_dir / "global_f16.npy").is_file():
            try:
                g = np.load(self.index_dir / "global_f16.npy", mmap_mode="r")
                count = int(g.shape[0])
            except Exception:
                count = None
        return {
            "available": ok,
            "reason": reason or None,
            "indexed_vectors": count,
            "model": MODEL_NAME if ok else None,
            "geometry_enabled": ok and self.images_dir is not None and self.images_dir.is_dir(),
        }

    def _ensure_index_loaded(self) -> None:
        if self._global_f32 is not None and self._patches_mmap is not None and self._meta is not None:
            return
        with self._lock:
            if self._global_f32 is not None and self._patches_mmap is not None and self._meta is not None:
                return
            if not self._index_files_present():
                raise RuntimeError("Visual search index is not configured on this server.")
            assert self.index_dir is not None
            g16 = np.load(self.index_dir / "global_f16.npy")
            g32 = g16.astype(np.float32)
            g32 /= np.maximum(np.linalg.norm(g32, axis=1, keepdims=True), 1e-6)
            self._global_f32 = g32
            self._patches_mmap = np.load(self.index_dir / "patches_f16.npy", mmap_mode="r")
            self._meta = json.loads((self.index_dir / "meta.json").read_text(encoding="utf-8"))
            by_rec: dict[str, list[int]] = {}
            for idx, m in enumerate(self._meta):
                rid = str(m.get("record_id") or "")
                if rid:
                    by_rec.setdefault(rid, []).append(idx)
            self._by_record = by_rec

    def _ensure_loaded(self) -> None:
        self._ensure_index_loaded()
        if self._model is not None:
            return
        with self._lock:
            if self._model is not None:
                return
            ok, reason = self._check_runtime()
            if not ok:
                raise RuntimeError(reason)
            assert self.index_dir is not None

            if self.hf_home and self.hf_home.is_dir():
                os.environ.setdefault("HF_HOME", str(self.hf_home))

            import torch
            from transformers import AutoImageProcessor, AutoModel

            torch.set_num_threads(min(4, max(1, os.cpu_count() or 2)))
            model_ref = os.environ.get("VERSO_VISUAL_MODEL_DIR", "").strip()
            if model_ref and Path(model_ref).is_dir():
                self._processor = AutoImageProcessor.from_pretrained(model_ref, local_files_only=True)
                self._model = AutoModel.from_pretrained(model_ref, local_files_only=True)
            else:
                local_only = bool(self.hf_home and (self.hf_home / "hub").is_dir())
                try:
                    self._processor = AutoImageProcessor.from_pretrained(MODEL_NAME, local_files_only=local_only)
                    self._model = AutoModel.from_pretrained(MODEL_NAME, local_files_only=local_only)
                except Exception:
                    self._processor = AutoImageProcessor.from_pretrained(MODEL_NAME)
                    self._model = AutoModel.from_pretrained(MODEL_NAME)
            self._model.eval()

    def _encode_image(self, image_bytes: bytes) -> tuple[np.ndarray, np.ndarray]:
        """Return L2-normalized (global_vec [768], patch_vecs [16, 768]) float32."""
        import torch
        from PIL import Image

        with Image.open(io.BytesIO(image_bytes)) as im:
            rgb = im.convert("RGB")
            rgb.thumbnail((640, 640))
            inputs = self._processor(images=rgb, return_tensors="pt")

        with torch.inference_mode():
            out = self._model(**inputs)
            hs = out.last_hidden_state[0]  # (1 + N_patches, D)
            cls = hs[0]
            cls = cls / cls.norm().clamp_min(1e-6)
            patches = hs[1:]
            n_p = patches.shape[0]
            side = int(round(n_p ** 0.5))
            if side * side == n_p and side >= _GRID_SIZE:
                grid = patches.reshape(side, side, -1).permute(2, 0, 1).unsqueeze(0)
                pooled = torch.nn.functional.adaptive_avg_pool2d(grid, (_GRID_SIZE, _GRID_SIZE))
                p16 = pooled.squeeze(0).permute(1, 2, 0).reshape(_GRID_SIZE * _GRID_SIZE, -1)
            else:
                p16 = patches[: _GRID_SIZE * _GRID_SIZE]
            p16 = p16 / p16.norm(dim=-1, keepdim=True).clamp_min(1e-6)
        return cls.cpu().numpy().astype(np.float32), p16.cpu().numpy().astype(np.float32)

    def _verify_pair_geometry(self, q_gray: np.ndarray, candidate_file: str) -> tuple[bool, int]:
        """Run RootSIFT + USAC_MAGSAC geometric check between uploaded query and local archive image."""
        if not candidate_file or not self.images_dir:
            return False, 0
        img_path = self.images_dir / candidate_file
        if not img_path.is_file():
            return False, 0
        try:
            import cv2

            c_gray = cv2.imread(str(img_path), cv2.IMREAD_GRAYSCALE)
            if c_gray is None:
                return False, 0
            for arr_name in ("q", "c"):
                pass
            if max(c_gray.shape) > 800:
                sc = 800.0 / max(c_gray.shape)
                c_gray = cv2.resize(c_gray, (int(c_gray.shape[1] * sc), int(c_gray.shape[0] * sc)), interpolation=cv2.INTER_AREA)

            sift = cv2.SIFT_create(nfeatures=1200)
            kp1, d1 = sift.detectAndCompute(q_gray, None)
            kp2, d2 = sift.detectAndCompute(c_gray, None)
            if d1 is None or d2 is None or len(kp1) < 20 or len(kp2) < 20:
                return False, 0
            # RootSIFT normalization
            d1 = np.sqrt(d1 / (np.sum(d1, axis=1, keepdims=True) + 1e-7))
            d2 = np.sqrt(d2 / (np.sum(d2, axis=1, keepdims=True) + 1e-7))

            bf = cv2.BFMatcher(cv2.NORM_L2)
            knn = bf.knnMatch(d1, d2, k=2)
            good = [m for m, n in knn if m.distance < 0.78 * n.distance]
            if len(good) < _GEOM_MIN_INLIERS:
                return False, 0
            pts1 = np.float32([kp1[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
            pts2 = np.float32([kp2[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
            flag = getattr(cv2, "USAC_MAGSAC", cv2.RANSAC)
            _H, mask = cv2.findHomography(pts1, pts2, flag, 4.0)
            if mask is None:
                return False, 0
            inliers = int(mask.ravel().sum())
            ratio = inliers / float(len(good))
            return (inliers >= _GEOM_MIN_INLIERS and ratio >= _GEOM_MIN_RATIO), inliers
        except Exception:
            return False, 0

    def _rank_vectors(
        self,
        q_global: np.ndarray,
        q_patches: np.ndarray,
        *,
        limit: int = 20,
        exclude_ids: set[str] | None = None,
        q_gray: np.ndarray | None = None,
        verify_geometry: bool = True,
        t0: float,
        t_enc: float,
    ) -> dict[str, Any]:
        assert self._global_f32 is not None and self._patches_mmap is not None and self._meta is not None
        skip = exclude_ids or set()
        sims = self._global_f32 @ q_global
        k_short = min(180, len(sims))
        top_idx = np.argpartition(sims, -k_short)[-k_short:]
        top_idx = top_idx[np.argsort(-sims[top_idx])]

        cand_patches = np.array(self._patches_mmap[top_idx], dtype=np.float32)
        norms = np.linalg.norm(cand_patches, axis=-1, keepdims=True)
        cand_patches /= np.maximum(norms, 1e-6)
        sim_mat = np.einsum("qd,kgd->kqg", q_patches, cand_patches)
        maxsim = sim_mat.max(axis=2).mean(axis=1)
        combined = 0.65 * maxsim + 0.35 * sims[top_idx]

        best_by_rec: dict[str, tuple[float, int]] = {}
        for local_i, vec_idx in enumerate(top_idx):
            rid = self._meta[int(vec_idx)]["record_id"]
            if rid in skip:
                continue
            val = float(combined[local_i])
            if rid not in best_by_rec or val > best_by_rec[rid][0]:
                best_by_rec[rid] = (val, int(vec_idx))

        ranked = sorted(best_by_rec.values(), key=lambda pair: -pair[0])[: max(1, min(limit, 40))]

        geom_results: dict[str, tuple[bool, int]] = {}
        if verify_geometry and q_gray is not None and self.images_dir and self.images_dir.is_dir():
            try:
                top8 = [(self._meta[vidx]["record_id"], self._meta[vidx].get("file") or "") for _val, vidx in ranked[:8]]
                with ThreadPoolExecutor(max_workers=4) as pool:
                    futs = {rid: pool.submit(self._verify_pair_geometry, q_gray, fn) for rid, fn in top8 if fn}
                    for rid, fut in futs.items():
                        geom_results[rid] = fut.result()
            except Exception:
                pass

        items: list[dict[str, Any]] = []
        for rank_idx, (internal_val, vec_idx) in enumerate(ranked, start=1):
            m = self._meta[vec_idx]
            rid = m["record_id"]
            g_ok, g_inliers = geom_results.get(rid, (False, 0))
            if g_ok:
                band = "Geometric match"
                note = f"Verified by {g_inliers} RootSIFT/MAGSAC keypoints — awaiting human review"
            elif internal_val >= 0.72:
                band = "Strong visual lead"
                note = "Multi-vector DINOv2 patch match — inspect composition side by side"
            else:
                band = "Visual lead"
                note = "Multi-vector DINOv2 patch lead — visual similarity only, not an identification"
            items.append({
                "record_id": rid,
                "kind": m.get("kind") or "",
                "title": m.get("title") or rid,
                "artist": m.get("artist") or "",
                "picture_file": m.get("file") or "",
                "image_url": m.get("image_url") or "",
                "is_crop": bool(m.get("is_crop")),
                "geometric_verified": g_ok,
                "inliers": g_inliers if g_ok else None,
                "match_band": band,
                "note": note,
                "_sort_key": (0 if g_ok else 1, -g_inliers if g_ok else 0, rank_idx),
            })

        items.sort(key=lambda x: x["_sort_key"])
        for rank_out, it in enumerate(items, start=1):
            it.pop("_sort_key", None)
            it["rank"] = rank_out

        return {
            "total_indexed": len(self._meta),
            "elapsed_ms": round((time.monotonic() - t0) * 1000.0, 1),
            "encode_ms": round((t_enc - t0) * 1000.0, 1),
            "items": items,
        }

    def search_by_record(
        self,
        record_id: str,
        *,
        picture_file: str | None = None,
        limit: int = 18,
        verify_geometry: bool = True,
    ) -> dict[str, Any]:
        """Find visually similar records for an existing Verso record in ~20ms using its precomputed
        multi-vector descriptor (falling back to on-disk image encoding if not yet indexed)."""
        t0 = time.monotonic()
        self._ensure_index_loaded()
        assert self._global_f32 is not None and self._patches_mmap is not None and self._meta is not None
        assert self._by_record is not None

        vec_indices = self._by_record.get(record_id) or []
        q_file = picture_file or ""
        if vec_indices:
            chosen = next((i for i in vec_indices if not self._meta[i].get("is_crop")), vec_indices[0])
            q_global = self._global_f32[chosen]
            q_patches = np.array(self._patches_mmap[chosen], dtype=np.float32)
            q_patches /= np.maximum(np.linalg.norm(q_patches, axis=-1, keepdims=True), 1e-6)
            if not q_file:
                q_file = str(self._meta[chosen].get("file") or "")
            t_enc = time.monotonic()
        elif q_file and self.images_dir and (self.images_dir / q_file).is_file():
            self._ensure_loaded()
            raw = (self.images_dir / q_file).read_bytes()
            q_global, q_patches = self._encode_image(raw)
            t_enc = time.monotonic()
        else:
            raise KeyError(f"No indexed visual descriptor or archival image found for {record_id!r}.")

        q_gray = None
        if verify_geometry and q_file and self.images_dir and (self.images_dir / q_file).is_file():
            try:
                self._ensure_pylib()
                import cv2

                q_gray = cv2.imread(str(self.images_dir / q_file), cv2.IMREAD_GRAYSCALE)
                if q_gray is not None and max(q_gray.shape) > 800:
                    sc = 800.0 / max(q_gray.shape)
                    q_gray = cv2.resize(q_gray, (int(q_gray.shape[1] * sc), int(q_gray.shape[0] * sc)), interpolation=cv2.INTER_AREA)
            except Exception:
                q_gray = None

        res = self._rank_vectors(
            q_global,
            q_patches,
            limit=limit,
            exclude_ids={record_id},
            q_gray=q_gray,
            verify_geometry=verify_geometry,
            t0=t0,
            t_enc=t_enc,
        )
        res["query_record_id"] = record_id
        res["query_picture_file"] = q_file or None
        return res

    def search_image(self, image_bytes: bytes, *, limit: int = 20, verify_geometry: bool = True) -> dict[str, Any]:
        """Rank top visual leads for an uploaded image without exposing raw numeric similarity scores."""
        if not image_bytes or len(image_bytes) > MAX_UPLOAD_BYTES:
            raise ValueError("Image must be non-empty and under 12 MB.")
        t0 = time.monotonic()
        self._ensure_loaded()
        assert self._global_f32 is not None and self._patches_mmap is not None and self._meta is not None

        if not _ENCODE_SEM.acquire(timeout=12.0):
            raise RuntimeError("Visual search encoder is busy; please try again in a few seconds.")
        try:
            q_global, q_patches = self._encode_image(image_bytes)
        finally:
            _ENCODE_SEM.release()
        t_enc = time.monotonic()

        # Stage 1: Global cosine shortlist (top 180 vectors)
        sims = self._global_f32 @ q_global
        k_short = min(180, len(sims))
        top_idx = np.argpartition(sims, -k_short)[-k_short:]
        top_idx = top_idx[np.argsort(-sims[top_idx])]

        # Stage 2: Exact 4x4 Patch MaxSim over mmap'd patches_f16.npy
        cand_patches = np.array(self._patches_mmap[top_idx], dtype=np.float32)  # (K, 16, 768)
        norms = np.linalg.norm(cand_patches, axis=-1, keepdims=True)
        cand_patches /= np.maximum(norms, 1e-6)
        # (K, 16_q, 16_g) -> max over gallery patches -> mean over query patches
        sim_mat = np.einsum("qd,kgd->kqg", q_patches, cand_patches)
        maxsim = sim_mat.max(axis=2).mean(axis=1)
        combined = 0.65 * maxsim + 0.35 * sims[top_idx]

        # Deduplicate by record_id, keeping best crop/whole match per record
        best_by_rec: dict[str, tuple[float, int]] = {}
        for local_i, vec_idx in enumerate(top_idx):
            rid = self._meta[int(vec_idx)]["record_id"]
            val = float(combined[local_i])
            if rid not in best_by_rec or val > best_by_rec[rid][0]:
                best_by_rec[rid] = (val, int(vec_idx))

        ranked = sorted(best_by_rec.values(), key=lambda pair: -pair[0])[: max(1, min(limit, 40))]

        # Optional Stage 3: Geometric RootSIFT/MAGSAC check on top 8 candidates with images on disk
        geom_results: dict[str, tuple[bool, int]] = {}
        if verify_geometry and self.images_dir and self.images_dir.is_dir():
            try:
                import cv2

                q_arr = np.frombuffer(image_bytes, np.uint8)
                q_gray = cv2.imdecode(q_arr, cv2.IMREAD_GRAYSCALE)
                if q_gray is not None:
                    if max(q_gray.shape) > 800:
                        sc = 800.0 / max(q_gray.shape)
                        q_gray = cv2.resize(q_gray, (int(q_gray.shape[1] * sc), int(q_gray.shape[0] * sc)), interpolation=cv2.INTER_AREA)
                    top8 = [(self._meta[vidx]["record_id"], self._meta[vidx].get("file") or "") for _val, vidx in ranked[:8]]
                    with ThreadPoolExecutor(max_workers=4) as pool:
                        futs = {rid: pool.submit(self._verify_pair_geometry, q_gray, fn) for rid, fn in top8 if fn}
                        for rid, fut in futs.items():
                            geom_results[rid] = fut.result()
            except Exception:
                pass

        # Re-sort so geometrically verified matches always lead, preserving relative MaxSim rank within bands
        items: list[dict[str, Any]] = []
        for rank_idx, (internal_val, vec_idx) in enumerate(ranked, start=1):
            m = self._meta[vec_idx]
            rid = m["record_id"]
            g_ok, g_inliers = geom_results.get(rid, (False, 0))
            if g_ok:
                band = "Geometric match"
                note = f"Verified by {g_inliers} RootSIFT/MAGSAC keypoints — awaiting human review"
            elif internal_val >= 0.72:
                band = "Strong visual lead"
                note = "Multi-vector DINOv2 patch match — inspect composition side by side"
            else:
                band = "Visual lead"
                note = "Multi-vector DINOv2 patch lead — visual similarity only, not an identification"
            items.append({
                "record_id": rid,
                "kind": m.get("kind") or "",
                "title": m.get("title") or rid,
                "artist": m.get("artist") or "",
                "picture_file": m.get("file") or "",
                "image_url": m.get("image_url") or "",
                "is_crop": bool(m.get("is_crop")),
                "geometric_verified": g_ok,
                "inliers": g_inliers if g_ok else None,
                "match_band": band,
                "note": note,
                "_sort_key": (0 if g_ok else 1, -g_inliers if g_ok else 0, rank_idx),
            })

        items.sort(key=lambda x: x["_sort_key"])
        for rank_out, it in enumerate(items, start=1):
            it.pop("_sort_key", None)
            it["rank"] = rank_out

        return {
            "total_indexed": len(self._meta),
            "elapsed_ms": round((time.monotonic() - t0) * 1000, 1),
            "encode_ms": round((t_enc - t0) * 1000, 1),
            "items": items,
        }
