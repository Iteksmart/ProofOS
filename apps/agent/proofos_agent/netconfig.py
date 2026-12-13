"""Network device configuration backups over SSH, from the collector agent.

The server sends a signed task: the device address, the vendor's fixed read-only commands and the workspace's
SSH key (never a password). The agent connects, runs only those commands, and returns the text. Nothing on the
device is changed. Commands come from the server's reviewed list, never from a person or the AI.
"""
from __future__ import annotations

import io
import logging
import re
import subprocess
import sys
import time

log = logging.getLogger("proofos.netconfig")
MAX_BYTES = 2_000_000
# Lines that change on every read and would make every backup look "changed".
VOLATILE = [re.compile(p) for p in (
    r"^! Last configuration change at .*", r"^! NVRAM config last updated at .*", r"^ntp clock-period \d+", r"^## Last commit: .*",
    r"^# \w{3} \w{3} +\d+ \d+:\d+:\d+ \d{4} by RouterOS.*", r"^#\s*\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} by RouterOS.*", r"^Building configuration\.\.\.$",
    r"^Current configuration : \d+ bytes$", r"^#conf_file_ver=\d+$", r"^\s*set uuid [0-9a-f-]{36}$")]


def _paramiko():
    try:
        import paramiko  # noqa: F401
    except ImportError:
        if getattr(sys, "frozen", False):
            raise RuntimeError("this one-file agent was built without the SSH library; use proofos-agent.pyz for config backups") from None
        # Agents installed before config backups existed: add the SSH library to this agent's own environment once.
        log.info("installing the SSH library (paramiko) into the agent's environment")
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", "paramiko>=3.4,<4"],
                       check=True, timeout=300, capture_output=True)
    import paramiko

    return paramiko


def clean(text: str) -> str:
    lines = [ln.rstrip() for ln in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    lines = [ln for ln in lines if not any(p.match(ln) for p in VOLATILE)]
    return "\n".join(lines).strip() + "\n"


def _key(paramiko, pem: str):
    for cls in (paramiko.Ed25519Key, paramiko.RSAKey, paramiko.ECDSAKey):
        try:
            return cls.from_private_key(io.StringIO(pem))
        except Exception:  # noqa: BLE001 - try the next key type
            continue
    raise ValueError("the SSH key could not be read")


def _shell_run(client, commands: list[str], timeout: float) -> str:
    """Devices whose SSH server has no exec channel (many switches): one interactive shell, commands in order."""
    chan = client.invoke_shell(width=511, height=1000)
    chan.settimeout(timeout)
    out, deadline = b"", time.time() + timeout
    for cmd in commands:
        chan.send(cmd + "\n")
        time.sleep(1.0)
    chan.send("exit\n")
    while time.time() < deadline:
        if chan.recv_ready():
            out += chan.recv(65536)
            if len(out) > MAX_BYTES:
                break
        elif chan.exit_status_ready():
            break
        else:
            time.sleep(0.2)
    chan.close()
    return out.decode("utf-8", "replace")


def run_task(task: dict) -> dict:
    """Fetch one device's configuration. Returns {"status": "success", "config": ...} or {"status": "failed", "error": ...}."""
    started = time.time()
    try:
        paramiko = _paramiko()
        client = paramiko.SSHClient()
        # First contact records the device's host key on the server (trust on first use); later it must match.
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        client.connect(task["host"], port=int(task.get("port") or 22), username=task["username"], pkey=_key(paramiko, task["private_key"]),
                       timeout=15, banner_timeout=15, auth_timeout=15, allow_agent=False, look_for_keys=False)
        host_key = client.get_transport().get_remote_server_key()
        fingerprint = f"{host_key.get_name()} {host_key.get_base64()}"
        expected = task.get("host_key") or ""
        if expected and expected != fingerprint:
            client.close()
            return {"status": "failed", "error": "the device's SSH host key changed since the last backup; check the device before trusting it",
                    "host_key": fingerprint}
        commands = [c for c in task.get("commands", []) if isinstance(c, str)][:6]
        if task.get("mode") == "shell":
            text = _shell_run(client, commands, timeout=60)
        else:
            parts = []
            for cmd in commands:
                _, stdout, stderr = client.exec_command(cmd, timeout=60)
                parts.append(stdout.read(MAX_BYTES).decode("utf-8", "replace"))
                err = stderr.read(4000).decode("utf-8", "replace").strip()
                if err and not parts[-1].strip():
                    raise RuntimeError(f"{cmd!r}: {err[:300]}")
            text = "\n".join(parts)
        client.close()
        config = clean(text)[:MAX_BYTES]
        if len(config.strip()) < 20:
            return {"status": "failed", "error": "the device returned an empty configuration", "host_key": fingerprint}
        return {"status": "success", "config": config, "host_key": fingerprint, "seconds": round(time.time() - started, 1)}
    except Exception as exc:  # noqa: BLE001 - report every failure to the server, never crash the agent
        return {"status": "failed", "error": f"{type(exc).__name__}: {exc}"[:400]}
