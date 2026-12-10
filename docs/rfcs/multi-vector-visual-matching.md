# RFC 001: Multi-Vector & Geometric Visual Artwork Matching for Archival Provenance

- **Status:** Design RFC (pre-implementation; gated on 300-pair adjudicated benchmark)
- **Scope:** Verso / MOSAIC Workstream 2 (Archival Photo ↔ Museum & Auction Visual Matching)
- **Reviewed by:** Antigravity, Astra 6.2 (`gpt-6.2-astra`), and Fable 5.2 (`claude-fable-5-2`)

---

## 1. Why Single-Vector Dense Search Fails Here

Single global dense image embeddings (e.g., pooling one CLIP or DINOv2 `[CLS]` vector per full scan, as in the prototype `deployment/mosaic/scripts/build_visual_index.py`) break down systematically on provenance archives:

1. **Non-artwork clutter dominates the global embedding:** A 1940s Munich CCP property card puts a tiny B&W snapshot inside a typed archival form with stamps, borders, and handwriting. Heidelberg *German Sales* plates place 2–6 paintings per catalog page with German captions and margins.
2. **Severe cross-domain shift:** Wartime microfilm B&W scans, coarse halftone auction plates, angled wall photographs, and framed/cropped views must match clean modern color museum photographs. A single global vector conflates style/genre ("17th-century Dutch portrait") with visual identity and loses fine spatial structure under cropping.
3. **Scaling trap of naive all-pairs comparison:** Materializing a full float32 cosine matrix for 100k archival crops × 1M gallery crops requires **400 GB** of RAM alone.
4. **Epistemic risk:** Even a true visual match proves **shared composition**, *not* physical identity — workshop copies, period engravings after paintings, and pendant pairs routinely achieve high visual and geometric similarity.

---

## 2. Recommended Staged Architecture

Rather than jumping straight to an all-in-one 256M-vector patch index, Verso separates **offline candidate generation** (for existing archival scans) from **bounded interactive reranking** (for ad hoc researcher uploads), with every stage justified by held-out benchmark ablations.

```
Archival scan / Catalog page / Museum photo
        │
        ▼
[Stage 1] Artwork Region Detection & Multi-Crop Extraction
          • Munich CCP cards: per-series template crop + "has photo" classifier
          • Heidelberg plates / wall photos: instance polygon detector (artwork vs. frame vs. caption)
          • Emits 0, 1, or N independent crop locators per page (never guesses lot-to-plate links)
        │
        ▼
[Stage 2] Rectification, Masking & Modality Normalization
          • Deskew from text lines; planar quadrilateral rectification for angled shots
          • Mask frames, mounts, stamps, and margins (retain forward/inverse transforms)
          • Normalize BOTH archive and museum sides to luminance + mild halftone descreening
        │
        ▼
[Stage 3] Multi-View Candidate Retrieval (Multi-Vector Recall)
          • Index 2–3 views per canonical crop (full luminance + 1–2 overlapping detail crops)
          • Benchmark head-to-head:
              (a) DINOv2-S/14 with registers (`halfvec(384)`, excluding CLS/register tokens for patches)
              (b) SSCD (copy-detection descriptor trained specifically for heavy crop/blur/grayscale shifts)
              (c) DINOv2 + small projection head fine-tuned on synthetic degradations of CC0 museum paintings
          • Union hits across views → top-200 distinct gallery crops
        │
        ▼
[Stage 4] Local Multi-Vector / Patch Late-Interaction (Conditional on Benchmark Gate)
          • Keep up to 256 spatial patch tokens (PCA → 96D int8) in checksummed local SSD shards
          • Asymmetric MaxSim over visible query region (handles fragments inside larger paintings)
          • Downweight repetitive background/halftone patches
          • NOTE: Skip in v1 offline batch runs if Stage 5 geometric verification over top-50 already captures recall;
            promote only if held-out real pairs sit in ranks 50–200.
        │
        ▼
[Stage 5] Local Geometric Verification (RANSAC Planar Homography)
          • Paintings are planar → fit affine then homography (RANSAC) on top-K candidates (top-50 offline / top-12 live)
          • Benchmark sparse keypoints (DISK + LightGlue, SuperPoint + LightGlue, ALIKED + LightGlue)
            against a dense matcher ceiling (RoMa / LoFTR on top-10, resilient to halftone dots & craquelure)
          • Reject alignments concentrated on frames, margins, text lines, or halftone grids
          • Emit explicit outcomes: `verified_geometry` vs. `insufficient_geometric_evidence`
        │
        ▼
[Parallel Channel] Structured Provenance Metadata Channel
          • Artist/school + dual-order cm dimensions (H×W and W×H within ±2–5%) + aspect ratio + medium
          • Critical because many Munich CCP cards carry NO photograph at all
          • Union with visual leads; label each lead by the channel(s) that produced it
```

