#!/usr/bin/env bash
# Deploy an immutable Verso release to production (/srv/verso/current on 127.0.0.1:4176)
# with a live 10/10 MOSAIC gate and automatic symlink rollback on failure.
set -euo pipefail

HOST="${VERSO_PROD_HOST:-ubuntu@128.52.138.205}"
JUMP="${VERSO_PROD_JUMP:-ubuntu@128.52.143.100}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)-$(git -C "$REPO_ROOT" rev-parse --short=10 HEAD)"
TARBALL="/tmp/verso-prod-${STAMP}.tar.gz"

echo "==> 1. Building frontend production bundle"
(cd "$REPO_ROOT/frontend" && npm run build)

echo "==> 2. Archiving immutable release ${STAMP}"
git -C "$REPO_ROOT" archive --format=tar HEAD > "/tmp/verso-prod-${STAMP}.tar"
tar -C "$REPO_ROOT" -rf "/tmp/verso-prod-${STAMP}.tar" frontend/dist
gzip -f "/tmp/verso-prod-${STAMP}.tar"

echo "==> 3. Uploading ${TARBALL} to ${HOST}"
scp -o ConnectTimeout=20 -o "ProxyJump=${JUMP}" "$TARBALL" "${HOST}:/tmp/"
rm -f "$TARBALL"

echo "==> 4. Installing release, switching symlink, and running 10/10 MOSAIC gate"
ssh -o ConnectTimeout=20 -J "$JUMP" "$HOST" "
  set -euo pipefail
  REL=/srv/almagest/pgdata/verso/releases/${STAMP}
  PREV=\$(readlink -f /srv/almagest/pgdata/verso/current || true)

  sudo mkdir -p \"\$REL\"
  sudo tar -xzf /tmp/verso-prod-${STAMP}.tar.gz -C \"\$REL\"
  rm -f /tmp/verso-prod-${STAMP}.tar.gz

  cd \"\$REL\"
  sudo UV_PYTHON=/srv/almagest/pgdata/okg-rc1/python/cpython-3.12.11-linux-x86_64-gnu/bin/python3 \
    /home/ubuntu/.local/bin/uv sync --frozen --no-dev --no-install-project
  sudo chown -R verso:verso \"\$REL\"
  sudo chmod 0755 \"\$REL\"

  rollback() {
    echo '!!! Gate failed — rolling back to previous release:' \"\$PREV\"
    if [ -n \"\$PREV\" ] && [ -d \"\$PREV\" ]; then
      sudo ln -sfn \"\$PREV\" /srv/almagest/pgdata/verso/current
      sudo systemctl restart verso.service verso-mcp.service
    fi
    exit 1
  }

  sudo ln -sfn \"\$REL\" /srv/almagest/pgdata/verso/current
  sudo systemctl restart verso.service verso-mcp.service

  for i in \$(seq 1 45); do
    if curl -fsS http://127.0.0.1:4176/api/atlas/provenance/visual-search/status >/dev/null 2>&1 \
       && ss -tln | grep -q ':4217 '; then
      break
    fi
    sleep 1
  done

  curl -fsS --max-time 60 'http://127.0.0.1:4176/api/atlas/provenance/network/actors?limit=30' >/dev/null || rollback
  sudo \"\$REL/.venv/bin/python\" \"\$REL/benchmarks/mosaic/live_eval.py\" \
    --api-url http://127.0.0.1:4176 \
    --mcp-url http://127.0.0.1:4217/mcp \
    --mcp-token-file /etc/verso/mcp-token || rollback

  # Prune releases older than the 4 newest
  ls -1dt /srv/almagest/pgdata/verso/releases/* | tail -n +5 | xargs -r sudo rm -rf
  echo '==> Production release ${STAMP} live and verified (10/10 gate passed).'
"
