"""Remote power from the collector agent: Wake-on-LAN, Redfish (iDRAC, iLO, Supermicro, XCC…) and PoE ports.

The server sends a signed task (target, method, action, credentials); the agent performs exactly that action and
reports the resulting power state. It never decides on its own to switch anything off.
"""
from __future__ import annotations

import re
import socket
import time

import httpx

from proofos_agent import netdev
from proofos_agent.probes import ProbeBlocked, resolve_allowed

MAC = re.compile(r"^([0-9A-Fa-f]{2}[:-]?){5}[0-9A-Fa-f]{2}$")
REDFISH_ACTIONS = {"on": "On", "off": "GracefulShutdown", "force_off": "ForceOff", "restart": "GracefulRestart",
                   "force_restart": "ForceRestart", "cycle": "PowerCycle"}
# POWER-ETHERNET-MIB pethPsePortAdminEnable: true(1) / false(2), index group.port
POE_ADMIN = "1.3.6.1.2.1.105.1.1.1.3"
POE_STATUS = "1.3.6.1.2.1.105.1.1.1.6"  # pethPsePortDetectionStatus: 3 = delivering power
POE_STATES = {1: "disabled", 2: "searching", 3: "delivering power", 4: "fault", 5: "test", 6: "other fault"}


def magic_packet(mac: str) -> bytes:
    raw = bytes.fromhex(re.sub(r"[^0-9A-Fa-f]", "", mac))
    if len(raw) != 6:
        raise ValueError("a MAC address has 6 bytes")
    return b"\xff" * 6 + raw * 16


def wake_on_lan(mac: str, broadcast: str = "255.255.255.255", port: int = 9) -> dict:
    """Send the magic packet three times (to the subnet broadcast if given). The target's network card must have WoL on."""
    if not MAC.match(mac or ""):
        return {"status": "failed", "error": "invalid MAC address"}
    pkt = magic_packet(mac)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for _ in range(3):
            for addr in {broadcast or "255.255.255.255", "255.255.255.255"}:
                s.sendto(pkt, (addr, port))
            time.sleep(0.2)
    return {"status": "success", "power_state": "wake sent", "detail": f"magic packet sent to {mac} via {broadcast or '255.255.255.255'}"}


def _redfish_system(c: httpx.Client, base: str) -> str:
    members = c.get(f"{base}/redfish/v1/Systems").raise_for_status().json().get("Members") or []
    if not members:
        raise RuntimeError("the controller lists no systems")
    return members[0]["@odata.id"]


def redfish(task: dict) -> dict:
    """Read or change power through the server's management controller (Redfish standard, HTTPS)."""
    host = task["host"]
    try:
        resolve_allowed(host)
    except ProbeBlocked as exc:
        return {"status": "failed", "error": f"blocked: {exc}"}
    base = f"https://{host}" if not host.startswith("https://") else host.rstrip("/")
    # Management controllers almost always use self-signed certificates; they are reached on the local network only.
    with httpx.Client(auth=(task["username"], task["password"]), verify=False, timeout=20) as c:  # noqa: S501
        try:
            sys_path = _redfish_system(c, base)
            system = c.get(base + sys_path).raise_for_status().json()
            state = system.get("PowerState", "unknown")
            restore = system.get("PowerRestorePolicy", "")
            action = task.get("action", "status")
            if action == "status":
                return {"status": "success", "power_state": state.lower(), "detail": f"restore policy: {restore or 'not reported'}"}
            if action == "restore_policy_on":
                c.patch(base + sys_path, json={"PowerRestorePolicy": "AlwaysOn"}).raise_for_status()
                return {"status": "success", "power_state": state.lower(), "detail": "after a power cut this server now turns itself back on"}
            if action == "on" and state.lower() == "on":
                return {"status": "success", "power_state": "on", "detail": "already on"}
            reset = REDFISH_ACTIONS.get(action)
            if not reset:
                return {"status": "failed", "error": f"unknown action {action}"}
            target = (system.get("Actions") or {}).get("#ComputerSystem.Reset", {}).get("target") or f"{sys_path}/Actions/ComputerSystem.Reset"
            r = c.post(base + target, json={"ResetType": reset})
            if r.status_code >= 400:
                return {"status": "failed", "error": f"controller refused {reset}: HTTP {r.status_code} {r.text[:200]}"}
            time.sleep(5)
            after = c.get(base + sys_path).json().get("PowerState", "unknown")
            return {"status": "success", "power_state": after.lower(), "detail": f"{reset} accepted"}
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            return {"status": "failed", "error": "wrong username or password for the controller" if code in (401, 403) else f"HTTP {code} from the controller"}
        except (httpx.HTTPError, RuntimeError, KeyError, ValueError) as exc:
            return {"status": "failed", "error": f"{type(exc).__name__}: {exc}"[:300]}


def poe(task: dict) -> dict:
    """Turn a switch port's PoE off/on (or cycle it) with SNMP SET on the standard POWER-ETHERNET-MIB."""
    host = task["host"]
    try:
        ip = resolve_allowed(host)
    except ProbeBlocked as exc:
        return {"status": "failed", "error": f"blocked: {exc}"}
    idx = str(task.get("poe_index") or "")
    if not re.fullmatch(r"\d+\.\d+", idx):
        return {"status": "failed", "error": "PoE port index must look like group.port, for example 1.12"}
    transport = netdev.transport_for(task.get("snmp") or {})
    family = socket.AF_INET6 if ":" in ip else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as sock:
            sock.settimeout(4)
            addr = (ip, int(task.get("port") or 161))
            action = task.get("action", "status")
            if action in ("off", "cycle"):
                transport.request(sock, addr, 0xA3, [(f"{POE_ADMIN}.{idx}", 2)])
                if action == "cycle":
                    time.sleep(int(task.get("cycle_seconds") or 8))
            if action in ("on", "cycle"):
                transport.request(sock, addr, 0xA3, [(f"{POE_ADMIN}.{idx}", 1)])
            time.sleep(2 if action != "status" else 0)
            binds = transport.request(sock, addr, 0xA0, [f"{POE_STATUS}.{idx}"])
        value = binds[0][2] if binds else None
        return {"status": "success", "power_state": POE_STATES.get(value, str(value)), "detail": f"PoE port {idx}"}
    except socket.timeout:
        return {"status": "failed", "error": "no SNMP answer: PoE control needs SNMP write access (v3 user with write rights, or a write community)"}
    except Exception as exc:  # noqa: BLE001 - report every failure to the server
        msg = str(exc)
        if "status 6" in msg or "status 16" in msg or "status 17" in msg:
            msg = "the switch refused the change: the SNMP user or community has no write access"
        return {"status": "failed", "error": msg[:300]}


def run_task(task: dict) -> dict:
    method = task.get("method")
    try:
        if method == "wol":
            if task.get("action") != "on":
                return {"status": "failed", "error": "Wake-on-LAN can only turn a device on"}
            return wake_on_lan(task.get("mac", ""), task.get("broadcast", ""))
        if method == "redfish":
            return redfish(task)
        if method == "poe":
            return poe(task)
        return {"status": "failed", "error": f"unknown method {method}"}
    except Exception as exc:  # noqa: BLE001
        return {"status": "failed", "error": f"{type(exc).__name__}: {exc}"[:300]}
