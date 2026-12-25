"""Agentless network devices: the collector agent polls them; results update the device and raise or clear alerts.

Alerts come from changes, so they do not repeat: a device that stops answering (critical), and a port that was
up and is administratively enabled going down (warning). Both clear by themselves on recovery.
"""
from __future__ import annotations

import datetime as dt
import json
import re

from sqlalchemy.orm import Session

from app.core.proof import emit
from app.models.models import Alert, Device, NetworkDevice
from app.services import vault
from app.services import automation_engine
from app.services.monitoring import raise_alert, resolve_alert

# Enterprise numbers (IANA) under 1.3.6.1.4.1 -> vendor
VENDORS = {9: "Cisco", 2636: "Juniper", 12356: "Fortinet", 25461: "Palo Alto Networks", 41112: "Ubiquiti", 4413: "Ubiquiti",
           14988: "MikroTik", 11: "HP / HPE", 47196: "HPE Aruba", 14823: "Aruba", 2011: "Huawei", 30065: "Arista", 1916: "Extreme Networks",
           674: "Dell", 6027: "Dell (Force10)", 12325: "pfSense / FreeBSD", 3375: "F5", 2620: "Check Point", 8741: "SonicWall",
           6876: "VMware", 8072: "Linux (net-snmp)", 311: "Microsoft", 2435: "Brother", 1602: "Canon", 367: "Ricoh", 253: "Xerox",
           1347: "Kyocera", 18334: "Konica Minolta", 6574: "Synology", 24681: "QNAP", 5624: "Enterasys", 25506: "H3C", 3902: "ZTE",
           10002: "Ubiquiti (Frogfoot)", 4526: "Netgear", 11863: "TP-Link", 171: "D-Link", 890: "Zyxel", 9148: "Acme Packet",
           21839: "Sophos", 2604: "Sophos (Cyberoam)", 1991: "Brocade", 6486: "Alcatel-Lucent", 3224: "Juniper (NetScreen)"}
STATE_DOWN = {"down", "lowerLayerDown", "notPresent"}


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def aware(v):
    return v if v is None or v.tzinfo else v.replace(tzinfo=dt.timezone.utc)


def vendor_for(object_id: str, descr: str = "") -> str:
    m = re.match(r"^\.?1\.3\.6\.1\.4\.1\.(\d+)", object_id or "")
    if m and int(m.group(1)) in VENDORS:
        return VENDORS[int(m.group(1))]
    for name in ("Cisco", "Juniper", "FortiGate", "Palo Alto", "MikroTik", "UniFi", "Aruba", "Huawei", "pfSense", "OPNsense", "Linux", "Windows"):
        if name.lower() in (descr or "").lower():
            return name
    return ""


def model_for(descr: str) -> str:
    first = (descr or "").splitlines()[0].strip() if descr else ""
    return first[:255]


def credentials(nd: NetworkDevice) -> dict:
    if nd.snmp_version == "none" or not nd.snmp_secret_enc:
        return {"version": "none"}
    return {"version": nd.snmp_version, **json.loads(vault.decrypt(nd.snmp_secret_enc))}


def set_credentials(nd: NetworkDevice, snmp: dict | None) -> None:
    snmp = snmp or {}
    version = str(snmp.get("version") or "none")
    if version not in ("none", "2c", "3"):
        raise ValueError("SNMP version must be none, 2c or 3")
    if version == "2c":
        secret = {"community": str(snmp.get("community") or "")[:120]}
        if not secret["community"]:
            raise ValueError("an SNMP v2c community is required")
    elif version == "3":
        secret = {k: str(snmp.get(k) or "") for k in ("user", "auth_protocol", "auth_password", "priv_protocol", "priv_password")}
        secret["auth_protocol"] = secret["auth_protocol"] or "SHA256"
        secret["priv_protocol"] = secret["priv_protocol"] or "AES"
        if not secret["user"] or len(secret["auth_password"]) < 8:
            raise ValueError("SNMP v3 needs a user and an authentication password of at least 8 characters")
        if secret["auth_protocol"] not in ("SHA", "SHA256") or secret["priv_protocol"] not in ("AES", "none"):
            raise ValueError("SNMP v3 supports SHA or SHA256 authentication and AES privacy (MD5 and DES are not secure)")
        if secret["priv_protocol"] == "AES" and len(secret["priv_password"]) < 8:
            raise ValueError("an AES privacy password of at least 8 characters is required (or choose no privacy)")
    else:
        secret = None
    nd.snmp_version = version
    nd.snmp_secret_enc = vault.encrypt(json.dumps(secret)) if secret else ""


