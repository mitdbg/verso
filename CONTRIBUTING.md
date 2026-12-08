# Contributing to Verso

We welcome contributions from provenance researchers, archivists, digital humanities teams, and systems/ML engineers working on MOSAIC and open art provenance tooling.

## Core standards

Every contribution that touches provenance records, extraction, or UI presentation must uphold four invariants:

1. **Keep verbatim text beside parsed values.** Never overwrite raw source fields (`*_verbatim`); attach the rule name or extractor version that produced each cleaned field.
2. **Represent uncertainty explicitly.** Checks must use three-valued outcomes (`pass`, `finding`, `cannot_tell`) and map routes must never draw continuous lines across undocumented gaps.
3. **Never present leads as accusations.** Automated matches, dealer-index hits, and loss-list leads must always carry plain epistemic framing for human review.
4. **Respect source licensing and privacy.** Every new source needs explicit reuse terms (`OPEN`, `REFERENCE`, or `WITHHELD` in `deployment/provenance/export_records.py`), polite rate-limited fetching, and PII filtering where applicable.

## Ways to extend Verso

- **Add a data source connector:** Follow existing parsers under `deployment/provenance/provenance_sources/` (e.g., `err_records.py`, `museum_open_data.py`, `sale_records.py`) or standalone harvesters under `deployment/mosaic/mosaic_sources/` (e.g., `nara_catalog.py`, `nara_ccp.py`).
- **Add a deterministic consistency check:** Define terms and rules in `deployment/provenance/packs/wartime_provenance.yaml` and implement the check plugin in `deployment/provenance/provenance_checks/`.
- **Improve the workbench, map, or Ask UI:** Backend routes live in `services/verso/`, and the React + MapLibre frontend lives in `frontend/src/`.

## Local verification before opening a PR

```bash
uv run pytest -q
cd frontend && pnpm run typecheck && pnpm run lint && pnpm run test && pnpm run build
```
