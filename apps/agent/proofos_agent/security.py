"""Endpoint security telemetry: facts about what is running, listening, connecting and changing on this machine.

The agent reports facts only; judgement (rules, Nemotron, containment) happens on the server. Everything sent is
bounded and redacted: command lines have credentials masked, files are reported as hashes (never contents), and only
changes since the last look are sent. Detailed capture (command lines for every process start) is off unless the
server's signed policy turns it on for this workspace.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import pathlib
import re
import subprocess
import sys
import time

log = logging.getLogger("proofos.security")
IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"
MAX_EVENTS = 200          # per batch
MAX_SEEN = 20000          # remembered executables / destinations (bounded)
FAILED_LOGIN_BURST = 5    # failures inside one look-back window
# Programs whose new internet connections are worth reporting (anything else, like a browser, connects to new places all day).
WATCHED_PROCS = {"powershell.exe", "pwsh.exe", "cmd.exe", "wscript.exe", "cscript.exe", "mshta.exe", "rundll32.exe", "regsvr32.exe", "certutil.exe", "bitsadmin.exe",
                 "wmic.exe", "msiexec.exe", "installutil.exe", "bash", "sh", "zsh", "python", "python3", "curl", "wget", "nc", "ncat", "ssh", "perl", "ruby", "php"}
RISKY_DIRS = re.compile(r"(\\temp\\|\\tmp\\|/tmp/|/var/tmp/|/dev/shm/|\\downloads\\|/downloads/|\\appdata\\local\\temp|\\users\\public\\|\\programdata\\[^\\]+\.exe)", re.I)
SECRET_PATTERNS = [
    (re.compile(r"(?i)(--?(?:password|passwd|pwd|pass|secret|token|apikey|api-key|key|auth|credential)s?[=\s:]+)(\"[^\"]*\"|'[^']*'|\S+)"), r"\1[redacted]"),
    (re.compile(r"(?i)((?:password|passwd|pwd|secret|token|apikey|api_key|access_key|secret_key)\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|\S+)"), r"\1[redacted]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{12,}"), r"\1[redacted]"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "[redacted-aws-key]"),
    (re.compile(r"\b(?:ghp|gho|ghs|github_pat)_[A-Za-z0-9_]{20,}\b"), "[redacted-token]"),
    (re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\b"), "[redacted-jwt]"),
    (re.compile(r"(?i)(://[^/\s:@]+:)([^@\s/]+)(@)"), r"\1[redacted]\3"),
    (re.compile(r"(?i)(net\s+user\s+\S+\s+)(\S+)"), r"\1[redacted]"),
    (re.compile(r"(?i)(\s(?:-u|--user|/user:)\s*[^\s:]+:)(\S+)"), r"\1[redacted]"),   # curl -u name:password
    (re.compile(r"(?i)(sshpass\s+-p\s*)(\S+)"), r"\1[redacted]"),
]
DB_TOOLS = re.compile(r"(?i)\b(mysql|mysqldump|mariadb|mongosh?|redis-cli|sqlcmd|pg_dump|psql)\b")


def redact(text: str, limit: int = 400) -> str:
    """Mask credentials in a command line or similar text before it leaves the machine."""
    out = text or ""
    for pat, repl in SECRET_PATTERNS:
        out = pat.sub(repl, out)
    if DB_TOOLS.search(out):  # mysql -pSecret and similar: the password is glued to the flag
        out = re.sub(r"(\s-p)(?!assword)(\S{3,})", r"\1[redacted]", out)
    return out[:limit]


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def event(kind: str, summary: str, **data) -> dict:
    return {"ts": _now(), "kind": kind, "summary": summary[:300], "data": data}


def is_private(ip: str) -> bool:
    import ipaddress

    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_private or a.is_loopback or a.is_link_local


# ------------------------------------------------------------------ snapshots (the only parts that touch the OS)
def snapshot_processes() -> list[dict]:
    import psutil

    out = []
    for p in psutil.process_iter(["pid", "ppid", "name", "exe", "cmdline", "username", "create_time"]):
        i = p.info
        out.append({"pid": i["pid"], "ppid": i["ppid"], "name": i["name"] or "", "exe": i["exe"] or "", "cmdline": " ".join(i["cmdline"] or []),
                    "user": i["username"] or "", "started": i["create_time"] or 0})
    return out


def snapshot_connections() -> tuple[list[dict], list[dict]]:
    """(listeners, outbound connections) with the owning process."""
    import psutil

    names = {}
    try:
        conns = psutil.net_connections(kind="inet")
    except (psutil.AccessDenied, PermissionError):
        return [], []
    for p in psutil.process_iter(["pid", "name", "exe"]):
        names[p.info["pid"]] = (p.info["name"] or "", p.info["exe"] or "")
    listeners, outbound = [], []
    for c in conns:
        name, exe = names.get(c.pid, ("", ""))
        if c.status == psutil.CONN_LISTEN and c.laddr:
            listeners.append({"port": c.laddr.port, "addr": c.laddr.ip, "proc": name, "exe": exe, "pid": c.pid})
        elif c.status == psutil.CONN_ESTABLISHED and c.raddr:
            outbound.append({"rip": c.raddr.ip, "rport": c.raddr.port, "proc": name, "exe": exe, "pid": c.pid})
    return listeners, outbound


def _run(cmd: list[str], timeout: int = 20) -> str:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace").stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def snapshot_admins() -> list[str]:
    if IS_WIN:
        out = _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", "Get-LocalGroupMember -Group Administrators | ForEach-Object { $_.Name }"])
        return sorted({ln.strip() for ln in out.splitlines() if ln.strip()})
    out = _run(["getent", "group", "sudo"]) + _run(["getent", "group", "wheel"]) + _run(["getent", "group", "admin"])
    users = set()
    for ln in out.splitlines():
        parts = ln.split(":")
        if len(parts) >= 4:
            users.update(u for u in parts[3].split(",") if u)
    return sorted(users)


def default_watch_paths() -> list[str]:
    if IS_WIN:
        pd, win = os.environ.get("ProgramData", r"C:\ProgramData"), os.environ.get("SystemRoot", r"C:\Windows")
        return [win + r"\System32\drivers\etc\hosts", pd + r"\Microsoft\Windows\Start Menu\Programs\StartUp", win + r"\System32\Tasks",
                win + r"\System32\GroupPolicy\Machine\Scripts"]
    if IS_MAC:
        return ["/etc/hosts", "/etc/sudoers", "/Library/LaunchDaemons", "/Library/LaunchAgents", "/etc/ssh/sshd_config"]
    return ["/etc/passwd", "/etc/shadow", "/etc/sudoers", "/etc/sudoers.d", "/etc/ssh/sshd_config", "/root/.ssh/authorized_keys", "/etc/crontab",
            "/etc/cron.d", "/etc/hosts", "/etc/ld.so.preload", "/etc/systemd/system"]


def hash_path(path: str) -> str:
    """SHA-256 of a file, or of a folder's listing (names, sizes, times). Contents of folders and secrets are never read out."""
    p = pathlib.Path(path)
    try:
        if p.is_file():
            h = hashlib.sha256()
            with p.open("rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    h.update(chunk)
            return h.hexdigest()
        if p.is_dir():
            rows = []
            for child in sorted(p.iterdir())[:2000]:
                try:
                    st = child.stat()
                    rows.append(f"{child.name}|{st.st_size}|{int(st.st_mtime)}")
                except OSError:
                    continue
            return hashlib.sha256("\n".join(rows).encode()).hexdigest()
    except OSError:
        return "unreadable"
    return "missing"


def snapshot_failed_logins(window_s: int) -> list[dict]:
    """Failed sign-ins in the last window: [{user, source}]."""
    out = []
    if IS_WIN:
        ps = ("$s=(Get-Date).AddSeconds(-%d); Get-WinEvent -FilterHashtable @{LogName='Security';Id=4625;StartTime=$s} -MaxEvents 300 -ErrorAction SilentlyContinue | "
              "ForEach-Object { $x=[xml]$_.ToXml(); $d=@{}; $x.Event.EventData.Data | %% { $d[$_.Name]=$_.'#text' }; \"$($d.TargetUserName)|$($d.IpAddress)\" }" % window_s)
        for ln in _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], 30).splitlines():
            u, _, ip = ln.partition("|")
            if u:
                out.append({"user": u, "source": ip or "local"})
        return out
    text = _run(["journalctl", "-q", "--no-pager", "--since", f"{window_s} seconds ago", "-u", "ssh", "-u", "sshd"], 20)
    for ln in text.splitlines():
        m = re.search(r"Failed (?:password|publickey) for (?:invalid user )?(\S+) from (\S+)", ln)
        if m:
            out.append({"user": m.group(1), "source": m.group(2)})
    return out


