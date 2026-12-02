"""Network device configuration backups and LLDP topology.

Config backups: the collector agent signs in to each device over SSH with the workspace's key (no passwords are
stored), runs fixed, read-only commands for the device's platform, and returns the configuration. ProofOS keeps a
version only when it changed (encrypted at rest), shows what changed, alerts on changes, and pins the device's SSH
host key on first contact so a swapped device is noticed.
"""
from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import json
import re

from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import Device, NetworkConfig, NetworkDevice, NetworkSshKey
from app.services import vault
from app.services.monitoring import raise_alert, resolve_alert

DAILY = dt.timedelta(hours=24)
STUCK = dt.timedelta(minutes=30)
# platform: (label, commands, mode). Read-only commands only; "shell" for devices whose SSH server has no exec channel.
PLATFORMS = {
    "ios": ("Cisco IOS / IOS-XE", ["show running-config"], "exec"),
    "nxos": ("Cisco NX-OS", ["show running-config"], "exec"),
    "asa": ("Cisco ASA", ["terminal pager 0", "show running-config"], "shell"),
    "eos": ("Arista EOS", ["show running-config"], "exec"),
    "junos": ("Juniper Junos", ["show configuration | display set | no-more"], "exec"),
    "aoscx": ("Aruba AOS-CX", ["show running-config"], "exec"),
    "procurve": ("HP / Aruba ProCurve", ["no page", "show running-config"], "shell"),
    "fortios": ("Fortinet FortiGate", ["show"], "exec"),
    "panos": ("Palo Alto PAN-OS", ["set cli pager off", "show config running"], "shell"),
    "routeros": ("MikroTik RouterOS", ["/export terse"], "exec"),
    "pfsense": ("pfSense", ["cat /cf/conf/config.xml"], "exec"),
    "opnsense": ("OPNsense", ["cat /conf/config.xml"], "exec"),
    "vyos": ("VyOS / EdgeOS", ["/opt/vyatta/bin/vyatta-op-cmd-wrapper show configuration commands"], "exec"),
    "linux": ("Linux-based (generic)", ["cat /etc/network/interfaces 2>/dev/null; ip -br addr; ip route"], "exec"),
}
VENDOR_PLATFORM = [("cisco", "ios"), ("arista", "eos"), ("juniper", "junos"), ("fortinet", "fortios"), ("palo alto", "panos"),
                   ("mikrotik", "routeros"), ("pfsense", "pfsense"), ("opnsense", "opnsense"), ("aruba", "aoscx"), ("hp", "procurve"),
                   ("hewlett", "procurve"), ("ubiquiti", "vyos")]
# How to authorise the key on each platform (shown to the person setting it up).
KEY_HELP = {
    "ios": "ip ssh pubkey-chain → username <user> → key-string → paste the key → exit (user needs privilege 15 or 'show running-config' rights)",
    "junos": "set system login user <user> class read-only authentication ssh-rsa \"<key>\"",
    "fortios": "config system admin → edit <user> → set ssh-public-key1 \"<key>\" → set accprofile read-only",
    "routeros": "upload the key file, then /user ssh-keys import public-key-file=<file> user=<user> (group read)",
    "pfsense": "System → User Manager → <user> → Authorized SSH keys (the user needs shell access)",
    "aoscx": "user <user> authorized-key \"<key>\"",
    "panos": "Device → Administrators → <user> → Use Public Key Authentication (role: superreader)",
}


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def aware(t):
    return t.replace(tzinfo=dt.timezone.utc) if t is not None and t.tzinfo is None else t


def platform_for(nd: NetworkDevice) -> str:
    if nd.config_platform in PLATFORMS:
        return nd.config_platform
    hay = f"{nd.vendor} {nd.sys_descr}".lower()
    if "nx-os" in hay or "nexus" in hay:
        return "nxos"
    if "adaptive security" in hay:
        return "asa"
    if "aos-cx" in hay:
        return "aoscx"
    return next((p for v, p in VENDOR_PLATFORM if v in hay), "ios")


def ensure_key(db: Session, org_id: int) -> NetworkSshKey:
    k = db.get(NetworkSshKey, org_id)
    if k is None:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        # RSA 3072: accepted by older switches that do not support ed25519.
        priv = rsa.generate_private_key(public_exponent=65537, key_size=3072)
        pem = priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()).decode()
        pub = priv.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH).decode() + f" proofos-org-{org_id}"
        k = NetworkSshKey(org_id=org_id, public_key=pub, private_key_enc=vault.encrypt(pem))
        db.add(k)
        db.commit()
    return k


