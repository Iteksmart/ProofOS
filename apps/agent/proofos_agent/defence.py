"""Containment on the endpoint: kill one process, block an address, disable a login, isolate from the network.

The server's signed task says what to do; this module validates it again, refuses anything protected, records
what it changed so it can be undone, and restores isolation by itself if nobody confirms it in time.
"""
from __future__ import annotations

import getpass
import ipaddress
import json
import logging
import os
import pathlib
import re
import socket
import subprocess
import sys
import time
from urllib.parse import urlparse

log = logging.getLogger("proofos.defence")
IS_WIN = sys.platform.startswith("win")
USER_RE = re.compile(r"^[A-Za-z0-9._$\- ]{1,64}$")
PROTECTED_USERS = {"administrator", "root", "system", "daemon", "nobody", "sshd", "localservice", "networkservice", "defaultaccount"}
PROTECTED_PROCS = {"system", "smss.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe", "lsass.exe", "svchost.exe", "explorer.exe", "dwm.exe",
                   "init", "systemd", "launchd", "kernel_task", "sshd", "dockerd", "containerd"}
MAX_ISOLATE_S = 4 * 3600
STATE_NAME = "defence-state.json"


def _run(cmd: list[str], timeout: int = 30) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, errors="replace")
        return p.returncode, (p.stdout + p.stderr).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)


def _ps(script: str) -> tuple[int, str]:
    return _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], 60)


def public_ip(ip: str) -> bool:
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return not (a.is_private or a.is_loopback or a.is_link_local or a.is_multicast or a.is_reserved or a.is_unspecified)


