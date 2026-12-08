# Contributing

## Conventions

- **Keep raw source text.** Store parsed values next to verbatim source fields (`*_verbatim`) and record which rule or extractor produced them.
- **Keep gaps and uncertainty explicit.** Checks return `pass`, `finding`, or `cannot_tell` with a typed reason. Map views do not draw lines across undocumented gaps.
- **Treat matches as leads.** Automated matches, dealer-index mentions, and loss-list candidates are leads for human review, not assertions of ownership or wrongdoing.
- **Respect licensing and privacy.** Every source declares a reuse tier (`OPEN`, `REFERENCE`, or `WITHHELD` in `deployment/provenance/export_records.py`). Strip private contact details from public exports and rate-limit remote fetches.

## Where things live

- **New data source:** Add a parser under `deployment/provenance/provenance_sources/` and register it in `deployment/provenance/source_registry.yaml`, or add a standalone harvester under `deployment/mosaic/mosaic_sources/`.
- **New consistency check:** Declare it in `deployment/provenance/packs/wartime_provenance.yaml` and implement the check in `deployment/provenance/provenance_checks/`.
- **API or UI changes:** Backend routes live in `services/verso/`; the React + MapLibre frontend lives in `frontend/src/`.

## Checks before opening a PR

```bash
uv run pytest -q
cd frontend && pnpm run typecheck && pnpm run lint && pnpm run test && pnpm run build
```
