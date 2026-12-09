#!/bin/sh
# Deploy a git ref of Verso to the side-by-side dev instance on a remote host.
#
#   VERSO_DEV_SSH="ssh <your-host>" ops/dev/deploy-dev.sh [--ref dev] [--local-build]
#
# Ships a git bundle of the requested ref, builds Python venv + frontend in a new
# timestamped release under /srv/verso-dev/releases/, flips /srv/verso-dev/current,
# restarts verso-dev.service, and health-checks http://127.0.0.1:4175/api/atlas/config.
# Rolls back automatically if the health check fails.
set -eu

REF="HEAD"
LOCAL_BUILD=0
KEEP_RELEASES=4

while [ $# -gt 0 ]; do
  case "$1" in
    --ref) REF="${2:?--ref needs a git ref}"; shift 2 ;;
    --local-build) LOCAL_BUILD=1; shift ;;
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
  echo "deploy-dev: building frontend locally..."
  if command -v pnpm >/dev/null 2>&1; then
    (cd frontend && pnpm install --frozen-lockfile && pnpm run build)
  else
    (cd frontend && npm ci && npm run build)
  fi
  [ -s frontend/dist/index.html ] || { echo "deploy-dev: frontend/dist/index.html missing" >&2; exit 1; }
  COPYFILE_DISABLE=1 tar --no-xattrs -cz -C frontend/dist -f "$STAGE/dist.tar.gz" .
fi

echo "deploy-dev: shipping ${RELEASE_ID} ($(du -sh "$STAGE" | cut -f1))..."
COPYFILE_DISABLE=1 tar --no-xattrs -c -C "$STAGE" . | $VERSO_DEV_SSH "sudo sh -eu -s '${RELEASE_ID}' '${KEEP_RELEASES}'" <<'REMOTE'
RELEASE_ID="$1"
KEEP_RELEASES="$2"
ROOT="/srv/verso-dev"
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

echo "remote: syncing Python runtime..."
(cd "$REL" && uv sync --frozen --no-dev)
chown -R verso-dev:verso-dev "$REL"

ln -sfn "$REL" "${ROOT}/current"
systemctl restart verso-dev.service

echo "remote: health-checking http://127.0.0.1:4175/api/atlas/config ..."
OK=0
for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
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

# Prune older releases beyond KEEP_RELEASES
ls -1dt "${ROOT}/releases/"* 2>/dev/null | tail -n +$((KEEP_RELEASES + 1)) | xargs -r rm -rf --
echo "remote: verso-dev ${RELEASE_ID} is live and healthy on 127.0.0.1:4175"
REMOTE
