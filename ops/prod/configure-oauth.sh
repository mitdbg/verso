#!/usr/bin/env bash
# Configure 1-click OAuth 2.0 providers (Google, GitHub, ORCID) on OpenStack Verso.
#
# Usage (pass any subset of providers via env vars):
#   VERSO_PUBLIC_ORIGIN=https://verso.128-52-138-205.sslip.io \
#   VERSO_OAUTH_GITHUB_CLIENT_ID=... VERSO_OAUTH_GITHUB_CLIENT_SECRET=... \
#   VERSO_OAUTH_GOOGLE_CLIENT_ID=... VERSO_OAUTH_GOOGLE_CLIENT_SECRET=... \
#   VERSO_OAUTH_ORCID_CLIENT_ID=...  VERSO_OAUTH_ORCID_CLIENT_SECRET=... \
#   sudo bash ops/prod/configure-oauth.sh
#
# Use --check to inspect which providers are active without printing any secrets.
set -euo pipefail

ENV_FILES=(/etc/verso/env)
if [[ -f /etc/verso-dev/env ]]; then
  ENV_FILES+=(/etc/verso-dev/env)
fi

if [[ "${1:-}" == "--check" ]]; then
  for f in "${ENV_FILES[@]}"; do
    echo "=== $f ==="
    if [[ -f "$f" ]]; then
      grep -E '^(VERSO_PUBLIC_ORIGIN|VERSO_AUTH_REQUIRED_FOR_AI|VERSO_OAUTH_)' "$f" | sed 's/=.*/=<SET>/' || echo "(no OAuth keys set)"
    fi
  done
  echo "=== Live /api/auth/me (prod :4176) ==="
  curl -fsS http://127.0.0.1:4176/api/auth/me | python3 -m json.tool
  exit 0
fi

upsert_key() {
  local file="$1"
  local key="$2"
  local val="$3"
  [[ -z "$val" ]] && return 0
  if grep -q "^${key}=" "$file"; then
    python3 - "$file" "$key" "$val" << 'PY'
import sys
path, key, val = sys.argv[1], sys.argv[2], sys.argv[3]
lines = open(path, encoding="utf-8").read().splitlines()
out = [f"{key}={val}" if ln.startswith(f"{key}=") else ln for ln in lines]
open(path, "w", encoding="utf-8").write("\n".join(out) + "\n")
PY
  else
    printf '%s=%s\n' "$key" "$val" >> "$file"
  fi
}

KEYS=(
  VERSO_PUBLIC_ORIGIN
  VERSO_OAUTH_GOOGLE_CLIENT_ID
  VERSO_OAUTH_GOOGLE_CLIENT_SECRET
  VERSO_OAUTH_GITHUB_CLIENT_ID
  VERSO_OAUTH_GITHUB_CLIENT_SECRET
  VERSO_OAUTH_ORCID_CLIENT_ID
  VERSO_OAUTH_ORCID_CLIENT_SECRET
)

updated=0
for k in "${KEYS[@]}"; do
  v="${!k:-}"
  if [[ -n "$v" ]]; then
    for f in "${ENV_FILES[@]}"; do
      upsert_key "$f" "$k" "$v"
    done
    updated=$((updated + 1))
  fi
done

if [[ "$updated" -eq 0 ]]; then
  echo "No VERSO_OAUTH_* or VERSO_PUBLIC_ORIGIN variables supplied in environment."
  echo "Callback URLs to register with each provider (for https://verso.128-52-138-205.sslip.io):"
  echo "  GitHub: https://verso.128-52-138-205.sslip.io/api/auth/oauth/github/callback"
  echo "  Google: https://verso.128-52-138-205.sslip.io/api/auth/oauth/google/callback"
  echo "  ORCID:  https://verso.128-52-138-205.sslip.io/api/auth/oauth/orcid/callback"
  exit 1
fi

echo "Updated $updated OAuth setting(s). Restarting verso services..."
systemctl restart verso.service
if systemctl list-unit-files verso-dev.service >/dev/null 2>&1; then
  systemctl restart verso-dev.service || true
fi
sleep 2
curl -fsS http://127.0.0.1:4176/api/auth/me | python3 -m json.tool
