# Verso

Verso is a provenance research workbench built on [AKMON](https://github.com/mitdbg/akmon) by the MIT Data Systems Group. It brings together wartime collecting-point records, museum catalogues, dealer stock books, auction sales, loss lists, and restitution rulings in one searchable graph with side-by-side comparison, geographic trails, deterministic consistency checks, visual matching, and a grounded Q&A assistant.

Verso holds leads for human researchers. It never auto-merges unverified candidates, never assigns flat perpetrator or victim labels, and never bridges undocumented gaps in ownership history.

## Architecture

1. **Canonical graph (`akmon/`, `deployment/provenance/`)** — Ingests open archival, museum, dealer, and restitution sources into an AKMON Chronos knowledge graph in PostgreSQL. Records, dossiers (`provenance_work`), ordered geographic stops, source-attributed actors and event claims (separating transfer type from duress), authority links (ULAN, TGN, AAT, GND), dated legal frameworks, and Concord cross-source discrepancy findings are stored in immutable published generations.
2. **Projection and API (`scripts/project_akmon_to_verso.py`, `services/verso/`)** — Materializes the latest published AKMON generation into a read-only PostgreSQL serving schema (`verso_serve`) served by FastAPI, with full-text search, work filtering, corridor networks, Linked Art JSON-LD export, and persistent researcher triage reviews. For local development without PostgreSQL, the server also reads a self-contained SQLite demo export built by `scripts/build_demo_data.py`.
3. **Workbench UI (`frontend/`)** — React, TypeScript, and MapLibre interface organized into four views:
   - **Explore** — List, map, places, and corridor network over works and records.
   - **Triage** — Review queues for Concord consistency findings, candidate record links, unmerged visual matches, and machine-read OCR fields.
   - **Ask** — Research chat over a read-only AKMON MCP server (`inspect`, `search`, `expand`, `filter`, `map`, `aggregate`; raw SQL disabled), with post-hoc citation and number grounding checks.
   - **Data** — Source inventory, licence terms, legal frameworks, and identifier guides.
4. **OCR and visual matching (`deployment/mosaic/`, `scripts/visual_match_*.py`)** — Fine-tuned Qwen2.5-VL OCR pipeline for NARA RG 260 property cards, and a two-stage visual retrieval pipeline (multi-vector DINOv2 4x4 patch MaxSim with multi-object crop detection followed by RootSIFT + `USAC_MAGSAC` geometric verification) that feeds unmerged `visual_candidate` leads back into AKMON.
5. **MOSAIC benchmark (`benchmarks/mosaic/`)** — Offline CI regression suite (`runner.py`) enforcing epistemic invariants, parser accuracy, taxonomy, and citation grounding, paired with a live REST, Akmon MCP, and multi-LLM evaluator (`live_eval.py`).

## Repository layout

```text
verso/
├── akmon/                                  # Submodule: mitdbg/akmon (OKG substrate)
├── services/verso/                         # FastAPI backend, Postgres/SQLite stores, MCP Ask routes
├── frontend/                               # React + TypeScript + MapLibre UI
├── deployment/
│   ├── provenance/                         # AKMON deployment, ontology, adapters, checks, human-trail extractors
│   │   ├── deployment.yaml                 # AKMON deployment manifest
│   │   ├── source_registry.yaml            # Source catalogue and reuse tiers
│   │   ├── akmon_kb_store.py               # Canonical AKMON Chronos ingestion and publish CLI
│   │   ├── akmon_entity_resolution_fix.py  # Cross-source identifier collision audit and work splitting
│   │   ├── akmon_human_trail.py            # Source-attributed actor and event-claim extractor
│   │   ├── provenance_sources/             # Source adapters (NARA, MNR, ERR, DHM, MAE 209SUP, museums, LIDO, ArCo)
│   │   ├── provenance_checks/              # Deterministic Concord check plugins
│   │   └── reference/                      # Place gazetteer, legal frameworks, ALIU 1945–46 index
│   └── mosaic/                             # NARA RG 260 harvester, OCR fusion, and VLM fine-tuning pipeline
├── scripts/
│   ├── project_akmon_to_verso.py           # Published AKMON generation -> verso_serve PostgreSQL materializer
│   ├── visual_match_full.py                # Full-corpus DINOv2 multi-vector + RootSIFT/MAGSAC photo matcher
│   ├── visual_match_cards.py               # NARA property card embedded-photo crop detector and matcher
│   └── build_demo_data.py                  # Builds a small public-domain SQLite demo dataset
├── benchmarks/mosaic/                      # Offline PR gate (runner.py) and live/multi-LLM suite (live_eval.py)
├── docs/                                   # RFCs and MOSAIC evaluation readouts
└── tests/                                  # Backend, parser, and MOSAIC track tests
```

## Quickstart (local demo, no database required)

```bash
# 1. Install Python dependencies and build the public-domain sample dataset
uv sync --group dev
uv run python scripts/build_demo_data.py --out demo-data

# 2. Build the frontend
cd frontend && pnpm install && pnpm run build && cd ..

# 3. Start the server
VERSO_DATA_DIR=$PWD/demo-data VERSO_STATIC_ROOT=$PWD/frontend/dist \
  uv run uvicorn services.verso.app:app --host 127.0.0.1 --port 4174
```

Open `http://127.0.0.1:4174/`. For frontend hot reload, run `cd frontend && pnpm run dev` in a second terminal and open `http://127.0.0.1:4173/` (Vite proxies `/api/atlas` to port `4174`).

## Full pipeline with AKMON and PostgreSQL

Clone with submodules so `deployment/provenance/` resolves against `mitdbg/akmon`:

```bash
git clone --recurse-submodules https://github.com/mitdbg/verso.git
```

Ingest open sources into AKMON Chronos, publish an immutable generation, and materialize `verso_serve`:

```bash
# Install provenance pipeline environment
cd deployment/provenance && uv sync --group dev && cd ../..

# Ingest sources and publish an AKMON generation
deployment/provenance/.venv/bin/python deployment/provenance/akmon_kb_store.py \
  --dsn "$VERSO_PG_DSN" \
  --raw-root "$PROVENANCE_DATA_ROOT" \
  --ingest met_openaccess,cleveland_openaccess,aic_openaccess,smk_public_domain,diplomatie_209sup,pinakothek_bstgs,rijksmuseum_lido,smithsonian_archives,arco_iccd \
  --publish

# Project the published generation into verso_serve
deployment/provenance/.venv/bin/python scripts/project_akmon_to_verso.py \
  --akmon-dsn "$VERSO_PG_DSN" \
  --verso-dsn "$VERSO_PG_DSN"
```

Start the FastAPI app against PostgreSQL with `VERSO_PG_DSN=... VERSO_STATIC_ROOT=$PWD/frontend/dist`. See [deployment/provenance/README.md](deployment/provenance/README.md) for source acquisition, reuse tiers, and check details.

## Optional: Ask over read-only AKMON MCP

`/provenance/ask` queries a read-only AKMON MCP server (`inspect`, `search`, `expand`, `filter`, `map`, `aggregate`; `query`/SQL is refused) and verifies every cited node ID and number against tool output. Configure with:

- `ATLAS_PROVENANCE_MCP_URL` — AKMON MCP server URL (e.g. `http://127.0.0.1:4216/mcp`)
- `ATLAS_PROVENANCE_MCP_TOKEN_FILE` — bearer token file for the MCP server
- `ATLAS_PROVENANCE_CHAT_PROVIDER` — `openai` (default) or `openrouter`
- `ATLAS_PROVENANCE_CHAT_MODEL` — model ID (e.g. `gpt-4.1`, `gpt-6-luna`, or an OpenRouter model ID)
- `OPENAI_KEY_FILE` / `OPENAI_API_KEY` (or `OPENROUTER_KEY_FILE` / `OPENROUTER_API_KEY`)

When `ATLAS_PROVENANCE_GENERATION` is unset and `VERSO_PG_DSN` is configured, Verso pins Ask automatically to the latest published AKMON generation stamped in `verso_serve.meta`.

## Tests and benchmarks

```bash
# Backend, API, and MOSAIC parser tests
uv run pytest -q

# Offline MOSAIC benchmark gate (14 checks: Tier-0 invariants, L1-L4)
uv run python benchmarks/mosaic/runner.py --profile pr --offline --fail-on-regression

# Provenance pipeline and AKMON tests (requires git submodules)
cd deployment/provenance && uv sync --group dev && uv run pytest -q && cd ../..

# Frontend typecheck, lint, unit tests, and production build
cd frontend
pnpm run typecheck
pnpm run lint
pnpm run test
pnpm run build
```

## Contributing and license

See [CONTRIBUTING.md](CONTRIBUTING.md). Licensed under the [MIT License](LICENSE).