def due_for(db: Session, collector_id: int, org_id: int) -> list[NetworkDevice]:
    t = now()
    return [nd for nd in db.query(NetworkDevice).filter(NetworkDevice.collector_id == collector_id, NetworkDevice.org_id == org_id).all()
            if nd.next_poll_at is None or aware(nd.next_poll_at) <= t][:200]


def apply_result(db: Session, nd: NetworkDevice, r: dict) -> dict:
    dev = db.get(Device, nd.device_id)
    t = now()
    nd.last_polled_at, nd.next_poll_at = t, t + dt.timedelta(seconds=max(60, nd.poll_interval_s))
    reachable = bool(r.get("reachable")) or bool(r.get("snmp_ok"))
    was_reachable = nd.reachable
    nd.reachable, nd.latency_ms = reachable, r.get("latency_ms")
    nd.snmp_ok = r.get("snmp_ok") if nd.snmp_version != "none" else None
    nd.last_error = str(r.get("error") or "")[:300]
    old_ifs = {i["index"]: i for i in json.loads(nd.interfaces or "[]")}
    events = []
    if r.get("snmp_ok"):
        s = r.get("system") or {}
        nd.sys_name, nd.sys_descr = str(s.get("name") or "")[:255], str(s.get("descr") or "")[:4000]
        nd.sys_object_id, nd.location, nd.contact = str(s.get("object_id") or "")[:200], str(s.get("location") or "")[:255], str(s.get("contact") or "")[:255]
        nd.uptime_s = int(s["uptime"]) // 100 if isinstance(s.get("uptime"), int) else None
        nd.vendor, nd.model = vendor_for(nd.sys_object_id, nd.sys_descr), model_for(nd.sys_descr)
        ifs = [i for i in (r.get("interfaces") or []) if isinstance(i, dict)][:512]
        nd.interfaces = json.dumps(ifs)
        nd.neighbors = json.dumps([n for n in (r.get("lldp") or []) if isinstance(n, dict)][:256])
        nd.if_up = sum(1 for i in ifs if i.get("oper") == "up")
        nd.if_down = sum(1 for i in ifs if i.get("admin") == "up" and i.get("oper") in STATE_DOWN)
        for i in ifs:
            key = f"netif:{nd.id}:{i.get('index')}"
            prev = old_ifs.get(i.get("index"))
            if i.get("admin") == "up" and i.get("oper") in STATE_DOWN and prev and prev.get("oper") == "up":
                _, outcome = raise_alert(db, nd.org_id, nd.device_id, "network.interface", "warning",
                                         f"{dev.hostname}: port {i.get('name')}{' (' + i['alias'] + ')' if i.get('alias') else ''} went down", key)
                events.append(("interface_down", i.get("name"), outcome))
            elif i.get("oper") == "up" and resolve_alert(db, nd.org_id, nd.device_id, "network.interface", key):
                events.append(("interface_up", i.get("name"), "resolved"))
        if dev and (not dev.hostname or dev.hostname == nd.host) and nd.sys_name:
            dev.hostname = nd.sys_name[:255]
        if dev:
            dev.os = " ".join(x for x in (nd.vendor, "·" if nd.vendor and nd.model else "", nd.model[:60]) if x)[:100] or dev.os
    if nd.snmp_version != "none" and reachable:
        skey = f"netsnmp:{nd.id}"
        if r.get("snmp_ok"):
            if resolve_alert(db, nd.org_id, nd.device_id, "network.snmp", skey):
                events.append(("snmp_ok_again", nd.host, "resolved"))
        else:
            _, outcome = raise_alert(db, nd.org_id, nd.device_id, "network.snmp", "warning",
                                     f"{dev.hostname if dev else nd.host} answers but SNMP does not: {nd.last_error or 'no reply'}", skey, recurring=True)
            events.append(("snmp_failed", nd.host, outcome))
    key = f"netdev:{nd.id}"
    went_offline = False
    if dev:
        dev.status, dev.last_seen = ("online" if reachable else "offline"), (t if reachable else dev.last_seen)
        if dev.ip != nd.host and re.fullmatch(r"[0-9a-fA-F.:]+", nd.host):
            dev.ip = nd.host[:50]
    if not reachable:
        alert, outcome = raise_alert(db, nd.org_id, nd.device_id, "network.unreachable", "critical",
                                 f"{dev.hostname if dev else nd.host} ({nd.host}) is not answering the collector: {nd.last_error or 'no reply'}", key, recurring=True)
        events.append(("unreachable", nd.host, outcome))
        # Never polled before (was_reachable is None): a wrong address, not an outage. The outcome is "new" once per outage or
        # when a maintenance window ends, and again after someone acknowledges the alert; that last one must not run the rules.
        went_offline = bool(dev and dev.last_seen and was_reachable is not None and outcome == "new" and not db.query(Alert.id).filter(
            Alert.org_id == nd.org_id, Alert.device_id == dev.id, Alert.kind == "network.unreachable", Alert.id != alert.id,
            Alert.created_at >= dev.last_seen).first())
    elif resolve_alert(db, nd.org_id, nd.device_id, "network.unreachable", key):
        events.append(("reachable_again", nd.host, "resolved"))
    if reachable:
        automation_engine.device_came_back(db, nd.org_id, nd.device_id)
    db.commit()
    if went_offline:
        automation_engine.device_went_offline(db, dev)
    if was_reachable is not None and was_reachable != reachable:
        emit(db, "network.device.reachable" if reachable else "network.device.unreachable", {"network_device_id": nd.id, "host": nd.host},
             {"actor_id": nd.collector_id, "actor_type": "agent"}, {"org_id": nd.org_id, "device_id": nd.device_id}, {"reason": "collector poll"})
    return {"id": nd.id, "reachable": reachable, "snmp_ok": nd.snmp_ok, "interfaces_up": nd.if_up, "interfaces_down": nd.if_down, "events": events}


