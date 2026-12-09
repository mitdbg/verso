#!/bin/sh
# One-time host bootstrap for Verso Dev (Option A side-by-side).
# Run on the host as root:
#   sudo ops/dev/install-dev.sh --data-dir /path/to/atlas-data
set -eu

DATA_DIR=""
while [ $# -gt 0 ]; do
  case "$1" in
    --data-dir) DATA_DIR="${2:?--data-dir requires a path}"; shift 2 ;;
    -h|--help)
      echo "Usage: sudo $0 --data-dir /path/to/provenance-data"
      exit 0
      ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done

[ "$(id -u)" -eq 0 ] || { echo "install-dev.sh must run as root" >&2; exit 1; }
[ -n "$DATA_DIR" ] || { echo "Provide --data-dir /path/to/provenance-data" >&2; exit 2; }

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)

if ! id verso-dev >/dev/null 2>&1; then
  useradd --system --no-create-home --shell /usr/sbin/nologin verso-dev
fi

install -d -m 0755 -o verso-dev -g verso-dev /srv/verso-dev /srv/verso-dev/releases
install -d -m 0700 -o verso-dev -g verso-dev /var/lib/verso-dev /var/lib/verso-dev/notes
install -d -m 0750 -o root -g verso-dev /etc/verso-dev

if [ ! -f /etc/verso-dev/env ]; then
  cat > /etc/verso-dev/env <<EOF
# Verso Dev environment (side-by-side on 127.0.0.1:4175)
VERSO_DATA_DIR=${DATA_DIR}
VERSO_NOTES_DIR=/var/lib/verso-dev/notes
EOF
  chown root:verso-dev /etc/verso-dev/env
  chmod 0640 /etc/verso-dev/env
fi

install -m 0644 "$SCRIPT_DIR/verso-dev.service" /etc/systemd/system/verso-dev.service
systemctl daemon-reload
systemctl enable verso-dev.service

echo "Installed verso-dev.service (data dir: ${DATA_DIR})."
echo "Deploy a release from your workstation with: VERSO_DEV_SSH='ssh <host>' ops/dev/deploy-dev.sh --ref dev"
