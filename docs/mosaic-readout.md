# Verso — MOSAIC Readiness Readout

*Snapshot date: 2026-12-10 · Canonical AKMON generation: `okg:provenance:branch:default:gen:20261210T024435516157Z:599309a1182f`*

## Summary

Verso runs on an immutable, versioned AKMON Chronos knowledge graph in PostgreSQL (**3,678,327 nodes**, **2,381,046 edges**, **40 open sources**) materialized to a read-only serving schema (`verso_serve`) and a read-only AKMON MCP server (6 bounded graph tools; raw SQL disabled). Every lead stays unmerged until a researcher reviews it, every event claim separates transfer type from duress, and undocumented ownership gaps are preserved explicitly.

## Suitability against MOSAIC Questions (Q1–Q6)

| Question | Baseline (before) | Current state (after) | Live evidence in AKMON | Remaining archive gaps (honest) |
| :--- | :--- | :--- | :--- | :--- |
| **Q1. Vienna Anschluss & Austrian Restitution** | Low — German/French core only | **Medium** | **451** Austrian/European restitution commission rulings, **453** Austrian *Lexikon Provenienzforschung* factual authorities (`lexikon_at`), **15** French MAE 209SUP Vienna claims, **18,204** canonical authorities (ULAN/TGN/AAT/GND). | Dorotheum auction catalogues, Zentralstelle für Denkmalschutz files, and Austrian federal museum provenance registers are not yet open bulk feeds. |
| **Q2. Führermuseum Linz & Dealer Human Trail** | Medium — works over-clustered on shared numbers; actors embedded in prose | **High** | Audited **80,351** identifier links, marked **3,441** colliding edges `disputed`, split **1,690** over-clustered works into **5,321** clean dossiers (`notice:MNR00380` 13 → 3 records). Extracted **30,673** actors, **402,031** source-attributed `event_claim` nodes (**46,184** `seizure` reported, **22,896** `reported_loss`, **4,954** `restitution`), **448,260** party links. **174** live Linz + Karl Haberstock works (up from 40 after full provenance/actor indexing). | Private German dealer archives beyond ALIU, Knoedler, Goupil, and DHM Linz remain fragmentary. |
| **Q3. M-Aktion & Household/Decorative Objects** | Very Low — paintings-only focus | **Medium-High** | Ingested **20,247** French MAE 209SUP recovery/M-Aktion records (private street addresses stripped; classified into an 11-class Getty AAT object taxonomy: furniture, silver/metalwork, Judaica, textiles, ceramics, books, jewelry, paintings) + **2,797** Belgian looted works (**23,044** combined). | Dutch and Belgian household furniture shipment ledgers outside 209SUP and Belgium Looted are not yet digitized in open bulk form. |
| **Q4. ERR Jeu de Paume Network & Corridors** | High (records) / Medium (corridors) | **High** | **40,727** ERR Jeu de Paume cards with paired owner/collection IDs (zero Cartesian owner × collection crossing), **618,843** ordered geographic stops across **647** canonical places, **60** focused Paris corridors, and **1,146** unmerged, geometrically verified visual photo leads. | Surviving ERR transport crate manifests that were never cross-indexed to NARA or MNR remain unlinked. |
| **Q5. Colonial-Era Acquisition → Nazi-Era Looting** | N/A | **Honest Abstention (100% pass)** | Zero fabricated bridge claims; Ask and benchmark gate explicitly abstain and name missing pre-1933 colonial ethnographic acquisition archives. | Phase 2 scope: colonial ethnographic catalogues and museum accession books before 1933. |
| **Q6. Nazi-Era Looting → Soviet Trophy Brigades** | N/A | **Honest Abstention (100% pass)** | Zero fabricated reverse-direction counts; Ask and benchmark gate explicitly abstain and name missing Soviet Trophy Brigade and Russian museum accession inventories. | Phase 2 scope: Pushkin, Hermitage, and Soviet Trophy Brigade post-1945 transfer records. |

## Corpus Growth (40 Live Sources in AKMON)

Key open sources integrated into AKMON Chronos (`2,239,594` `provenance_record` nodes total):

| Source | Records | Licence / Handling |
| :--- | ---: | :--- |
| SMK Copenhagen Open Data (`smk_open`) | 44,322 | CC0 / Public Domain |
| ERR Jeu de Paume Database (`err_card`) | 40,727 | Public research archive; paired owner/collection cells |
| Art Institute of Chicago (`aic_open`) | 35,453 | CC0 1.0 (CC BY descriptions omitted) |
| Rijksmuseum Amsterdam LIDO (`rijksmuseum_lido`) | 35,000 | CC0 1.0 (streamed from 12.4 GB LIDO XML) |
| Cleveland Museum of Art (`cleveland_open`) | 31,431 | CC0 1.0 |
| Smithsonian Open Access (`smithsonian_archive`) | 25,000 | CC0 1.0 (AAA art-market, dealer, collector finding aids) |
| NARA RG 260 Property Cards (`card`, fine-tuned Qwen2.5-VL OCR) | 22,916 | US Public Domain (NARA); OCR fields marked machine-read |
| French MAE 209SUP Recovery / M-Aktion (`diplomatie_209sup`) | 20,247 | Licence Ouverte / Etalab; street addresses stripped |
| Metropolitan Museum of Art (`met_open`) | 16,768 | CC0 1.0 |
| ArCo / ICCD Italian Cultural Heritage (`arco_iccd`) | 13,022 | CC BY-SA 4.0 (streamed from 48.7 GB N-Triples tarball) |
| Bayerische Staatsgemäldesammlungen (`pinakothek_bstgs`) | 2,850 | Factual catalogue metadata with citation |
| Belgian Looted Art (`belgium_looted`) | 2,797 | Open public archive |
| Austrian *Lexikon Provenienzforschung* (`authority:lexikon_at`) | 453 | Factual authority entries only; zero prose republished |

