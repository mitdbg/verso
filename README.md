# Verso

Verso is a web workbench and data pipeline for art provenance research. It combines wartime archive records, museum catalogues, auction sales, loss lists, and restitution records into a searchable interface with side-by-side comparison, geographic trails, cross-source consistency checks, and an optional graph-backed Q&A assistant.

Built on [AKMON](https://github.com/mitdbg/akmon) by the MIT Data Systems Group.

## How it works

1. **Ingest and check** (`deployment/provenance/`, `deployment/mosaic/`) — Extracts structured records from archival and museum sources into an AKMON knowledge graph, runs deterministic cross-source checks (dimensions, collecting-point numbers, ownership gaps, dealer mentions, loss-list candidates), and compiles a read-only export folder (`records.sqlite`, `places.sqlite`, `findings.json`, `translations-en.json`).
2. **Serve** (`services/verso/`) — A standalone FastAPI server over that export folder. No database server is required at serving time.
3. **Browse** (`frontend/`) — A React, TypeScript, and MapLibre UI for searching records, comparing candidates, reviewing check findings, inspecting work paths on a map, and querying a read-only MCP graph server.

## Layout

```
verso/
├── akmon/                                  # Submodule: mitdbg/akmon (OKG substrate)
├── services/verso/                         # FastAPI backend and optional MCP chat routes
├── frontend/                               # React + TypeScript + MapLibre UI
├── deployment/
│   ├── provenance/                         # Graph manifest, schema, extractors, checks, exporters
│   │   ├── deployment.yaml                 # AKMON deployment definition
│   │   ├── source_registry.yaml            # Source catalog and reuse tiers
│   │   ├── packs/wartime_provenance.yaml   # Extraction and check pack
│   │   ├── pack_modules/wartime_provenance/schema.yaml  # Compiled ontology schema
│   │   ├── provenance_packs/               # Local pack parser, item extractor, AKMON fact emitter, check runner
│   │   ├── provenance_sources/             # Source adapters and parsers
│   │   ├── provenance_checks/              # Cross-source check plugins
│   │   ├── reference/                      # Place gazetteer and ALIU 1945-46 index
│   │   └── export_{records,findings,places}.py  # Read-only export builders
│   └── mosaic/                             # Standalone NARA RG 260 harvester, OCR fusion, VLM pilot
├── eval/mosaic/                            # Reference object-matching evaluation notes
├── scripts/build_demo_data.py              # Generates a small public-domain demo export
└── tests/                                  # Backend (tests/verso/) and NARA (tests/mosaic/) tests
```

## Quickstart

Verso runs locally over a generated public-domain sample dataset with no external database:

```bash
# 1. Install Python dependencies and build sample data
uv sync --group dev
uv run python scripts/build_demo_data.py --out demo-data

# 2. Build the frontend
cd frontend && pnpm install && pnpm run build && cd ..

# 3. Start the server
VERSO_DATA_DIR=$PWD/demo-data VERSO_STATIC_ROOT=$PWD/frontend/dist \
  uv run uvicorn services.verso.app:app --host 127.0.0.1 --port 4174
```

Open `http://127.0.0.1:4174/`.

For frontend hot reload, run `cd frontend && pnpm run dev` in a second terminal and open `http://127.0.0.1:4173/` (Vite proxies `/api/atlas` to port `4174`).

## Tests

```bash
# Backend and NARA parser tests
uv run pytest -q

# Provenance ingestion, pack, check, and exporter tests (requires git submodules)
cd deployment/provenance && uv sync --group dev && uv run pytest -q && cd ../..

# Frontend checks and unit tests
cd frontend
pnpm run typecheck
pnpm run lint
pnpm run test
pnpm run build
```

## Full pipeline and AKMON

Clone with submodules so `deployment/provenance/` resolves against public `mitdbg/akmon`:

```bash
git clone --recurse-submodules https://github.com/mitdbg/verso.git
```

The ingestion pipeline, source list, and export commands are documented in [deployment/provenance/README.md](deployment/provenance/README.md). The web app (`services/verso/`, `frontend/`), demo builder, and NARA harvester (`deployment/mosaic/`) run standalone without installing `akmon/`.

## Optional: Ask (MCP)

The `/provenance/ask` view connects to a read-only AKMON MCP server (`inspect`, `search`, `expand`, `filter`, `map`, `aggregate`; raw SQL tools are rejected) and verifies returned node IDs and numbers against tool output. Enable it with:

- `ATLAS_PROVENANCE_MCP_URL` — MCP server endpoint
- `ATLAS_PROVENANCE_GENERATION` — published graph generation ID
- `OPENAI_API_KEY` or `OPENROUTER_API_KEY` — model provider key

## Contributing and license

See [CONTRIBUTING.md](CONTRIBUTING.md). Licensed under the [MIT License](LICENSE).
