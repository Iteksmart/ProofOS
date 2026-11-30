"""Monitors the server asks this endpoint to run: network probes from inside its LAN and local service checks."""
from __future__ import annotations

import platform
import re
import subprocess

from proofos_agent import probes

SERVICE_NAME = re.compile(r"[A-Za-z0-9_.@$\- ]{1,100}")


def service_state(name: str) -> probes.ProbeResult:
    """ok when the Windows service or systemd unit is running. The name is never passed through a shell."""
    if not SERVICE_NAME.fullmatch(name or "") or name.startswith("-"):
        return probes.ProbeResult("unknown", detail="invalid service name")
    try:
        if platform.system() == "Windows":
            out = subprocess.run(["sc.exe", "query", name], capture_output=True, text=True, timeout=15)
            found = re.search(r"STATE\s*:\s*\d+\s+(\w+)", out.stdout)
            if not found:
                return probes.ProbeResult("critical", detail=f"service {name} not found")
            state = found.group(1).lower()
        else:
            out = subprocess.run(["systemctl", "is-active", "--", name], capture_output=True, text=True, timeout=15)
            state = out.stdout.strip() or "unknown"
    except (OSError, subprocess.TimeoutExpired) as exc:
        return probes.ProbeResult("unknown", detail=f"service check failed: {type(exc).__name__}")
    running = state in {"running", "active"}
    return probes.ProbeResult("ok" if running else "critical", detail=f"service {name} is {state}", value=state)


def run(m: dict) -> probes.ProbeResult:
    try:
        kind = m.get("kind")
        if kind == "ping":
            return probes.ping(m["host"])
        if kind == "tcp":
            return probes.tcp(m["host"], int(m["port"]))
        if kind == "http":
            return probes.http(m["url"], expect_status=m.get("expect_status") or None)
        if kind == "snmp":
            return probes.snmp_get(m["host"], m["snmp_oid"], m.get("snmp_community") or "public", int(m.get("port") or 161))
        if kind == "service":
            return service_state(m["host"])
    except probes.ProbeBlocked as exc:
        return probes.ProbeResult("unknown", detail=f"blocked: {exc}")
    except Exception as exc:  # noqa: BLE001 - one bad monitor must not stop the others
        return probes.ProbeResult("unknown", detail=f"probe error: {type(exc).__name__}")
    return probes.ProbeResult("unknown", detail=f"unknown monitor kind {m.get('kind')}")
