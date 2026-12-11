# Verso Production Deployment (`ops/prod/`)

Production runs completely isolated from `verso-dev`:

- **Web & API (`verso.service`):** `127.0.0.1:4176` (`User=verso`), backed by Akmon PostgreSQL (`verso_serve`), the DINOv2 multi-vector + RootSIFT/MAGSAC visual index (`/srv/almagest/raw/verso-visual-index`), and OpenAI `gpt-6-luna` for Ask.
- **Akmon MCP (`verso-mcp.service`):** `127.0.0.1:4217` (`User=verso`), read-only 6-tool allowlist (`inspect,search,expand,filter,map,aggregate`), raw SQL disabled.
- **Caddy front end (`almagest-caddy.service`):** Serves `https://verso.128-52-138-205.sslip.io` and `https://almagest.128-52-138-205.sslip.io`, capping request bodies to `512KB` everywhere except `/api/atlas/provenance/visual-search` (`14MB`).

## Deploying a New Release

```bash
chmod +x ops/prod/deploy-prod.sh
./ops/prod/deploy-prod.sh
```

The script builds `frontend/dist`, uploads an immutable release archive to `/srv/almagest/pgdata/verso/releases/<stamp>`, syncs `.venv` from `uv.lock`, switches `/srv/verso/current`, restarts `verso.service`, and runs the 10/10 `benchmarks/mosaic/live_eval.py` gate. If the gate fails, it automatically restores the previous release symlink and restarts `verso.service`.

## Optional Accounts & OAuth 2.0

Browsing, search, Explore, Map, Network, Actor Dossiers, Record Dossiers, Legal Frameworks, and shared Investigation Briefs (`/provenance/brief/<slug>`) remain open without login. Setting `VERSO_AUTH_REQUIRED_FOR_AI=1` requires a free account for Ask and uploaded-photo visual search.

Email + Password accounts work out of the box (PostgreSQL `verso_app.users` / `sessions` / `workspaces`). To enable OAuth 2.0 providers, add any of the following pairs to `/etc/verso/env` (and `/etc/verso-dev/env` for dev) and restart the service:

```bash
# Google OAuth callback: https://<host>/api/auth/oauth/google/callback
VERSO_OAUTH_GOOGLE_CLIENT_ID=...
VERSO_OAUTH_GOOGLE_CLIENT_SECRET=...

# GitHub OAuth callback: https://<host>/api/auth/oauth/github/callback
VERSO_OAUTH_GITHUB_CLIENT_ID=...
VERSO_OAUTH_GITHUB_CLIENT_SECRET=...

# ORCID OAuth callback: https://<host>/api/auth/oauth/orcid/callback
VERSO_OAUTH_ORCID_CLIENT_ID=...
VERSO_OAUTH_ORCID_CLIENT_SECRET=...
```
