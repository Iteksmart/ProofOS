#!/bin/sh
# ProofOS agent installer for Linux and macOS.
#
#   curl -fsSL https://proofos.itechsmart.dev/install.sh | sudo sh -s -- --enroll-key <key>
#   curl -fsSL https://proofos.itechsmart.dev/install.sh | sudo sh -s -- --device-id <id> --token <secret>
#
# What it does: checks it can reach ProofOS, finds or installs a released Python (3.10-3.14), builds a private
# environment for the agent in /opt/proofos (so nothing else on the machine can break it, and the agent cannot
# break anything else), downloads the signed agent, enrolls, starts the background service and confirms it reports.
# Safe to run again: it repairs or upgrades an existing install. Log: /var/log/proofos-install.log
set -eu

SERVER="https://proofos.itechsmart.dev"
DEVICE_ID="" TOKEN="" ENROLL_KEY="" DEVICE_TYPE="" SERVER_KEY="" NO_SERVICE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --server) SERVER="$2"; shift 2 ;;
    --device-id) DEVICE_ID="$2"; shift 2 ;;
    --token) TOKEN="$2"; shift 2 ;;
    --enroll-key) ENROLL_KEY="$2"; shift 2 ;;
    --device-type) DEVICE_TYPE="$2"; shift 2 ;;
    --server-key) SERVER_KEY="$2"; shift 2 ;;
    --no-service) NO_SERVICE=1; shift ;;   # containers and tests: enroll and check, but do not install a service
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done
SERVER="${SERVER%/}"
ROOT=/opt/proofos
VENV="$ROOT/venv"
LOG=/var/log/proofos-install.log