### Where Alternative Multi-Vector Systems Fit
- **ColPali / ColQwen:** Trained for *text query → document page image* retrieval. Strong candidate for searching un-OCR'd archival catalogs by natural-language question, **not** as the primary image-to-image artwork matcher.
- **ASMK (Aggregated Selective Match Kernels):** First retrieval upgrade to test if small fragments or heavily cropped paintings fail to enter the top-200 candidate pool.
- **PLAID:** Worth introducing only if corpus-wide patch late interaction proves necessary beyond 1M crops; neither ASMK nor PLAID replaces Stage 5 geometric verification.

---

## 3. Storage, Index & Latency Budget

Keep PostgreSQL (`verso_serve`) as the **metadata, rights, and coarse multi-view retrieval store**, and store large patch/keypoint payloads in immutable, checksummed binary shards on local NVMe/SSD referenced by `(generation, crop_id, shard_id, offset, length)`.

| Feature Payload (Upper-Bound Maxima) | 100k Crops | 1M Crops |
|---|---:|---:|
| 3 luminance views × `halfvec(384)` (2,328 B/crop) | 0.23 GB | 2.33 GB |
| 4 views × `halfvec(384)` (3,104 B/crop) | 0.31 GB | 3.10 GB |
| Optional Stage 4: 256 patches × 96 `int8` (24.6 KB/crop) | 2.46 GB | 24.58 GB |
| Optional Stage 5 cached keypoints: 512 × (128 `fp16` + 4B coords) | 13.31 GB | 133.12 GB |
| **Total (full 5-stage upper bound)** | **~16.0 GB** | **~160.8 GB** |

### Indexing Strategy
- **Below ~1M view vectors (~300k crops × 3 views):** Use **exact scan** over `halfvec(384)` (~0.2–0.7 GB in RAM). Zero approximate recall loss and zero post-filter starvation on rights-filtered queries.
- **Above ~1M view vectors:** Enable `pgvector` 0.8+ HNSW (`halfvec_cosine_ops`, `m=16`, `ef_construction=128`, `ef_search=160`) with iterative scan and generation-scoped table swap (`ALTER TABLE ... RENAME`). Never index 256M individual patches inside HNSW.
- **Latency budget:**
  - Existing archival dossiers: **< 10 ms** (precomputed offline leads read from PostgreSQL).
  - Live ad hoc researcher upload: target **p95 < 1.0 s** post-embedding on a single GPU/NVMe worker (measure decode/embed, candidate retrieval, and rerank separately at concurrency 1 and 8).

---

## 4. Epistemic Invariants, UI Explanation & Licensing

1. **No opaque match scores in public UI:** Public APIs return allowlisted, human-inspectable evidence only — never raw cosine or LightGlue scores.
2. **Default visual lead label:** Every geometrically verified candidate defaults to **"Same composition — physical identity unresolved"**. Reviewers record one of three outcomes in `verso_app`:
   - `same_composition_identity_unresolved`
   - `possible_copy_or_reproduction`
   - `visually_unrelated`
3. **Inspectable dossier evidence:** Synchronized side-by-side crops, optional source-page bounding polygon, toggleable geometrically consistent inlier correspondences (excluding frames/margins), plus human-readable spatial summary (e.g., *"Consistent geometric correspondences across central figure; outer frame excluded"*), alongside dimensional/medium agreements and discrepancies.
4. **Licensing ("Core KG as Index"):** Track rights flags separately for `transient_processing`, `feature_retention`, `browser_embed`, and `redistribution`. For restricted archives, process pixels transiently in memory/scratch, retain only remote IIIF/archive URI + crop polygon + feature vectors + attribution, and link out to the archive viewer rather than mirroring restricted thumbnails. Takedowns cascade cleanly across feature shards and precomputed leads.

---

## 5. Mandatory Pre-Implementation Evaluation Gate

**Do not build the production 1M-crop index until the following benchmark passes:**

1. **Real adjudicated benchmark (~300 pairs + hard negatives):**
   - Separate slices: **Munich CCP photo → Museum painting** and **Heidelberg German Sales plate → Museum painting** (e.g., documented cross-attribution cases such as NGA `1961.9.36` ↔ Lepke 18 March 1930 lot 49, and MNR 234 / Munich `769` vs `1758` disambiguation).
   - Dual-researcher adjudication of depicted work + crop polygon.
   - Hard negatives: prints/engravings after paintings, workshop copies, pendant pairs, neighboring auction lots, and **no-counterpart queries** (verifying abstention).
   - Group split by artwork/negative so no variant leaks between train and test.
2. **Synthetic degradation suite (reported separately from real pairs):**
   - Monochrome, halftone screening, JPEG/microfilm blur, 15°–35° perspective tilt, partial occlusion, and tight crops generated from CC0 museum images.
3. **Ablation ladder (each step must prove held-out Recall@10 / precision-at-fixed-review-budget gain):**
   1. Full-image DINOv2 baseline (`build_visual_index.py`)
   2. Detected & rectified artwork crop
   3. Luminance + descreening normalization
   4. Multi-view DINOv2-reg vs. SSCD vs. fine-tuned degradation projection head
   5. Patch MaxSim late interaction (ranks 50–200 recovery test)
   6. Geometric verification (DISK vs. SuperPoint vs. ALIKED + LightGlue vs. RoMa/LoFTR top-10)
   7. Parallel metadata channel fusion (dual-order cm dimensions + artist/school)