def out(db: Session, nd: NetworkDevice, detail: bool = False) -> dict:
    dev, col = db.get(Device, nd.device_id), db.get(Device, nd.collector_id)
    data = {"id": nd.id, "device_id": nd.device_id, "name": dev.hostname if dev else nd.host, "host": nd.host, "port": nd.port,
            "device_kind": dev.device_type if dev else "network", "collector": {"id": nd.collector_id, "hostname": col.hostname if col else "?",
            "online": bool(col and col.status == "online")}, "snmp_version": nd.snmp_version, "vendor": nd.vendor, "model": nd.model,
            "sys_name": nd.sys_name, "location": nd.location, "contact": nd.contact, "uptime_s": nd.uptime_s, "reachable": nd.reachable,
            "snmp_ok": nd.snmp_ok, "latency_ms": nd.latency_ms, "interfaces_up": nd.if_up, "interfaces_down": nd.if_down,
            "last_error": nd.last_error, "last_polled_at": aware(nd.last_polled_at), "poll_interval_s": nd.poll_interval_s}
    if detail:
        data["interfaces"] = json.loads(nd.interfaces or "[]")
        data["neighbors"] = json.loads(nd.neighbors or "[]")
        data["config_backup"] = bool(nd.ssh_username)
        data["sys_descr"], data["sys_object_id"] = nd.sys_descr, nd.sys_object_id
    return data