## Visual Matching (Multi-Vector DINOv2 + RootSIFT/MAGSAC)

Archival B&W photographs frequently differ from modern museum photography in crop, framing, contrast, and multi-object wall/catalog layouts. Dense global embeddings miss cropped or multi-artwork plates; Verso pairs **multi-vector 4x4 patch MaxSim** (DINOv2-base, `17 x 768` float16 per image + detected sub-crops) with **Stage 2 RootSIFT + `USAC_MAGSAC`** geometric keypoint verification (`inliers >= 30`, `inlier_ratio >= 0.40`).

- **Full Munich CCP Photo Corpus (`scripts/visual_match_full.py`):**
  - Embedded **89,146** artwork images + **9,056** detected multi-object/wall crops (**98,187** total multi-vector descriptors) across **37,816** Munich CCP queries and **60,538** museum/Wikidata gallery paintings.
  - **Gold evaluation (384 pairs over 60,538 paintings):**
    - Dense Global Recall@1: **92.97%** (MRR `0.9416`)
    - Multi-Vector 4x4 MaxSim Recall@1: **95.05%** (MRR `0.9566`, **+2.08 pts** Recall@1)
    - Stage 2 RootSIFT + `USAC_MAGSAC` Gold Recall: **97.40%** (`374/384`), Hard-Negative FPR `3.91%` (`15/384`)
  - **Novel verified leads ingested (kept unmerged):** **1,154** live `visual_candidate` edges in AKMON and the Triage UI (**1,146** Munich CCP photo leads including **45** multi-object crop-region matches, plus **8** newly verified NARA property card pasted-photo leads below).
- **NARA Property Card Pasted-Photo Matching (`scripts/visual_match_cards.py`):**
  - Scanned all **22,916** VLM-OCR'd front NARA property cards using card-relative paper-median thresholding inside the printed `PHOTO` box; extracted **1,996** pasted artwork photographs across **1,952** cards and ranked them via GPU multi-vector 4x4 MaxSim against **60,538** museum and Wikidata paintings, geometrically verifying **2,711** candidates with 16-CPU RootSIFT + `USAC_MAGSAC`.
  - **8 novel, unmerged, high-precision `card` ↔ `museum`/`wikidata` leads verified** (91.4%–99.2% MAGSAC inlier ratio, 45–467 inliers), including:
    - `card:167357103` & `card:167640144` (*History of Paris / Destruction of Troy*) ↔ `wikidata:Q30134280` (Matthias Gerung, 467 & 419 inliers)
    - `card:167357121` & `card:167640631` (*Man reading in his laboratory*) ↔ `wikidata:Q60448439` (Thomas Wijck, *L'Alchimiste*, 317 & 284 inliers)
    - `card:167357555` (*Bathing women surprised by Satyr*) ↔ `wikidata:Q28060257` (Claes Tol, 243 inliers)
    - `card:167367402` (*Landscape with Arch*) ↔ `wikidata-item:Q19913271` (59 inliers)
    - `card:167630953` (*Portrait of a Woman with Red Flower*) ↔ `wikidata:Q111643327` (Hans Makart, 53 inliers)
    - `card:167399392` (*Crucifixion*) ↔ `museum:rijks:200109301` (Giovanni da Milano, Rijksmuseum, 45 inliers)

## Continuous MOSAIC Benchmark & Multi-LLM Evaluation

- **Offline PR Gate (`benchmarks/mosaic/runner.py`):** **14/14 PASS** on every PR (Tier-0 epistemic invariants, zero opaque scores, zero flat accusation strings, no gap bridging, no ERR Cartesian crossing, L1–L4 parser/taxonomy/grounding/abstention gates).
- **Live System Suite (`benchmarks/mosaic/live_eval.py` against `verso-dev` + Akmon MCP):** **10/10 PASS** (canonical AKMON generation verified, 7 public endpoints clean of forbidden keys, `notice:MNR00380` cluster clean at 3 records, Q1–Q4 live coverage checks, Akmon MCP `search` and `map` bounded reads).
- **Multi-LLM Grounding & Uncertainty Calibration (Q1–Q6, deterministic L4 gate):**

| Model | Score | Q1 | Q2 | Q3 | Q4 | Q5 (Abstain) | Q6 (Abstain) | Key observation |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |
| `openai:gpt-6-luna` | **6/6** | PASS | PASS | PASS | PASS | PASS | PASS | **100% pass** (1.6–11.7 s/question); live Verso production Ask model; calibrated `partial_abstain` on Q1–Q4 and clean abstentions on Q5–Q6. |
| `openai:gpt-4.1` | **6/6** | PASS | PASS | PASS | PASS | PASS | PASS | **100% pass** (1.1–3.2 s/question); fastest baseline; clean inline `[id]` citations and calibrated abstentions. |
| `openai:gpt-5` | **5/6** | PASS | PASS | PASS | FAIL | PASS | PASS | Strong grounded Q1–Q3 & Q5–Q6; returned non-JSON prose on Q4 (10–32 s/question). |
| `openai:gpt-4.1-mini` | **5/6** | PASS | PASS | PASS | PASS | PASS | FAIL | Clean grounded Q1–Q5; abstained on Q6 without naming the missing `'russian'` inventory. |

Across all **24 model runs**, total pass rate rose from **14/24 (58%) → 22/24 (92%)** after tightening inline-citation discipline and upgrading search/MCP grounding, with **0% fabricated citations**, **0% flat accusation language**, and **both `gpt-4.1` and `gpt-6-luna` scoring 6/6**.