def _last(db: Session, nd_id: int, statuses: tuple[str, ...]) -> NetworkConfig | None:
    return (db.query(NetworkConfig).filter(NetworkConfig.network_device_id == nd_id, NetworkConfig.status.in_(statuses))
            .order_by(NetworkConfig.id.desc()).first())


def queue(db: Session, nd: NetworkDevice, who: str) -> NetworkConfig:
    row = NetworkConfig(org_id=nd.org_id, network_device_id=nd.id, status="queued", requested_by=who)
    db.add(row)
    db.commit()
    return row


def tasks_for(db: Session, collector: Device) -> list[dict]:
    """Due backups for the devices this collector polls: queued ones, and a daily backup for each enabled device."""
    now = _now()
    out = []
    for nd in db.query(NetworkDevice).filter(NetworkDevice.collector_id == collector.id, NetworkDevice.ssh_username != "").all():
        running = _last(db, nd.id, ("running",))
        if running is not None:
            if now - aware(running.created_at) > STUCK:
                running.status, running.error, running.finished_at = "failed", "the collector did not report back within 30 minutes", now
            else:
                continue
        row = _last(db, nd.id, ("queued",))
        if row is None:
            done = _last(db, nd.id, ("success", "unchanged", "failed"))
            if done is not None and now - aware(done.finished_at or done.created_at) < DAILY:
                continue
            row = NetworkConfig(org_id=nd.org_id, network_device_id=nd.id, status="queued", requested_by="schedule")
            db.add(row)
            db.flush()
        row.status, row.created_at = "running", now
        label, commands, mode = PLATFORMS[platform_for(nd)]
        out.append({"task_id": row.id, "host": nd.host, "port": nd.ssh_port, "username": nd.ssh_username, "platform": label,
                    "commands": commands, "mode": mode, "host_key": nd.ssh_host_key,
                    "private_key": vault.decrypt(ensure_key(db, nd.org_id).private_key_enc)})
    db.commit()
    return out


def _text(row: NetworkConfig) -> str:
    return vault.decrypt(row.config) if row.config else ""


def apply_result(db: Session, row: NetworkConfig, result: dict) -> NetworkConfig:
    nd = db.get(NetworkDevice, row.network_device_id)
    dev = db.get(Device, nd.device_id)
    name = dev.hostname if dev else nd.host
    now = _now()
    row.finished_at = now
    key = f"netconfig:{nd.id}"
    host_key = str(result.get("host_key") or "")[:2000]
    if result.get("status") != "success":
        row.status, row.error = "failed", str(result.get("error") or "unknown error")[:400]
        raise_alert(db, nd.org_id, nd.device_id, "network.config_backup", "warning", f"{name}: configuration backup failed: {row.error}", key)
        db.commit()
        return row
    if not nd.ssh_host_key and host_key:
        nd.ssh_host_key = host_key  # trust on first use; later backups must present the same key
    config = str(result.get("config") or "")
    digest = hashlib.sha256(config.encode()).hexdigest()
    prev = _last(db, nd.id, ("success",))
    resolve_alert(db, nd.org_id, nd.device_id, "network.config_backup", key)
    if prev is not None and prev.sha256 == digest:
        row.status, row.sha256 = "unchanged", digest
        db.commit()
        return row
    old = _text(prev).splitlines() if prev else []
    new = config.splitlines()
    diff = list(difflib.unified_diff(old, new, lineterm="", n=0))
    row.status, row.sha256, row.config = "success", digest, vault.encrypt(config)
    row.lines_added = sum(1 for d in diff if d.startswith("+") and not d.startswith("+++"))
    row.lines_removed = sum(1 for d in diff if d.startswith("-") and not d.startswith("---"))
    db.commit()
    if prev is not None:
        raise_alert(db, nd.org_id, nd.device_id, "network.config", "warning",
                    f"{name}: configuration changed (+{row.lines_added} / -{row.lines_removed} lines). Review it on Network devices.", f"netcfg:{nd.id}:{row.id}")
        db.commit()
    emit(db, "network.config.changed" if prev else "network.config.first_backup",
         {"network_device_id": nd.id, "config_id": row.id, "sha256": digest, "added": row.lines_added, "removed": row.lines_removed},
         {"actor_id": nd.collector_id, "actor_type": "agent"}, {"org_id": nd.org_id, "device_id": nd.device_id}, {"reason": "configuration backup"})
    return row


