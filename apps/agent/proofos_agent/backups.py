"""Backups with restic: encrypted, deduplicated, verifiable. The server decides what and when; this runs it.

The restic binary is downloaded from its official GitHub release and checked against SHA-256 checksums pinned
here in the agent (not taken from the server), so even a compromised server cannot make an agent run a
different program. Repository credentials arrive in a signed task and are passed to restic only through its
environment; they are never written to disk or logged. Restores always go to a new folder, never over files.
"""
from __future__ import annotations

import bz2
import hashlib
import io
import json
import logging
import os
import pathlib
import platform
import random
import shutil
import socket
import subprocess
import tempfile
import time
import zipfile

import httpx

log = logging.getLogger("proofos.backups")
RESTIC_VERSION = "0.19.1"
RESTIC_SHA256 = {  # official SHA256SUMS of restic 0.19.1
    ("windows", "amd64"): ("restic_0.19.1_windows_amd64.zip", "da948ad707ed690426473aaba2046cd61f8f90f6f0e7dab6be0d5796531de67d"),
    ("linux", "amd64"): ("restic_0.19.1_linux_amd64.bz2", "f415415624dcc452f2a02b8c33641791a8c6d6d3b65bbb3543fcf9a25151585c"),
    ("linux", "arm64"): ("restic_0.19.1_linux_arm64.bz2", "a5f64aaab53d51e311fa3829124c5b703f2d14cf187d8640b6be3b2b49376465"),
    ("darwin", "amd64"): ("restic_0.19.1_darwin_amd64.bz2", "c38d579622cf602f665234c5a8c315030b6cf70656028fe6dc29a786b60e5f35"),
    ("darwin", "arm64"): ("restic_0.19.1_darwin_arm64.bz2", "7be0a144ccc377880f294204aa271d76e4b79554b42a751151d425ce6ebac143"),
}
WINDOWS = platform.system() == "Windows"


class BackupError(Exception):
    pass


def _is_admin() -> bool:
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:  # noqa: BLE001
        return False


def _platform() -> tuple[str, str]:
    system = {"Windows": "windows", "Linux": "linux", "Darwin": "darwin"}.get(platform.system(), "")
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "amd64" if machine in ("amd64", "x86_64") else machine
    return system, arch


def ensure_restic(tools_dir: pathlib.Path, transport: httpx.BaseTransport | None = None) -> pathlib.Path:
    """The verified restic binary, downloading it once."""
    key = _platform()
    if key not in RESTIC_SHA256:
        raise BackupError(f"backups are not available on {key[0]}/{key[1]}")
    name, digest = RESTIC_SHA256[key]
    exe = tools_dir / ("restic.exe" if WINDOWS else "restic")
    marker = tools_dir / "restic.version"
    if exe.exists() and marker.exists() and marker.read_text().strip() == RESTIC_VERSION:
        return exe
    url = f"https://github.com/restic/restic/releases/download/v{RESTIC_VERSION}/{name}"
    with httpx.Client(timeout=120, follow_redirects=True, transport=transport) as client:
        blob = client.get(url).raise_for_status().content
    if hashlib.sha256(blob).hexdigest() != digest:
        raise BackupError("the downloaded restic did not match its published checksum; not using it")
    if name.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            member = next(m for m in z.namelist() if m.endswith(".exe"))
            data = z.read(member)
    else:
        data = bz2.decompress(blob)
    tools_dir.mkdir(parents=True, exist_ok=True)
    tmp = exe.with_suffix(".tmp")
    tmp.write_bytes(data)
    if not WINDOWS:
        tmp.chmod(0o755)
    os.replace(tmp, exe)
    marker.write_text(RESTIC_VERSION)
    return exe


class Restic:
    def __init__(self, exe: pathlib.Path, env: dict, cache_dir: pathlib.Path):
        self.exe = str(exe)
        self.env = {**os.environ, **{k: str(v) for k, v in env.items()}, "RESTIC_CACHE_DIR": str(cache_dir)}

    def run(self, *args: str, timeout: int = 24 * 3600) -> subprocess.CompletedProcess:
        kwargs = {"creationflags": 0x08000000} if WINDOWS else {}  # CREATE_NO_WINDOW
        return subprocess.run([self.exe, *args], env=self.env, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, **kwargs)

    def ensure_repository(self) -> bool:
        """True if it had to be created."""
        probe = self.run("cat", "config", timeout=600)
        if probe.returncode == 0:
            return False
        if probe.returncode == 10 or "does not exist" in probe.stderr or "unable to open config file" in probe.stderr:
            init = self.run("init", timeout=600)
            if init.returncode != 0:
                raise BackupError(_last(init.stderr) or "could not create the backup repository")
            return True
        raise BackupError(_last(probe.stderr) or f"cannot open the backup repository (exit {probe.returncode})")


