#!/usr/bin/env bash
# Runs backup.sh and wal-ship.sh against a THROWAWAY Postgres loaded from a local dump. Never touches the live database
# or Backblaze: "uploads" go to a folder. Works in bash on Linux or Git Bash with Docker Desktop.
# Usage: bash infra/linux/test-jobs.sh <proofos.dump> <api-url>      (set TMPDIR to a drive with room)
set -u
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DUMP="$1"; API="$2"; C="proofos-prep-pg-$$"
T="$(mktemp -d)"; H="$(cd "$T" && (pwd -W 2>/dev/null || pwd))"   # H: the same folder as Docker and Python see it
trap 'docker rm -f "$C" >/dev/null 2>&1; rm -rf "$T"' EXIT
mkdir -p "$T/scripts" "$T/infra/linux" "$T/remote" "$T/backups/wal-archive"
cp "$REPO"/scripts/{backup,pitr,restore_check}.py "$T/scripts/"
cp "$REPO"/infra/linux/{backup,wal-ship}.sh "$T/infra/linux/"
PY="${PROOFOS_PYTHON:-$(python3 -c "" >/dev/null 2>&1 && echo python3 || echo python)}"
"$PY" -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())" > "$T/key"
MSYS_NO_PATHCONV=1 docker run -d --name "$C" -e POSTGRES_USER=proofos -e POSTGRES_PASSWORD=throwaway -e POSTGRES_DB=proofos \
  -v "$H/backups/wal-archive:/wal-archive" postgres:15-alpine -c wal_level=replica -c archive_mode=on \
  -c "archive_command=test ! -f /wal-archive/%f && cp %p /wal-archive/%f" >/dev/null || exit 1
sleep 8; until docker exec "$C" pg_isready -U proofos -d proofos >/dev/null 2>&1; do sleep 1; done
docker cp "$H/../$(basename "$T")/key" "$C:/tmp/probe" >/dev/null && MSYS_NO_PATHCONV=1 docker exec -i "$C" sh -c 'cat > /tmp/seed.dump' < "$DUMP"
MSYS_NO_PATHCONV=1 docker exec "$C" pg_restore -U proofos -d proofos --no-owner /tmp/seed.dump || exit 1
export PROOFOS_PG_CONTAINER="$C" PROOFOS_BACKUP_KEY="$H/key" PROOFOS_BACKUP_REMOTE="$H/remote" PROOFOS_API="$API" PROOFOS_PYTHON="$PY" PROOFOS_FORCE_DRILL=1
start=$(date +%s); bash "$T/infra/linux/backup.sh"; n=$?; echo "NIGHTLY exit $n in $(( $(date +%s) - start ))s"
MSYS_NO_PATHCONV=1 docker exec "$C" psql -U proofos -d proofos -Atc "select pg_switch_wal()" >/dev/null; sleep 3
bash "$T/infra/linux/wal-ship.sh"; w=$?; echo "WAL exit $w"
start=$(date +%s); "$PY" "$H/scripts/pitr.py" drill --api "$API"; p=$?; echo "PITR exit $p in $(( $(date +%s) - start ))s"
echo "files at the stand-in remote: $(find "$T/remote" -type f | wc -l)"
exit $(( n || w || p ))
