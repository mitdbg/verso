# Deploying Verso

Verso serves a read-only SQLite/JSON export folder (`VERSO_DATA_DIR`) and the built frontend (`frontend/dist`) from one FastAPI process.

## Docker

```bash
docker build -t verso:latest .
docker run --rm -p 4174:4174 \
  -v /path/to/export:/data/verso:ro \
  verso:latest
```

To test with the built-in demo export:

```bash
uv run python scripts/build_demo_data.py --out demo-data
docker run --rm -p 4174:4174 -v "$PWD/demo-data:/data/verso:ro" verso:latest
```

## Systemd (Linux VM behind Caddy/nginx)

1. Clone `mitdbg/verso` into `/srv/verso/repo`, build the frontend (`cd frontend && pnpm install --frozen-lockfile && pnpm run build`), and sync Python (`uv sync --no-dev`).
2. Copy `.env.example` to `/etc/verso/verso.env` and set `VERSO_DATA_DIR` to the published export folder.
3. Install `deploy/verso.service` to `/etc/systemd/system/verso.service`:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now verso
sudo systemctl status verso
```

4. Reverse-proxy `127.0.0.1:4174` from Caddy or nginx. If using Caddy's reader-address headers, set `ATLAS_PROXY_SECRET_FILE` so Verso trusts only the local proxy.
