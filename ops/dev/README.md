# Verso Dev Deployment (Option A — Side-by-Side)

Runs an isolated **Verso development instance** (`verso-dev.service`) on
`127.0.0.1:4175`, completely separate from any production service on `:4174`.

- **No Postgres required** for the workbench, map, findings, movement network,
  case shortlist, dossier export, or OCR review queue.
- **Read-only data mount** (`VERSO_DATA_DIR`) points to an exported provenance
  folder (`records.sqlite`, `places.sqlite`, `findings.json`, `images/`), so dev
  can share the full dataset safely without risking production state.
- **Writable dev notes directory** (`VERSO_NOTES_DIR=/var/lib/verso-dev/notes`)
  keeps dev shortlists (`notes.jsonl`) and human OCR reviews (`ocr-reviews.jsonl`)
  isolated from production.

## 1. One-time host install

Copy `ops/dev/` to the host (or check out `mitdbg/verso` on the host) and run:

```sh
sudo ops/dev/install-dev.sh --data-dir /path/to/provenance-data
```

Edit `/etc/verso-dev/env` if you want to customize `VERSO_DATA_DIR`, optional
Ask MCP/OpenRouter credentials, or bind port (`4175` by default).

## 2. Deploy a branch/commit from your workstation

```sh
export VERSO_DEV_SSH="ssh <your-host-alias>"
ops/dev/deploy-dev.sh --ref dev
```

`deploy-dev.sh` ships a lightweight git bundle of the requested ref, builds the
frontend and Python environment into a new timestamped release under
`/srv/verso-dev/releases/`, switches `/srv/verso-dev/current`, restarts
`verso-dev.service`, and health-checks `/api/atlas/config`. If the health check
fails, it automatically rolls back to the previous release.

## 3. Reach dev safely

- **SSH tunnel (zero firewall changes):**
  ```sh
  ssh -L 4175:127.0.0.1:4175 <your-host-alias>
  # open http://127.0.0.1:4175
  ```
- **Dev subdomain via Caddy:** include `ops/dev/verso-dev.caddy` in your Caddy
  config with `VERSO_DEV_HOST`, `VERSO_DEV_USER`, and `VERSO_DEV_HASH` set.

## 4. Local Docker mirror

```sh
VERSO_DATA_DIR=/path/to/data docker compose -f docker-compose.dev.yml up --build
```