class Defence:
    def __init__(self, state_dir: pathlib.Path, api_url: str, run=_run, ps=_ps):
        self.state_path = state_dir / STATE_NAME
        self.api_host = urlparse(api_url).hostname or ""
        self.run, self.ps = run, ps
        self.state = {"isolation": None}
        if self.state_path.exists():
            try:
                self.state.update(json.loads(self.state_path.read_text()))
            except (OSError, ValueError):
                pass

    def _save(self) -> None:
        self.state_path.write_text(json.dumps(self.state))

    # ---------------------------------------------------------------- actions
    def kill_process(self, p: dict) -> dict:
        import psutil

        pid, exe, started = p.get("pid"), str(p.get("exe", "")), p.get("started")
        if not isinstance(pid, int) or not exe or not isinstance(started, int):
            return {"status": "failed", "error": "a process id, program path and start time are required"}
        if pid in (os.getpid(), os.getppid()):
            return {"status": "failed", "error": "refusing to stop the ProofOS agent"}
        try:
            proc = psutil.Process(pid)
            if (proc.name() or "").lower() in PROTECTED_PROCS:
                return {"status": "failed", "error": f"{proc.name()} is a protected system process"}
            if os.path.normcase(proc.exe() or "") != os.path.normcase(exe) or abs(int(proc.create_time()) - started) > 2:
                return {"status": "failed", "error": "that process is no longer the one that was flagged (path or start time differs); nothing was stopped"}
            children = proc.children(recursive=True)
            for c in children:
                try:
                    c.kill()
                except psutil.Error:
                    pass
            proc.kill()
            proc.wait(5)
            return {"status": "success", "detail": f"stopped {proc.name()} (pid {pid}) and {len(children)} child process(es)"}
        except psutil.NoSuchProcess:
            return {"status": "success", "detail": "the process had already ended"}
        except psutil.Error as exc:
            return {"status": "failed", "error": f"{type(exc).__name__}: {exc}"[:300]}

    def _api_ips(self) -> set[str]:
        try:
            return {i[4][0] for i in socket.getaddrinfo(self.api_host, 443)}
        except OSError:
            return set()

    def block_ip(self, p: dict, undo: bool = False) -> dict:
        ip = str(p.get("ip", ""))
        if not public_ip(ip):
            return {"status": "failed", "error": "only public internet addresses can be blocked"}
        if ip in self._api_ips():
            return {"status": "failed", "error": "refusing to block the ProofOS server's own address"}
        name = f"ProofOS block {ip}"
        if IS_WIN:
            if undo:
                code, out = self.ps(f"Remove-NetFirewallRule -DisplayName '{name}' -ErrorAction SilentlyContinue")
            else:
                code, out = self.ps(f"New-NetFirewallRule -DisplayName '{name}' -Direction Outbound -RemoteAddress {ip} -Action Block | Out-Null; "
                                    f"New-NetFirewallRule -DisplayName '{name}' -Direction Inbound -RemoteAddress {ip} -Action Block | Out-Null")
        else:
            flag = "-D" if undo else "-I"
            c1, o1 = self.run(["iptables", flag, "OUTPUT", "-d", ip, "-j", "DROP"])
            c2, o2 = self.run(["iptables", flag, "INPUT", "-s", ip, "-j", "DROP"])
            code, out = c1 or c2, (o1 + o2).strip()
        return {"status": "success", "detail": f"{'unblocked' if undo else 'blocked'} {ip}"} if code == 0 else {"status": "failed", "error": out[:300]}

    def disable_account(self, p: dict, undo: bool = False) -> dict:
        user = str(p.get("user", "")).strip()
        bare = user.split("\\")[-1]
        if not USER_RE.match(bare) or "\\" in user and user.split("\\")[0].lower() not in (socket.gethostname().lower(), "."):
            return {"status": "failed", "error": "only local accounts with ordinary names can be disabled here"}
        if bare.lower() in PROTECTED_USERS or bare.lower() == getpass.getuser().lower():
            return {"status": "failed", "error": f"{bare} is a protected account"}
        if IS_WIN:
            code, out = self.run(["net", "user", bare, "/active:yes" if undo else "/active:no"])
        else:
            code, out = self.run(["usermod", "-U" if undo else "-L", bare])
        return {"status": "success", "detail": f"{'enabled' if undo else 'disabled'} {bare}"} if code == 0 else {"status": "failed", "error": out[:300]}

    def isolate(self, p: dict) -> dict:
        ips = sorted(self._api_ips())
        if not ips:
            return {"status": "failed", "error": "cannot work out ProofOS's address, so isolation would cut this machine off for good; nothing changed"}
        if self.state.get("isolation"):
            return {"status": "success", "detail": "already isolated"}
        ttl = max(300, min(int(p.get("ttl_s") or 3600), MAX_ISOLATE_S))
        if IS_WIN:
            saved = self.ps("Get-NetFirewallProfile | ForEach-Object { \"$($_.Name)|$($_.DefaultInboundAction)|$($_.DefaultOutboundAction)\" }")[1]
            remote = ",".join(ips)
            code, out = self.ps(f"New-NetFirewallRule -DisplayName 'ProofOS isolate: ProofOS' -Direction Outbound -RemoteAddress {remote} -RemotePort 443 -Protocol TCP -Action Allow | Out-Null; "
                                "New-NetFirewallRule -DisplayName 'ProofOS isolate: DNS' -Direction Outbound -RemotePort 53 -Protocol UDP -Action Allow | Out-Null; "
                                "Set-NetFirewallProfile -All -DefaultInboundAction Block -DefaultOutboundAction Block")
        else:
            saved = ""
            cmds = [["iptables", "-N", "PROOFOS_ISOLATE"], ["iptables", "-A", "PROOFOS_ISOLATE", "-o", "lo", "-j", "ACCEPT"], ["iptables", "-A", "PROOFOS_ISOLATE", "-i", "lo", "-j", "ACCEPT"],
                    ["iptables", "-A", "PROOFOS_ISOLATE", "-m", "state", "--state", "ESTABLISHED,RELATED", "-j", "ACCEPT"],
                    ["iptables", "-A", "PROOFOS_ISOLATE", "-p", "udp", "--dport", "53", "-j", "ACCEPT"]]
            cmds += [["iptables", "-A", "PROOFOS_ISOLATE", "-d", ip, "-p", "tcp", "--dport", "443", "-j", "ACCEPT"] for ip in ips if ":" not in ip]
            cmds += [["iptables", "-A", "PROOFOS_ISOLATE", "-j", "DROP"], ["iptables", "-I", "OUTPUT", "1", "-j", "PROOFOS_ISOLATE"], ["iptables", "-I", "INPUT", "1", "-j", "PROOFOS_ISOLATE"]]
            code, out = 0, ""
            for c in cmds:
                code, out = self.run(c)
                if code != 0:
                    break
        if code != 0:
            self.undo_isolate({})  # leave nothing half-applied
            return {"status": "failed", "error": f"isolation failed and was rolled back: {out[:200]}"}
        self.state["isolation"] = {"until": time.time() + ttl, "profiles": saved}
        self._save()
        return {"status": "success", "detail": f"isolated; only ProofOS stays reachable. Restores itself in {ttl // 60} minutes unless confirmed"}

    def undo_isolate(self, _p: dict) -> dict:
        iso = self.state.get("isolation") or {}
        if IS_WIN:
            restore = []
            for line in (iso.get("profiles") or "").splitlines():
                parts = line.strip().split("|")
                if len(parts) == 3 and re.fullmatch(r"[A-Za-z]+", parts[0]) and parts[1] in ("Allow", "Block", "NotConfigured") and parts[2] in ("Allow", "Block", "NotConfigured"):
                    restore.append(f"Set-NetFirewallProfile -Name {parts[0]} -DefaultInboundAction {parts[1]} -DefaultOutboundAction {parts[2]}")
            if not restore:
                restore = ["Set-NetFirewallProfile -All -DefaultInboundAction NotConfigured -DefaultOutboundAction Allow"]
            code, out = self.ps("; ".join(restore) + "; Remove-NetFirewallRule -DisplayName 'ProofOS isolate: *' -ErrorAction SilentlyContinue")
        else:
            code = 0
            out = ""
            for c in (["iptables", "-D", "OUTPUT", "-j", "PROOFOS_ISOLATE"], ["iptables", "-D", "INPUT", "-j", "PROOFOS_ISOLATE"], ["iptables", "-F", "PROOFOS_ISOLATE"], ["iptables", "-X", "PROOFOS_ISOLATE"]):
                self.run(c)
        self.state["isolation"] = None
        self._save()
        return {"status": "success", "detail": "network access restored"} if code == 0 else {"status": "failed", "error": out[:300]}

    def tick(self) -> None:
        """Safety net: isolation ends by itself when its time is up (a person can re-isolate)."""
        iso = self.state.get("isolation")
        if iso and time.time() > iso.get("until", 0):
            log.warning("isolation time is up: restoring network access")
            self.undo_isolate({})

    def run_task(self, task: dict) -> dict:
        a, p = task.get("action"), task.get("params") or {}
        try:
            return {"kill_process": lambda: self.kill_process(p), "block_ip": lambda: self.block_ip(p), "undo_block_ip": lambda: self.block_ip(p, undo=True),
                    "disable_account": lambda: self.disable_account(p), "undo_disable_account": lambda: self.disable_account(p, undo=True),
                    "isolate": lambda: self.isolate(p), "undo_isolate": lambda: self.undo_isolate(p)}[a]()
        except KeyError:
            return {"status": "failed", "error": f"unknown action {a}"}
        except Exception as exc:  # noqa: BLE001 - always report back
            return {"status": "failed", "error": f"{type(exc).__name__}: {exc}"[:300]}