# ------------------------------------------------------------------ analysis (pure: tested without touching the OS)
class State:
    """What this machine looked like last time. Persisted between runs so only changes are reported."""

    def __init__(self, path: pathlib.Path | None = None):
        self.path = path
        self.data = {"exes": [], "dests": [], "listeners": [], "admins": None, "files": {}, "clean_stop": True, "agent_hash": "", "learned_at": 0}
        if path and path.exists():
            try:
                self.data.update(json.loads(path.read_text()))
            except (OSError, ValueError):
                pass

    def save(self) -> None:
        if self.path:
            for k in ("exes", "dests"):
                self.data[k] = self.data[k][-MAX_SEEN:]
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.data))
            tmp.replace(self.path)


def analyze(state: State, procs: list[dict], listeners: list[dict], outbound: list[dict], admins: list[str], files: dict[str, str],
            failed: list[dict], *, detail: bool, learning: bool) -> list[dict]:
    """Turn snapshots into events (only what is new). `learning` records the baseline quietly on a first run."""
    ev: list[dict] = []
    d = state.data
    seen_exes, seen_dests, seen_listen = set(d["exes"]), set(d["dests"]), set(d["listeners"])
    by_pid = {p["pid"]: p for p in procs}
    for p in procs:
        key = (p["exe"] or p["name"]).lower()
        if not key:
            continue
        new = key not in seen_exes
        risky = bool(RISKY_DIRS.search(p["exe"] or ""))
        if new:
            seen_exes.add(key)
        if (new or (risky and detail)) and not learning:
            parent = by_pid.get(p["ppid"], {})
            data = {"name": p["name"], "exe": p["exe"], "user": p["user"], "parent": parent.get("name", ""), "parent_exe": parent.get("exe", ""),
                    "risky_location": risky, "first_time_seen": new, "pid": p["pid"], "started": round(p["started"])}
            if detail:
                data["cmdline"] = redact(p["cmdline"])
            ev.append(event("process_start", f"{p['name']} started" + (" from a risky location" if risky else "") + (" (first time on this machine)" if new else ""), **data))
    for l in listeners:
        key = f"{l['port']}|{(l['exe'] or l['proc']).lower()}"
        if key not in seen_listen:
            seen_listen.add(key)
            if not learning and l["addr"] not in ("127.0.0.1", "::1"):  # loopback-only ports cannot be reached from the network
                ev.append(event("new_listener", f"{l['proc'] or 'a process'} started listening on port {l['port']}", port=l["port"], addr=l["addr"], proc=l["proc"], exe=l["exe"],
                                exposed=l["addr"] in ("0.0.0.0", "::")))
    for c in outbound:
        key = f"{(c['exe'] or c['proc']).lower()}|{c['rip']}|{c['rport']}"
        if key not in seen_dests:
            seen_dests.add(key)
            risky_exe = bool(RISKY_DIRS.search(c["exe"] or ""))
            if not learning and not is_private(c["rip"]) and (risky_exe or (c["proc"] or "").lower() in WATCHED_PROCS):
                ev.append(event("new_destination", f"{c['proc'] or 'a process'} connected to {c['rip']}:{c['rport']} for the first time", proc=c["proc"], exe=c["exe"],
                                rip=c["rip"], rport=c["rport"], risky_location=risky_exe))
    if d["admins"] is not None and admins and not learning:
        added, removed = sorted(set(admins) - set(d["admins"])), sorted(set(d["admins"]) - set(admins))
        if added:
            ev.append(event("admin_added", "New local administrator(s): " + ", ".join(added), added=added))
        if removed:
            ev.append(event("admin_removed", "Administrator(s) removed: " + ", ".join(removed), removed=removed))
    if admins:
        d["admins"] = admins
    for path, digest in files.items():
        old = d["files"].get(path)
        if old is not None and old != digest and not learning:
            ev.append(event("file_changed", f"Watched path changed: {path}", path=path, was=old[:16], now=digest[:16], missing=digest == "missing"))
        d["files"][path] = digest
    if len(failed) >= FAILED_LOGIN_BURST and not learning:
        srcs: dict[str, int] = {}
        users: dict[str, int] = {}
        for f in failed:
            srcs[f["source"]] = srcs.get(f["source"], 0) + 1
            users[f["user"]] = users.get(f["user"], 0) + 1
        top = sorted(srcs.items(), key=lambda x: -x[1])[:5]
        ev.append(event("failed_logins", f"{len(failed)} failed sign-ins in the last few minutes", count=len(failed), sources=dict(top),
                        users=dict(sorted(users.items(), key=lambda x: -x[1])[:5])))
    d["exes"], d["dests"], d["listeners"] = sorted(seen_exes)[-MAX_SEEN:], sorted(seen_dests)[-MAX_SEEN:], sorted(seen_listen)[-MAX_SEEN:]
    return ev[:MAX_EVENTS]


