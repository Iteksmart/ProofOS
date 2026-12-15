#!/usr/bin/env bash
# Run with sudo on the new server, after the repo is at /opt/proofos and the backup key is in /etc/proofos.
# Do NOT run on a rehearsal machine: it would upload into the live backup bucket.
set -eu
[ "$(id -u)" = 0 ] || { echo "run with sudo" >&2; exit 1; }
install -d -m 700 /etc/proofos
install -d /opt/proofos/backups
install -d -o 70 -g 70 -m 700 /opt/proofos/backups/wal-archive
for unit in proofos-backup proofos-wal-ship; do
  install -m 644 /opt/proofos/infra/linux/$unit.service /opt/proofos/infra/linux/$unit.timer /etc/systemd/system/
done
systemctl daemon-reload
systemctl enable --now proofos-backup.timer proofos-wal-ship.timer
systemctl list-timers 'proofos-*' --no-pager