say()  { printf '\033[1;32m==>\033[0m %s\n' "$*"; printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" >> "$LOG" 2>/dev/null || true; }
fail() { printf '\033[1;31mProofOS install stopped:\033[0m %s\n' "$*" >&2; printf '%s FAIL %s\n' "$(date -u +%FT%TZ)" "$*" >> "$LOG" 2>/dev/null || true; exit 1; }

[ "$(id -u)" -eq 0 ] || fail "run it with sudo (the agent installs a system service)."
[ -n "$ENROLL_KEY" ] || { [ -n "$DEVICE_ID" ] && [ -n "$TOKEN" ]; } || [ -f /etc/proofos-agent/config.json ] || \
  fail "give --enroll-key <key> (from Agents -> Deploy to many endpoints), or --device-id and --token (from the endpoint's install command)."
OS="$(uname -s)"
say "ProofOS agent installer ($OS $(uname -m))"

# 1. Can we reach ProofOS? Outbound HTTPS only; nothing needs to be opened inbound.
fetch() { if command -v curl >/dev/null 2>&1; then curl -fsSL --retry 3 --connect-timeout 15 "$1" -o "$2"; else wget -q -T 15 -t 3 "$1" -O "$2"; fi; }
command -v curl >/dev/null 2>&1 || command -v wget >/dev/null 2>&1 || fail "neither curl nor wget is installed."
mkdir -p "$ROOT"
if ! fetch "$SERVER/health" "$ROOT/.health" 2>/dev/null; then
  fail "cannot reach $SERVER over HTTPS (port 443). Allow outbound HTTPS to $(echo "$SERVER" | sed 's#https://##') in your firewall or proxy. If a proxy is required, export HTTPS_PROXY before running this."
fi
say "Server reachable"

# 2. A released Python 3.10-3.14 (never a preview), installed if missing.
good_python() {
  "$1" -c 'import sys; v = sys.version_info; sys.exit(0 if (3, 10) <= v[:2] <= (3, 14) and v.releaselevel == "final" else 1)' 2>/dev/null
}
find_python() {
  for p in python3.13 python3.12 python3.14 python3.11 python3.10 python3 /usr/local/bin/python3 /opt/homebrew/bin/python3; do
    command -v "$p" >/dev/null 2>&1 && good_python "$(command -v "$p")" && { command -v "$p"; return 0; }
  done
  return 1
}
PY="$(find_python || true)"
if [ -z "$PY" ]; then
  say "Installing Python"
  if [ "$OS" = "Darwin" ]; then
    command -v brew >/dev/null 2>&1 || fail "install Python 3.13 from https://www.python.org/downloads/macos/ (or Homebrew), then run this again."
    sudo -u "${SUDO_USER:-root}" brew install python@3.13 >>"$LOG" 2>&1 || fail "Homebrew could not install Python 3.13."
  elif command -v apt-get >/dev/null 2>&1; then
    DEBIAN_FRONTEND=noninteractive apt-get update -qq >>"$LOG" 2>&1 && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 python3-venv >>"$LOG" 2>&1 || fail "apt could not install python3."
  elif command -v dnf >/dev/null 2>&1; then
    # RHEL/Rocky/Alma 8-9 ship an older python3 but offer newer ones side by side.
    dnf install -y -q python3.12 >>"$LOG" 2>&1 || dnf install -y -q python3.11 >>"$LOG" 2>&1 || dnf install -y -q python3 >>"$LOG" 2>&1 || fail "dnf could not install Python."
  elif command -v yum >/dev/null 2>&1; then
    yum install -y -q python3.12 >>"$LOG" 2>&1 || yum install -y -q python3.11 >>"$LOG" 2>&1 || yum install -y -q python3 >>"$LOG" 2>&1 || fail "yum could not install Python."
  elif command -v apk >/dev/null 2>&1; then apk add --no-cache python3 >>"$LOG" 2>&1 || fail "apk could not install python3."
  elif command -v zypper >/dev/null 2>&1; then zypper -n install python3 >>"$LOG" 2>&1 || fail "zypper could not install python3."
  else fail "no supported package manager found; install Python 3.10 or later, then run this again."; fi
  PY="$(find_python || true)"
  [ -n "$PY" ] || fail "the installed Python is older than 3.10. Install Python 3.10-3.14 (for example from your distribution's backports), then run this again."
fi
say "Using $("$PY" -c 'import sys; print(sys.version.split()[0])') at $PY"

# 3. Private environment for the agent, so system and user packages never interfere.
if ! "$PY" -m venv --clear "$VENV" >>"$LOG" 2>&1; then
  if command -v apt-get >/dev/null 2>&1; then
    V="$("$PY" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')"
    DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "python$V-venv" python3-venv >>"$LOG" 2>&1 || true
  elif command -v apk >/dev/null 2>&1; then apk add --no-cache py3-virtualenv >>"$LOG" 2>&1 || true; fi
  "$PY" -m venv --clear "$VENV" >>"$LOG" 2>&1 || fail "could not create a Python environment (install the python3-venv package)."
fi
"$VENV/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade pip >>"$LOG" 2>&1 || true
if ! "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check httpx psutil websockets cryptography paramiko >>"$LOG" 2>&1; then
  # psutil and cryptography need a compiler only where no prebuilt wheel exists (uncommon CPUs, old musl).
  if command -v apk >/dev/null 2>&1; then apk add --no-cache gcc musl-dev linux-headers python3-dev libffi-dev openssl-dev cargo >>"$LOG" 2>&1 || true
  elif command -v apt-get >/dev/null 2>&1; then DEBIAN_FRONTEND=noninteractive apt-get install -y -qq gcc python3-dev libffi-dev >>"$LOG" 2>&1 || true
  elif command -v dnf >/dev/null 2>&1; then dnf install -y -q gcc python3-devel libffi-devel >>"$LOG" 2>&1 || true; fi
  "$VENV/bin/python" -m pip install --quiet --disable-pip-version-check httpx psutil websockets cryptography paramiko >>"$LOG" 2>&1 || fail "could not install the agent's Python packages (see $LOG)."
fi
"$VENV/bin/python" -c "import httpx, psutil, websockets, cryptography.hazmat.bindings._rust" >>"$LOG" 2>&1 || fail "the agent's packages do not load on this system (see $LOG)."
say "Agent environment ready"

# 4. The signed agent.
fetch "$SERVER/v1/agent/download" "$ROOT/proofos-agent.pyz" || fail "could not download the agent."
AGENT="$VENV/bin/python $ROOT/proofos-agent.pyz"
say "Agent $($AGENT version) downloaded"

# 5. Enroll (skipped when this machine is already enrolled and no new credentials were given).
if [ -n "$ENROLL_KEY" ] || [ -n "$TOKEN" ]; then
  set -- enroll --api "$SERVER"
  [ -n "$ENROLL_KEY" ] && set -- "$@" --enroll-key "$ENROLL_KEY"
  [ -n "$DEVICE_ID" ] && set -- "$@" --device-id "$DEVICE_ID" --token "$TOKEN"
  [ -n "$SERVER_KEY" ] && set -- "$@" --server-key "$SERVER_KEY"
  if [ -n "$DEVICE_TYPE" ]; then set -- "$@" --device-type "$DEVICE_TYPE"
  elif [ -n "$ENROLL_KEY" ] && { [ -d /etc/systemd ] && ! [ -e /usr/share/xsessions ] && ! [ -e /usr/share/wayland-sessions ]; }; then set -- "$@" --device-type server; fi
  $AGENT "$@" || fail "enrollment was refused (see the message above)."
  say "Enrolled"
fi

# 6. Background service (systemd or launchd), then confirm it reports.
if [ "$NO_SERVICE" -eq 1 ]; then
  say "Skipping the service (--no-service)"
else
  $AGENT install-service || fail "could not install the background service."
  say "Service installed and started"
fi
$AGENT status || true
say "Done. This endpoint appears in ProofOS within a minute. Log: $LOG"
