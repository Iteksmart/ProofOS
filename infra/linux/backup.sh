#!/usr/bin/env bash
set -u
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
KEY="${PROOFOS_BACKUP_KEY:-/etc/proofos/backup-encryption.key}"
REMOTE="${PROOFOS_BACKUP_REMOTE:-b2proofos:proofos-backups-itechsmart/proofos}"
API="${PROOFOS_API:-http://localhost:8000}"
PY="${PROOFOS_PYTHON:-python3}"
[ -s "$KEY" ] || { echo "backup key missing: $KEY" >&2; exit 2; }
# Nightly: encrypted dump + ledger export, a new base backup, ship WAL; a restore drill on Sundays.
# Linux version of scripts/offsite_backup.ps1. Output goes to the journal.
code=0
"$PY" "$REPO/scripts/backup.py" --api "$API" --encrypt-key "$KEY" --rclone-remote "$REMOTE" --keep-local 7 || code=$?
"$PY" "$REPO/scripts/pitr.py" basebackup --encrypt-key "$KEY" --rclone-remote "$REMOTE" --keep-local 3 || code=$?
"$PY" "$REPO/scripts/pitr.py" ship --encrypt-key "$KEY" --rclone-remote "$REMOTE" || code=$?
if [ "$(date +%u)" = 7 ] || [ "${PROOFOS_FORCE_DRILL:-}" = 1 ]; then
  latest="$(ls -1t "$REPO"/backups/*.tar.enc 2>/dev/null | head -1)"
  if [ -n "$latest" ]; then
    "$PY" "$REPO/scripts/restore_check.py" "$latest" --key "$KEY" || { code=$?; echo "RESTORE DRILL FAILED" >&2; }
    find "$REPO/backups" -maxdepth 1 -type d -name '*-restored' -exec rm -rf {} +
  else
    echo "RESTORE DRILL FAILED: no archive to test" >&2; code=1
  fi
fi
exit "$code"
