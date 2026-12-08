# Verso

**Verso** is an open, source-grounded art provenance research workbench developed by the MIT Data Systems Group for the [MOSAIC](https://github.com/mitdbg) provenance research initiative.

It brings together wartime archival records, museum catalogues, dealer stock books, auction sales, loss claims, and restitution rulings into a unified, auditable workspace—while preserving verbatim source text, explicit uncertainty, licensing boundaries, and full data provenance.

## Design principles

- **Source-skeptical by construction:** Every cleaned, normalized, or extracted value sits beside the verbatim text (`*_verbatim`) and names the rule or method that produced it (`stated`, `extracted`, `machine`, `link`).
- **Explicit uncertainty:** Consistency checks return three-valued outcomes (`pass`, `finding`, `cannot_tell` with typed reasons). Map routes refuse to draw lines across undocumented gaps.
- **Leads, never accusations:** Naming a person, dealer, or loss entry is presented as a lead for a researcher to verify—never as evidence of wrongdoing or ownership.
- **Rights & privacy enforcement:** Every source carries an explicit reuse tier (`OPEN`, `REFERENCE`, or `WITHHELD`), and private street addresses, telephone numbers, and e-mails are filtered from open exports.

## Repository layout

```
verso/
├── akmon/                                  # Git submodule: MIT DBG AKMON (OKG) knowledge-graph substrate
├── services/verso/                         # FastAPI backend: records workbench, map & work paths, findings, Ask chat (MCP)
├── frontend/                               # React + TypeScript + MapLibre UI (Find, Compare, Record, Review, Places, Sources, Map, Ask)
├── deployment/
│   ├── provenance/                         # Knowledge graph definition, extractors, Concord checks, and exporters
│   │   ├── deployment.yaml                 # OKG deployment manifest (graph id `provenance`, modules, sources)
│   │   ├── source_registry.yaml            # All ~25 archival, museum, market, and restitution sources with rights tiers
│   │   ├── packs/wartime_provenance.yaml   # Concord pack: typed record extraction & cross-source check declarations
│   │   ├── pack_modules/wartime_provenance/schema.yaml  # Compiled ontology schema (node subtypes, attributes, edges)
│   │   ├── provenance_sources/             # 22 source extractors & parsers (NARA, POP/MNR, ERR, Dutch portal, RBS, museums, Getty sales, Wikidata, dealers)
│   │   ├── provenance_checks/              # 13 deterministic cross-source checks (size, numbers, war gaps, dealers, ledgers, loss lists)
│   │   ├── reference/                      # Curated place gazetteer (`places.yaml`) & ALIU 1945–46 biographical index
│   │   └── export_{records,findings,places}.py  # Build the read-only SQLite/JSON export served by `services/verso/`
│   └── mosaic/                             # Standalone NARA RG 260 property-card harvester, OCR fusion, and VLM extraction pilot
├── eval/mosaic/                            # Reference evaluation patterns for cross-source object matching
├── scripts/                                # Local demo dataset generator (`build_demo_data.py`)
└── tests/                                  # Backend (`tests/verso/`) and NARA parser (`tests/mosaic/`) test suites
```

## Quickstart (local demo in 3 commands)

Verso's web app and API run standalone over a read-only SQLite export folder—no database server or private dependencies required.

```bash
# 1. Install Python dependencies and build a small public-domain demo export
uv sync --group dev
uv run python scripts/build_demo_data.py --out demo-data

# 2. Build the frontend
cd frontend && pnpm install && pnpm run build && cd ..

# 3. Start Verso
VERSO_DATA_DIR=$PWD/demo-data VERSO_STATIC_ROOT=$PWD/frontend/dist \
  uv run uvicorn services.verso.app:app --host 127.0.0.1 --port 4174
```

Open `http://127.0.0.1:4174/` in your browser.

For frontend development with hot reload, run Vite in a second terminal (`cd frontend && pnpm run dev`) and open `http://127.0.0.1:4173/`.

## Running tests

```bash
# Backend + NARA harvester tests
uv run pytest -q

# Frontend typecheck, lint, unit tests, and production build
cd frontend
pnpm run typecheck
pnpm run lint
pnpm run test
pnpm run build
```

## Full data pipeline & OKG / Concord ingestion

The ingestion adapters and deterministic Concord checks live under [`deployment/provenance/`](deployment/provenance/README.md), covering:

- **Wartime & archival records:** NARA RG 260 Munich/Wiesbaden/Marburg/ERR property cards, Munich CCP photographs, ERR Jeu de Paume cards, NARA ERR/Hitler albums, DHM Göring collection
- **Museum catalogues & open data:** Met, NGA, AIC, Cleveland, Getty, Walters, SMK, Rijksmuseum, Joconde, Mia, MoMA, Tate, Smithsonian, Yale LUX, Wikidata
- **Art market & loss lists:** Getty Provenance Index D-sales (1900–1945) & Knoedler/Goupil stock books, French Rose-Valland MNR/JdP notices, French *Répertoire des biens spoliés* (RBS), Dutch WO2 Heritage Portal (NK/SNK), Russian `lostart.ru`
- **Restitution rulings & reference indices:** UK Spoliation Advisory Panel, Austrian Art Restitution Advisory Board, Dutch Restitutions Committee, German Advisory Commission, US ALIU 1945–46 Biographical Index

> **Note on AKMON & Concord:** This repository pins the public [AKMON (`mitdbg/akmon`)](https://github.com/mitdbg/akmon) substrate as the `akmon/` submodule (`git clone --recurse-submodules`). AKMON `v0.6.0` provides the core OKG graph engine, document-version ingestion, and MCP server; the `okg.substrate.concord.packs` runtime used by `deployment/provenance/pyproject.toml` is currently being upstreamed from the Concord development branch into AKMON. The web workbench (`services/verso/`), frontend (`frontend/`), and NARA card harvester (`deployment/mosaic/`) run completely standalone without Concord or Postgres.

## Optional: Provenance Ask (MCP chat)

Verso includes an optional research chat page (`/provenance/ask`) backed by any read-only OKG MCP server (`inspect`, `search`, `expand`, `filter`, `map`, `aggregate`; SQL tools are explicitly refused). Configure it via environment variables (`VERSO_PROVENANCE_MCP_URL`, `VERSO_PROVENANCE_GENERATION`, `OPENAI_API_KEY` or `OPENROUTER_API_KEY`; legacy `ATLAS_PROVENANCE_*` names are also accepted).

## Roadmap & contributing

See [ROADMAP.md](ROADMAP.md) for the upcoming MOSAIC milestones and [CONTRIBUTING.md](CONTRIBUTING.md) for how to add new data sources, checks, or UI views.

## License

[MIT](LICENSE)
