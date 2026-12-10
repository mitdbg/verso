#!/bin/sh
# Deploy a git ref of Verso to the side-by-side dev instance on a remote host.
#
#   VERSO_DEV_SSH="ssh <your-host>" ops/dev/deploy-dev.sh [--ref dev] [--local-build] [--skip-build]
#
# Ships a git archive of the requested ref, builds Python venv + frontend in a new
# timestamped release under /srv/verso-dev/releases/, flips /srv/verso-dev/current,
# restarts verso-dev.service, and health-checks http://127.0.0.1:4175/api/atlas/config.
# Rolls back automatically if the health check fails.
set -eu

REF="HEAD"
LOCAL_BUILD=0
SKIP_BUILD=0
KEEP_RELEASES=4

while [ $# -gt 0 ]; do
  case "$1" in
    --ref) REF="${2:?--ref needs a git ref}"; shift 2 ;;
    --local-build) LOCAL_BUILD=1; shift ;;
    --skip-build) LOCAL_BUILD=1; SKIP_BUILD=1; shift ;;
    -h|--help)
      sed -n '2,10p' "$0"
      exit 0
      ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

: "${VERSO_DEV_SSH:?set VERSO_DEV_SSH to the ssh command for the host, e.g. \"ssh my-host\"}"

TOP=$(git rev-parse --show-toplevel)
cd "$TOP"
COMMIT=$(git rev-parse --verify "${REF}^{commit}")
SHORT=$(printf '%s' "$COMMIT" | cut -c1-10)
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
RELEASE_ID="${STAMP}-${SHORT}"

STAGE=$(mktemp -d)
trap 'rm -rf "$STAGE"' EXIT

git archive --format=tar.gz --output="$STAGE/source.tar.gz" "$COMMIT"
printf '%s\n' "$COMMIT" > "$STAGE/COMMIT"

if [ "$LOCAL_BUILD" = 1 ]; then
  if [ "$SKIP_BUILD" = 0 ]; then
    echo "deploy-dev: building frontend locally..."
    if command -v pnpm >/dev/null 2>&1; then
      (cd frontend && pnpm install --frozen-lockfile && pnpm run build)
    else
      (cd frontend && npm ci && npm run build)
    fi
  fi
  [ -s frontend/dist/index.html ] || { echo "deploy-dev: frontend/dist/index.html missing" >&2; exit 1; }
  COPYFILE_DISABLE=1 tar --no-xattrs -cz -C frontend/dist -f "$STAGE/dist.tar.gz" .
fi

REMOTE_CMD='
set -eu
RELEASE_ID="$1"
KEEP_RELEASES="$2"
ROOT=$(readlink -f /srv/verso-dev 2>/dev/null || echo "/srv/verso-dev")
REL="${ROOT}/releases/${RELEASE_ID}"
PREV=""
if [ -L "${ROOT}/current" ]; then
  PREV=$(readlink -f "${ROOT}/current")
fi

mkdir -p "$REL"
tar -x -C "$REL"
tar -xzf "$REL/source.tar.gz" -C "$REL"
rm -f "$REL/source.tar.gz"

if [ -f "$REL/dist.tar.gz" ]; then
  mkdir -p "$REL/frontend/dist"
  tar -xzf "$REL/dist.tar.gz" -C "$REL/frontend/dist"
  rm -f "$REL/dist.tar.gz"
else
  echo "remote: building frontend..."
  if command -v pnpm >/dev/null 2>&1; then
    (cd "$REL/frontend" && pnpm install --frozen-lockfile && pnpm run build)
  else
    (cd "$REL/frontend" && npm ci && npm run build)
  fi
fi

UV_BIN=$(command -v uv 2>/dev/null || echo "/home/ubuntu/.local/bin/uv")
[ -x "$UV_BIN" ] || { echo "remote: uv not found" >&2; exit 1; }

SHARED_PY=""
for cand in /srv/*/pgdata/*/python/*/bin/python3.12 /usr/bin/python3.12 /usr/bin/python3; do
  if [ -x "$cand" ]; then
    SHARED_PY="$cand"
    break
  fi
done

echo "remote: syncing Python runtime (python=${SHARED_PY:-auto})..."
if [ -n "$SHARED_PY" ]; then
  (cd "$REL" && UV_PYTHON="$SHARED_PY" UV_PYTHON_PREFERENCE=only-system "$UV_BIN" sync --frozen --no-dev)
else
  (cd "$REL" && "$UV_BIN" sync --frozen --no-dev)
fi

if [ -d "${ROOT}/akmon/.git" ]; then
  rm -rf "$REL/akmon"
  ln -sfn "${ROOT}/akmon" "$REL/akmon"
  if [ -d "${ROOT}/provenance-venv" ]; then
    ln -sfn "${ROOT}/provenance-venv" "$REL/deployment/provenance/.venv"
  fi
fi

chown -R verso-dev:verso-dev "$REL"

ln -sfn "$REL" "${ROOT}/current"
systemctl restart verso-dev.service
systemctl try-restart verso-dev-mcp.service || true

echo "remote: health-checking http://127.0.0.1:4175/api/atlas/config ..."
OK=0
for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20; do
  if curl -fsS http://127.0.0.1:4175/api/atlas/config >/dev/null 2>&1; then
    OK=1
    break
  fi
  sleep 2
done

if [ "$OK" != 1 ]; then
  echo "remote: health check failed; rolling back!" >&2
  if [ -n "$PREV" ] && [ -d "$PREV" ]; then
    ln -sfn "$PREV" "${ROOT}/current"
    systemctl restart verso-dev.service || true
  fi
  journalctl -u verso-dev.service -n 40 --no-pager >&2 || true
  exit 1
fi

ls -1dt "${ROOT}/releases/"* 2>/dev/null | tail -n +$((KEEP_RELEASES + 1)) | xargs -r rm -rf --
echo "remote: verso-dev ${RELEASE_ID} is live and healthy on 127.0.0.1:4175"
'

echo "deploy-dev: shipping ${RELEASE_ID} ($(du -sh "$STAGE" | cut -f1))..."
COPYFILE_DISABLE=1 tar --no-xattrs -c -C "$STAGE" . | $VERSO_DEV_SSH "sudo sh -c $(printf "'%s'" "$(printf '%s' "$REMOTE_CMD" | sed "s/'/'\\\\''/g")") -- '${RELEASE_ID}' '${KEEP_RELEASES}'"