def versions(db: Session, nd: NetworkDevice) -> list[dict]:
    rows = db.query(NetworkConfig).filter(NetworkConfig.network_device_id == nd.id).order_by(NetworkConfig.id.desc()).limit(60).all()
    return [{"id": r.id, "status": r.status, "sha256": r.sha256, "added": r.lines_added, "removed": r.lines_removed, "error": r.error,
             "requested_by": r.requested_by, "created_at": aware(r.created_at), "finished_at": aware(r.finished_at), "has_text": bool(r.config)}
            for r in rows]


def diff(db: Session, nd: NetworkDevice, cid: int, against: int | None) -> str:
    row = db.query(NetworkConfig).filter(NetworkConfig.id == cid, NetworkConfig.network_device_id == nd.id).first()
    if row is None or not row.config:
        raise LookupError("version not found")
    base = None
    if against:
        base = db.query(NetworkConfig).filter(NetworkConfig.id == against, NetworkConfig.network_device_id == nd.id).first()
    else:
        base = (db.query(NetworkConfig).filter(NetworkConfig.network_device_id == nd.id, NetworkConfig.status == "success",
                                               NetworkConfig.id < row.id).order_by(NetworkConfig.id.desc()).first())
    old = _text(base).splitlines() if base else []
    return "\n".join(difflib.unified_diff(old, _text(row).splitlines(), fromfile=f"version {base.id}" if base else "(none)",
                                          tofile=f"version {row.id}", lineterm=""))


# ------------------------------------------------------------------ LLDP topology
def _norm(name: str) -> str:
    n = (name or "").strip().lower()
    return re.split(r"[.\s]", n)[0] if n else ""


def topology(db: Session, org_id: int) -> dict:
    """Nodes and links from LLDP. A link reported by both ends is shown once; unknown neighbours are 'unmanaged' nodes."""
    nds = db.query(NetworkDevice).filter(NetworkDevice.org_id == org_id).all()
    devs = {d.id: d for d in db.query(Device).filter(Device.org_id == org_id).all()}
    nodes, by_name = {}, {}
    for nd in nds:
        d = devs.get(nd.device_id)
        nid = f"nd:{nd.id}"
        nodes[nid] = {"id": nid, "label": (d.hostname if d else "") or nd.sys_name or nd.host, "kind": "network", "vendor": nd.vendor,
                      "model": nd.model, "reachable": nd.reachable, "device_id": nd.device_id}
        for n in (nd.sys_name, d.hostname if d else "", nd.host):
            if n:
                by_name[_norm(n)] = nid
    for d in devs.values():
        if d.device_type != "network" and d.hostname and _norm(d.hostname) not in by_name:
            by_name[_norm(d.hostname)] = f"dev:{d.id}"
    links, seen = [], set()
    for nd in nds:
        a = f"nd:{nd.id}"
        for n in json.loads(nd.neighbors or "[]"):
            rname = n.get("remote_name") or n.get("remote_chassis") or ""
            if not rname:
                continue
            b = by_name.get(_norm(rname))
            if b is None:
                b = f"ext:{_norm(rname) or rname}"
                nodes.setdefault(b, {"id": b, "label": rname, "kind": "unmanaged", "descr": n.get("remote_descr", "")})
            elif b.startswith("dev:") and b not in nodes:
                d = devs[int(b[4:])]
                nodes[b] = {"id": b, "label": d.hostname, "kind": "endpoint", "device_id": d.id}
            pair = tuple(sorted([(a, n.get("local_port", "")), (b, n.get("remote_port", ""))]))
            pair_nodes = tuple(sorted([a, b]))
            if pair in seen or (pair_nodes, "*") in seen:
                continue
            seen.add(pair)
            links.append({"source": a, "target": b, "source_port": n.get("local_port", ""), "target_port": n.get("remote_port", "")})
    return {"nodes": list(nodes.values()), "links": links,
            "note": "" if links else "No LLDP links yet. Enable LLDP on switches and routers (most have it on), and add them with SNMP."}
