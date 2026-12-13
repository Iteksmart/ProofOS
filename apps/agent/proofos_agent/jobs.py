"""Verify signed job envelopes before anything is executed."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

JOB_PURPOSE = "proofos.agent.job.v1"
RELEASE_PURPOSE = "proofos.agent.release.v1"


class Rejected(Exception):
    """A job that must not run. The message is reported back to the server."""


def canonical(obj: dict) -> bytes:
    # Must match the server's encoding byte for byte.
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()


def verify_signature(obj: dict, signature_b64: str, public_key_hex: str) -> bool:
    try:
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key_hex))
        key.verify(base64.b64decode(signature_b64, validate=True), canonical(obj))
        return True
    except (InvalidSignature, ValueError, TypeError):
        return False


def check(job: dict, *, public_key_hex: str, device_id: int, seen: set[int], now: dt.datetime | None = None) -> dict:
    """Return the verified envelope, or raise Rejected with the reason."""
    env, sig = job.get("envelope"), job.get("signature", "")
    if not isinstance(env, dict) or not isinstance(sig, str):
        raise Rejected("malformed job")
    if not verify_signature(env, sig, public_key_hex):
        raise Rejected("signature does not verify against the pinned server key")
    if env.get("purpose") != JOB_PURPOSE:
        raise Rejected("envelope is not an agent job")
    if env.get("device_id") != device_id:
        raise Rejected("job is addressed to another device")
    body = env.get("body")
    if not isinstance(body, str) or hashlib.sha256(body.encode()).hexdigest() != env.get("body_sha256"):
        raise Rejected("command does not match its signed hash")
    try:
        expires = dt.datetime.fromisoformat(env["expires_at"])
    except (KeyError, ValueError) as exc:
        raise Rejected("missing expiry") from exc
    if (now or dt.datetime.now(dt.timezone.utc)) > expires:
        raise Rejected("job expired before it could run")
    if env.get("run_id") in seen:
        raise Rejected("job was already executed (replay)")
    return env


TERMINAL_PURPOSE = "proofos.agent.terminal.v1"
MONITORS_PURPOSE = "proofos.agent.monitors.v1"


def check_monitors(msg: dict, *, public_key_hex: str, device_id: int, now: dt.datetime | None = None) -> list[dict]:
    """Verify the server-signed list of monitors this endpoint should run."""
    env, sig = msg.get("envelope"), msg.get("signature", "")
    if not isinstance(env, dict) or not isinstance(sig, str) or not verify_signature(env, sig, public_key_hex):
        raise Rejected("monitor list signature does not verify against the pinned server key")
    if env.get("purpose") != MONITORS_PURPOSE or env.get("device_id") != device_id:
        raise Rejected("monitor list is not addressed to this device")
    try:
        expires = dt.datetime.fromisoformat(env["expires_at"])
    except (KeyError, ValueError) as exc:
        raise Rejected("missing expiry") from exc
    if (now or dt.datetime.now(dt.timezone.utc)) > expires:
        raise Rejected("monitor list expired")
    return [m for m in env.get("monitors", []) if isinstance(m, dict) and isinstance(m.get("id"), int)][:100]


NETPOLL_PURPOSE = "proofos.netpoll.v1"


def check_netpolls(msg: dict, *, public_key_hex: str, device_id: int, now: dt.datetime | None = None) -> list[dict]:
    """Verify the server-signed list of network devices this collector should poll (a forged list could make it probe a network)."""
    env, sig = msg.get("envelope"), msg.get("signature", "")
    if not isinstance(env, dict) or not isinstance(sig, str) or not verify_signature(env, sig, public_key_hex):
        raise Rejected("network poll list signature does not verify against the pinned server key")
    if env.get("purpose") != NETPOLL_PURPOSE or env.get("device_id") != device_id:
        raise Rejected("network poll list is not addressed to this device")
    try:
        expires = dt.datetime.fromisoformat(env["expires_at"])
    except (KeyError, ValueError) as exc:
        raise Rejected("missing expiry") from exc
    if (now or dt.datetime.now(dt.timezone.utc)) > expires:
        raise Rejected("network poll list expired")
    return [n for n in env.get("devices", []) if isinstance(n, dict) and isinstance(n.get("id"), int)][:200]


BACKUP_PURPOSE = "proofos.backup.v1"


def check_backups(msg: dict, *, public_key_hex: str, device_id: int, now: dt.datetime | None = None) -> list[dict]:
    """Verify the server-signed list of backup tasks (backups, restore tests, restores) for this device."""
    env, sig = msg.get("envelope"), msg.get("signature", "")
    if not isinstance(env, dict) or not isinstance(sig, str) or not verify_signature(env, sig, public_key_hex):
        raise Rejected("backup task list signature does not verify against the pinned server key")
    if env.get("purpose") != BACKUP_PURPOSE or env.get("device_id") != device_id:
        raise Rejected("backup task list is not addressed to this device")
    try:
        expires = dt.datetime.fromisoformat(env["expires_at"])
    except (KeyError, ValueError) as exc:
        raise Rejected("missing expiry") from exc
    if (now or dt.datetime.now(dt.timezone.utc)) > expires:
        raise Rejected("backup task list expired")
    return [t for t in env.get("tasks", []) if isinstance(t, dict) and isinstance(t.get("run_id"), int)][:10]


NETCONFIG_PURPOSE = "proofos.netconfig.v1"


def check_netconfig(msg: dict, *, public_key_hex: str, device_id: int, now: dt.datetime | None = None) -> list[dict]:
    """Verify the server-signed list of network configuration backups this collector should fetch."""
    env, sig = msg.get("envelope"), msg.get("signature", "")
    if not isinstance(env, dict) or not isinstance(sig, str) or not verify_signature(env, sig, public_key_hex):
        raise Rejected("config backup task list signature does not verify against the pinned server key")
    if env.get("purpose") != NETCONFIG_PURPOSE or env.get("device_id") != device_id:
        raise Rejected("config backup task list is not addressed to this device")
    try:
        expires = dt.datetime.fromisoformat(env["expires_at"])
    except (KeyError, ValueError) as exc:
        raise Rejected("missing expiry") from exc
    if (now or dt.datetime.now(dt.timezone.utc)) > expires:
        raise Rejected("config backup task list expired")
    return [t for t in env.get("tasks", []) if isinstance(t, dict) and isinstance(t.get("task_id"), int)][:20]


DEFENCE_PURPOSE = "proofos.defence.v1"


def check_defence(msg: dict, *, public_key_hex: str, device_id: int, now: dt.datetime | None = None) -> list[dict]:
    """Verify the server-signed list of containment steps for this endpoint."""
    env, sig = msg.get("envelope"), msg.get("signature", "")
    if not isinstance(env, dict) or not isinstance(sig, str) or not verify_signature(env, sig, public_key_hex):
        raise Rejected("defence task list signature does not verify against the pinned server key")
    if env.get("purpose") != DEFENCE_PURPOSE or env.get("device_id") != device_id:
        raise Rejected("defence task list is not addressed to this device")
    try:
        expires = dt.datetime.fromisoformat(env["expires_at"])
    except (KeyError, ValueError) as exc:
        raise Rejected("missing expiry") from exc
    if (now or dt.datetime.now(dt.timezone.utc)) > expires:
        raise Rejected("defence task list expired")
    return [t for t in env.get("tasks", []) if isinstance(t, dict) and isinstance(t.get("task_id"), int)][:5]


SECPOLICY_PURPOSE = "proofos.secpolicy.v1"


def check_secpolicy(msg: dict, *, public_key_hex: str, device_id: int, now: dt.datetime | None = None) -> dict:
    """Verify the server-signed security policy: whether to collect, how detailed, which extra paths to watch."""
    env, sig = msg.get("envelope"), msg.get("signature", "")
    if not isinstance(env, dict) or not isinstance(sig, str) or not verify_signature(env, sig, public_key_hex):
        raise Rejected("security policy signature does not verify against the pinned server key")
    if env.get("purpose") != SECPOLICY_PURPOSE or env.get("device_id") != device_id:
        raise Rejected("security policy is not addressed to this device")
    try:
        expires = dt.datetime.fromisoformat(env["expires_at"])
    except (KeyError, ValueError) as exc:
        raise Rejected("missing expiry") from exc
    if (now or dt.datetime.now(dt.timezone.utc)) > expires:
        raise Rejected("security policy expired")
    return {"enabled": bool(env.get("enabled", True)), "detail": bool(env.get("detail", False)), "logins": bool(env.get("logins", True)),
            "watch_paths": [p for p in env.get("watch_paths", []) if isinstance(p, str)][:50]}


POWER_PURPOSE = "proofos.power.v1"


def check_power(msg: dict, *, public_key_hex: str, device_id: int, now: dt.datetime | None = None) -> list[dict]:
    """Verify the server-signed list of power actions (status, on, off, restart, cycle) this collector should perform."""
    env, sig = msg.get("envelope"), msg.get("signature", "")
    if not isinstance(env, dict) or not isinstance(sig, str) or not verify_signature(env, sig, public_key_hex):
        raise Rejected("power task list signature does not verify against the pinned server key")
    if env.get("purpose") != POWER_PURPOSE or env.get("device_id") != device_id:
        raise Rejected("power task list is not addressed to this device")
    try:
        expires = dt.datetime.fromisoformat(env["expires_at"])
    except (KeyError, ValueError) as exc:
        raise Rejected("missing expiry") from exc
    if (now or dt.datetime.now(dt.timezone.utc)) > expires:
        raise Rejected("power task list expired")
    return [t for t in env.get("tasks", []) if isinstance(t, dict) and isinstance(t.get("task_id"), int)][:20]


def check_terminal(msg: dict, *, public_key_hex: str, device_id: int, now: dt.datetime | None = None) -> dict:
    """Verify a server-signed request to open an interactive terminal on this device."""
    env, sig = msg.get("envelope"), msg.get("signature", "")
    if not isinstance(env, dict) or not isinstance(sig, str):
        raise Rejected("malformed terminal request")
    if not verify_signature(env, sig, public_key_hex):
        raise Rejected("terminal request signature does not verify against the pinned server key")
    if env.get("purpose") != TERMINAL_PURPOSE:
        raise Rejected("envelope is not a terminal request")
    if env.get("device_id") != device_id:
        raise Rejected("terminal request is addressed to another device")
    try:
        expires = dt.datetime.fromisoformat(env["expires_at"])
    except (KeyError, ValueError) as exc:
        raise Rejected("missing expiry") from exc
    if (now or dt.datetime.now(dt.timezone.utc)) > expires:
        raise Rejected("terminal request expired")
    if not isinstance(env.get("session_id"), int):
        raise Rejected("missing session id")
    return env


def policy_block(body: str, *, allow_commands: bool, deny_patterns: list[str], locked: bool) -> str | None:
    """Local controls the endpoint owner keeps regardless of what the server asks."""
    if locked:
        return "remote execution is locked on this endpoint (proofos-agent lockdown off to allow)"
    if not allow_commands:
        return "remote execution is disabled in the agent configuration"
    for pattern in deny_patterns:
        try:
            if re.search(pattern, body, re.IGNORECASE):
                return f"blocked by local deny rule: {pattern}"
        except re.error:
            continue
    return None


TRAPS_PURPOSE = "proofos.traps.v1"


def flow_sources(msg: dict) -> list[dict]:
    """Flow exporters from an already verified trap-config envelope (call check_traps first)."""
    return [d for d in msg["envelope"].get("flow_sources", []) if isinstance(d, dict) and isinstance(d.get("host"), str) and isinstance(d.get("id"), int)][:500]


def check_traps(msg: dict, *, public_key_hex: str, device_id: int, now: dt.datetime | None = None) -> list[dict]:
    """Verify the server-signed list of network devices this collector accepts SNMP traps from."""
    env, sig = msg.get("envelope"), msg.get("signature", "")
    if not isinstance(env, dict) or not isinstance(sig, str) or not verify_signature(env, sig, public_key_hex):
        raise Rejected("trap source list signature does not verify against the pinned server key")
    if env.get("purpose") != TRAPS_PURPOSE or env.get("device_id") != device_id:
        raise Rejected("trap source list is not addressed to this device")
    try:
        expires = dt.datetime.fromisoformat(env["expires_at"])
    except (KeyError, ValueError) as exc:
        raise Rejected("missing expiry") from exc
    if (now or dt.datetime.now(dt.timezone.utc)) > expires:
        raise Rejected("trap source list expired")
    return [d for d in env.get("devices", []) if isinstance(d, dict) and isinstance(d.get("host"), str) and isinstance(d.get("id"), int)
            and (isinstance(d.get("community"), str) or all(isinstance(d.get(k), str) for k in ("user", "auth_password")))][:500]