class Collector:
    """Runs a look every interval and returns the new events. Heavy parts run off the agent's main loop."""

    LEARN_SECONDS = 600   # first ten minutes after install only record what is normal here

    def __init__(self, state_dir: pathlib.Path, agent_files: list[str] | None = None):
        state_dir.mkdir(parents=True, exist_ok=True)
        self.state = State(state_dir / "security-state.json")
        self.agent_files = agent_files or []
        if not self.state.data["learned_at"]:
            self.state.data["learned_at"] = time.time()
        self.boot_events: list[dict] = []
        if not self.state.data.get("clean_stop", True):
            self.boot_events.append(event("agent_unclean_restart", "The ProofOS agent restarted without a clean stop (crash, kill or power loss)."))
        self.state.data["clean_stop"] = False
        digest = "|".join(hash_path(f) for f in self.agent_files)
        if self.state.data["agent_hash"] and self.state.data["agent_hash"] != digest:
            self.boot_events.append(event("agent_files_changed", "The agent's program or configuration files changed since the last start.", files=self.agent_files))
        self.state.data["agent_hash"] = digest
        self.state.save()

    def stop(self) -> None:
        self.state.data["clean_stop"] = True
        self.state.save()

    def look(self, policy: dict) -> list[dict]:
        watch = list(dict.fromkeys(default_watch_paths() + [p for p in policy.get("watch_paths", []) if isinstance(p, str)][:50]))
        listeners, outbound = snapshot_connections()
        files = {p: hash_path(p) for p in watch}
        learning = time.time() - self.state.data["learned_at"] < self.LEARN_SECONDS
        events = analyze(self.state, snapshot_processes(), listeners, outbound, snapshot_admins(), files,
                         snapshot_failed_logins(300) if policy.get("logins", True) else [], detail=bool(policy.get("detail")), learning=learning)
        events = self.boot_events + events
        self.boot_events = []
        self.state.save()
        return events[:MAX_EVENTS]
