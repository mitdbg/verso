#!/usr/bin/env bash
# Nightly & weekly PostgreSQL backup script for Verso production.
# - Nightly: logical dump of verso_app (user accounts, OAuth links, sessions,
#   workspaces, shared Investigation Briefs, Ask history, link/finding/OCR triage reviews).
# - Weekly (Sundays or --full): compressed dump of verso_app + verso_serve
#   to /srv/almagest/raw/verso-backups/.
# Uses the PostgreSQL 17 container's pg_dump/pg_restore when host pg_dump is older.
# Retains 14 daily backups and 4 weekly backups.
set -euo pipefail

BACKUP_ROOT="${VERSO_BACKUP_DIR:-/srv/almagest/raw/verso-backups}"
ENV_FILE="${VERSO_ENV_FILE:-/etc/verso/env}"
PG_CONTAINER="${VERSO_PG_CONTAINER:-almagest-pg}"
DAILY_KEEP="${VERSO_BACKUP_DAILY_KEEP:-14}"
WEEKLY_KEEP="${VERSO_BACKUP_WEEKLY_KEEP:-4}"
FULL_MODE="${1:-}"

if [[ ! -r "$ENV_FILE" ]]; then
  echo "ERROR: cannot read $ENV_FILE" >&2
  exit 1
fi

set -a
# shellcheck disable=SC1090
source "$ENV_FILE"
set +a

if [[ -z "${VERSO_PG_DSN:-}" ]]; then
  echo "ERROR: VERSO_PG_DSN is not set in $ENV_FILE" >&2
  exit 1
fi

# Parse DSN inside container (inside Docker network, Postgres listens on localhost:5432)
INNER_DSN="$(python3 - <<'PY'
import os, urllib.parse
u = urllib.parse.urlsplit(os.environ["VERSO_PG_DSN"])
auth = ""
if u.username:
    auth = urllib.parse.quote(u.username, safe="")
    if u.password:
        auth += ":" + urllib.parse.quote(u.password, safe="")
    auth += "@"
print(f"postgresql://{auth}127.0.0.1:5432{u.path}")
PY
)"

run_pg_dump() {
  if docker ps --format '{{.Names}}' | grep -qx "$PG_CONTAINER"; then
    docker exec -i -e PG_DSN="$INNER_DSN" "$PG_CONTAINER" bash -c 'exec pg_dump "$@" "$PG_DSN"' -- "$@"
  else
    pg_dump "$@" "$VERSO_PG_DSN"
  fi
}

verify_dump() {
  local dump_file="$1"
  if docker ps --format '{{.Names}}' | grep -qx "$PG_CONTAINER"; then
    docker exec -i "$PG_CONTAINER" pg_restore --list < "$dump_file" > /dev/null
  else
    pg_restore --list "$dump_file" > /dev/null
  fi
}

umask 077
mkdir -p "$BACKUP_ROOT/daily" "$BACKUP_ROOT/weekly"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
DOW="$(date -u +%u)" # 7 = Sunday

APP_DUMP="$BACKUP_ROOT/daily/verso_app_${STAMP}.dump"
run_pg_dump --format=custom --compress=6 --schema=verso_app --no-owner --no-privileges > "${APP_DUMP}.tmp"
mv -f "${APP_DUMP}.tmp" "$APP_DUMP"
echo "Wrote daily verso_app backup: $APP_DUMP ($(du -h "$APP_DUMP" | cut -f1))"

find "$BACKUP_ROOT/daily" -maxdepth 1 -type f -name 'verso_app_*.dump' -mtime +"$DAILY_KEEP" -delete

if [[ "$DOW" == "7" || "$FULL_MODE" == "--full" ]]; then
  WEEKLY_DUMP="$BACKUP_ROOT/weekly/verso_full_${STAMP}.dump"
  run_pg_dump --format=custom --compress=6 --schema=verso_app --schema=verso_serve \
    --no-owner --no-privileges > "${WEEKLY_DUMP}.tmp"
  mv -f "${WEEKLY_DUMP}.tmp" "$WEEKLY_DUMP"
  echo "Wrote weekly verso_app+verso_serve backup: $WEEKLY_DUMP ($(du -h "$WEEKLY_DUMP" | cut -f1))"
  mapfile -t old_weekly < <(ls -1t "$BACKUP_ROOT/weekly"/verso_full_*.dump 2>/dev/null | tail -n +"$((WEEKLY_KEEP + 1))")
  if (( ${#old_weekly[@]} > 0 )); then
    rm -f "${old_weekly[@]}"
  fi
fi

verify_dump "$APP_DUMP"
echo "Verified backup integrity via pg_restore --list: $APP_DUMP"
