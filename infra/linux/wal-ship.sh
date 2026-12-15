#!/usr/bin/env bash
set -u
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
KEY="${PROOFOS_BACKUP_KEY:-/etc/proofos/backup-encryption.key}"
REMOTE="${PROOFOS_BACKUP_REMOTE:-b2proofos:proofos-backups-itechsmart/proofos}"
API="${PROOFOS_API:-http://localhost:8000}"
PY="${PROOFOS_PYTHON:-python3}"
[ -s "$KEY" ] || { echo "backup key missing: $KEY" >&2; exit 2; }
# Every 15 minutes. Linux version of scripts/wal_ship.ps1 (a missed nightly run is handled by the timer's Persistent=).
exec "$PY" "$REPO/scripts/pitr.py" ship --encrypt-key "$KEY" --rclone-remote "$REMOTE"