def _last(text: str) -> str:
    lines = [x for x in (text or "").strip().splitlines() if x.strip()]
    return lines[-1][:500] if lines else ""


METADATA_ONLY = ("failed to restore timestamp", "security descriptor", "extended attribute", "lchown", "chown", "ownership",
                 "set attributes", "file attributes", "xattr")


def restore_ok(proc: subprocess.CompletedProcess) -> tuple[bool, list[str]]:
    """restic restores files and then their metadata. Errors that are only about metadata (timestamps, owners,
    attributes) do not lose data: report them as warnings. Anything else is a failed restore."""
    errors = [x.strip() for x in (proc.stderr or "").splitlines() if x.strip().lower().startswith("ignoring error")]
    if proc.returncode == 0:
        return True, errors
    if errors and all(any(m in e.lower() for m in METADATA_ONLY) for e in errors):
        return True, errors
    return False, errors


def _json_lines(text: str):
    for line in (text or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                yield json.loads(line)
            except ValueError:
                continue


def do_backup(r: Restic, task: dict) -> dict:
    created = r.ensure_repository()
    host = socket.gethostname()
    args = ["backup", "--json", "--host", host, "--tag", "proofos", "--tag", f"policy-{task['policy_id']}"]
    for e in task.get("excludes") or []:
        args += ["--exclude", e]
    if WINDOWS and _is_admin():
        args.append("--use-fs-snapshot")  # VSS: consistent copies of open files (the agent runs as SYSTEM)
    paths = [p for p in task.get("paths") or [] if p]
    m365_stats = None
    if task.get("m365"):
        from . import m365
        base = pathlib.Path(r.env["RESTIC_CACHE_DIR"]).parent / "m365"
        try:
            m365_stats = m365.sync(task["m365"], base / f"policy-{task['policy_id']}", base / f"policy-{task['policy_id']}.json")
        except m365.M365Error as exc:
            raise BackupError(str(exc)) from exc
        paths = [str(base / f"policy-{task['policy_id']}")]
    if not paths:
        raise BackupError("the policy has no folders to back up")
    out = r.run(*args, *paths)
    summary = next((m for m in reversed(list(_json_lines(out.stdout))) if m.get("message_type") == "summary"), None)
    if out.returncode not in (0, 3) or summary is None:
        raise BackupError(_last(out.stderr) or f"restic backup failed (exit {out.returncode})")
    warnings = [m for m in _json_lines(out.stdout) if m.get("message_type") == "error"][:5]
    forget = r.run("forget", "--host", host, "--tag", f"policy-{task['policy_id']}", "--keep-daily", str(task.get("keep_daily", 7)),
                   "--keep-weekly", str(task.get("keep_weekly", 4)), "--keep-monthly", str(task.get("keep_monthly", 6)), "--prune")
    m_errors = (m365_stats or {}).get("errors") or []
    return {"status": "warning" if out.returncode == 3 or m_errors else "success", "snapshot_id": summary.get("snapshot_id", ""),
            "stats": {"repository_created": created, "files_new": summary.get("files_new"), "files_changed": summary.get("files_changed"),
                      "files_total": summary.get("total_files_processed"), "bytes_total": summary.get("total_bytes_processed"),
                      "bytes_added": summary.get("data_added"), "duration_s": summary.get("total_duration"),
                      "unreadable": [str(w.get("item") or w.get("error", {}).get("message", ""))[:200] for w in warnings] + m_errors,
                      **({"m365": {k: v for k, v in m365_stats.items() if k != "errors"}} if m365_stats else {}),
                      "pruned": forget.returncode == 0}}


def do_restore_test(r: Restic, task: dict, work: pathlib.Path) -> dict:
    """Restore a random sample of files from the latest snapshot and check each one's size, then check a slice of
    the repository's data. Proves the backup can actually be read back, not just that it was written."""
    snaps = json.loads(r.run("snapshots", "--json", "--host", socket.gethostname(), "--tag", f"policy-{task['policy_id']}", timeout=1800).stdout or "[]")
    if not snaps:
        raise BackupError("there is no snapshot to test yet")
    snap = max(snaps, key=lambda s: s.get("time", ""))
    listing = r.run("ls", "--json", snap["id"], timeout=3600)
    files = [n for n in _json_lines(listing.stdout) if n.get("type") == "file" and 0 < int(n.get("size") or 0) <= 50 * 1024 * 1024]
    if not files:
        raise BackupError("the latest snapshot has no files to test")
    sample = random.sample(files, min(20, len(files)))
    target = work / f"restore-test-{int(time.time())}"
    args = ["restore", snap["id"], "--target", str(target)]
    for f in sample:
        args += ["--include", f["path"]]
    out = r.run(*args, timeout=6 * 3600)
    checked, bad = 0, []
    try:
        for f in sample:
            rel = f["path"].lstrip("/")
            if WINDOWS and len(rel) > 1 and rel[1] != ":" and rel[0].isalpha() and rel[1:2] == "/":
                rel = rel[0] + "/" + rel[2:]
            p = target / rel
            if not p.exists():
                p = next(iter(target.rglob(pathlib.PurePosixPath(f["path"]).name)), p)
            if p.exists() and p.stat().st_size == int(f["size"]):
                checked += 1
            else:
                bad.append(f["path"][:200])
    finally:
        shutil.rmtree(target, ignore_errors=True)
    check = r.run("check", "--read-data-subset=1%", timeout=6 * 3600)
    restored, meta = restore_ok(out)
    ok = restored and not bad and check.returncode == 0
    return {"status": "success" if ok else "failed", "snapshot_id": snap["id"],
            "stats": {"files_sampled": len(sample), "files_verified": checked, "mismatched": bad[:20], "metadata_warnings": meta[:5],
                      "repository_check": "passed" if check.returncode == 0 else _last(check.stderr) or "failed"},
            "error": "" if ok else ("restored files did not match" if bad else _last(out.stderr) or _last(check.stderr) or "restore test failed")}


def do_restore(r: Restic, task: dict, restores_dir: pathlib.Path) -> dict:
    target = restores_dir / f"restore-{task['run_id']}"
    args = ["restore", task.get("snapshot_id") or "latest", "--target", str(target)]
    if not task.get("snapshot_id"):
        args += ["--host", socket.gethostname(), "--tag", f"policy-{task['policy_id']}"]
    for p in task.get("include") or []:
        args += ["--include", p]
    out = r.run(*args)
    restored, meta = restore_ok(out)
    if not restored:
        raise BackupError(_last(out.stderr) or f"restore failed (exit {out.returncode})")
    count = sum(1 for _ in target.rglob("*") if _.is_file()) if target.exists() else 0
    return {"status": "warning" if meta else "success", "snapshot_id": task.get("snapshot_id") or "latest",
            "stats": {"files_restored": count, "target": str(target), "metadata_warnings": meta[:5]}}


def restores_dir() -> pathlib.Path:
    """Where restored files go: a folder people can find, never over the originals."""
    if WINDOWS:
        return pathlib.Path(os.environ.get("SystemDrive", "C:") + "\\") / "ProofOS-Restores"
    return pathlib.Path("/var/lib/proofos-restores")


def run_task(task: dict, base: pathlib.Path, transport: httpx.BaseTransport | None = None) -> dict:
    started = time.time()
    try:
        exe = ensure_restic(base / "tools", transport)
        r = Restic(exe, task["env"], base / "restic-cache")
        kind = task["kind"]
        if kind == "backup":
            result = do_backup(r, task)
        elif kind == "restore_test":
            result = do_restore_test(r, task, base / "work")
        elif kind == "restore":
            result = do_restore(r, task, restores_dir())
        else:
            raise BackupError(f"unknown task {kind}")
    except (BackupError, subprocess.TimeoutExpired, httpx.HTTPError, OSError, ValueError, StopIteration) as exc:
        result = {"status": "failed", "error": str(exc)[:900] or type(exc).__name__}
    result.setdefault("stats", {})["elapsed_s"] = round(time.time() - started, 1)
    return result
