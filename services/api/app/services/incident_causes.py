"""What probably caused an incident, ranked from what ProofOS recorded.

No model is involved. Each candidate is a rule that matched, and carries the fact that matched it:
a switch in the same place failing, something these computers depend on failing first, a device
configuration or an approved change just before, or a job that ran on these computers just before.
Each also carries what to check next to confirm or rule it out.
"""
from __future__ import annotations

import datetime as dt
import json

from sqlalchemy.orm import Session

from app.models.models import (Alert, AlertIncident, ChangeRequest, Device, NetworkConfig, NetworkDevice, Script, ScriptRun,
                               ServiceDependency, ServiceNode)

NETWORK_FAILURES = {"network.unreachable": "stopped responding", "network.link_down": "reported a port going down",
                    "network.restarted": "restarted", "network.interface": "had a port go down"}
LIMIT = 5


def _aware(t: dt.datetime | None) -> dt.datetime | None:
    return t if t is None or t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def _span(delta: dt.timedelta) -> str:
    minutes = int(abs(delta.total_seconds()) // 60)
    if minutes < 1:
        return "less than a minute"
    if minutes < 120:
        return f"{minutes} {'minute' if minutes == 1 else 'minutes'}"
    hours = minutes // 60
    return f"{hours} hours" if hours < 48 else f"{hours // 24} days"


def _when(at: dt.datetime, first: dt.datetime) -> str:
    return f"{_span(at - first)} {'before' if at <= first else 'after'} the first alert"


def _cause(score: int, title: str, why: str, at: dt.datetime, checks: list[str]) -> dict:
    label = "Likely" if score >= 75 else "Possible" if score >= 50 else "Worth checking"
    return {"score": score, "confidence": label, "title": title[:300], "why": why[:500], "at": at, "checks": [x[:300] for x in checks]}


def _same_place(incident: AlertIncident, device: Device, affected: list[Device]) -> bool:
    kind, _, raw = incident.scope.partition(":")
    if kind == "site":
        return device.site_id == int(raw)
    if kind == "customer":
        return device.customer_id == int(raw)
    return bool(affected) and affected[0].customer_id is not None and device.customer_id == affected[0].customer_id


def _short(name: str) -> str:
    return (name or "").strip().lower().split(".")[0]


def rank(db: Session, incident: AlertIncident) -> list[dict]:
    org = incident.org_id
    alerts = db.query(Alert).filter(Alert.incident_id == incident.id, Alert.org_id == org).all()
    if not alerts:
        return []
    first = min(_aware(a.created_at) for a in alerts)
    ids = {a.device_id for a in alerts if a.device_id}
    affected = db.query(Device).filter(Device.org_id == org, Device.id.in_(ids)).all() if ids else []
    names = {d.id: d.hostname for d in affected}
    hosts = {_short(d.hostname) for d in affected}
    found: list[dict] = []
    seen_devices: set[int] = set()

    # 1. network equipment in the same place that failed around the time it started
    network = db.query(NetworkDevice, Device).join(Device, Device.id == NetworkDevice.device_id).filter(
        NetworkDevice.org_id == org, Device.org_id == org).all()
    local = [(nd, d) for nd, d in network if _same_place(incident, d, affected) or d.id in ids]
    by_device = {d.id: (nd, d) for nd, d in local}
    if by_device:
        failures = db.query(Alert).filter(Alert.org_id == org, Alert.device_id.in_(by_device), Alert.kind.in_(NETWORK_FAILURES),
            Alert.created_at >= first - dt.timedelta(minutes=30), Alert.created_at <= first + dt.timedelta(minutes=10)).order_by(Alert.created_at).all()
        for a in failures:
            if a.device_id in seen_devices:
                continue
            seen_devices.add(a.device_id)
            nd, d = by_device[a.device_id]
            try:
                neighbours = {_short(str(n.get("remote_name", ""))) for n in json.loads(nd.neighbors or "[]")}
            except (ValueError, AttributeError, TypeError):
                neighbours = set()
            linked = sorted((hosts & neighbours) - {""})
            at = _aware(a.created_at)
            why = f"It {NETWORK_FAILURES[a.kind]} {_when(at, first)}."
            if linked:
                score, why = 90, why + f" {len(linked)} of the affected computers {'is' if len(linked) == 1 else 'are'} plugged into it."
            else:
                score, why = (80 if at <= first else 60), why + " It is at the same location as the affected computers."
            port = (f"On {d.hostname} under Network devices, look at the ports to {', '.join(linked[:5])}." if linked
                    else f"Confirm the affected computers actually connect through {d.hostname}. ProofOS has no record of a direct link.")
            found.append(_cause(score, d.hostname, why, at, [f"Is {d.hostname} answering now? Check its power and uplink if not.", port]))

        # 2. its configuration changed beforehand
        nd_ids = {nd.id: d for nd, d in local}
        changes = db.query(NetworkConfig).filter(NetworkConfig.org_id == org, NetworkConfig.network_device_id.in_(nd_ids), NetworkConfig.status == "success",
            NetworkConfig.finished_at >= first - dt.timedelta(hours=24), NetworkConfig.finished_at <= first).all()
        for c in changes:
            if not (c.lines_added or c.lines_removed):
                continue
            earlier = db.query(NetworkConfig.id).filter(NetworkConfig.network_device_id == c.network_device_id, NetworkConfig.status == "success", NetworkConfig.id < c.id).first()
            if earlier is None:
                continue  # a first backup is not a change
            at = _aware(c.finished_at)
            found.append(_cause(75 if first - at <= dt.timedelta(hours=2) else 50, f"Configuration change on {nd_ids[c.network_device_id].hostname}",
                f"A backup {_when(at, first)} found {c.lines_added} lines added and {c.lines_removed} removed. The change itself may be older than the backup.", at,
                [f"Compare the last two configuration backups of {nd_ids[c.network_device_id].hostname} under Network devices.",
                 "Ask who made the edit. If it lines up, restore the earlier lines on the device."]))

    # 3. something these computers depend on alerted first
    if ids:
        edges: dict[int, list[int]] = {}
        for e in db.query(ServiceDependency).filter(ServiceDependency.org_id == org):
            edges.setdefault(e.source_id, []).append(e.target_id)
        nodes = {n.id: n for n in db.query(ServiceNode).filter(ServiceNode.org_id == org)}
        queue = [n.id for n in nodes.values() if n.device_id in ids]
        reached: set[int] = set()
        while queue:
            for nxt in edges.get(queue.pop(), []):
                if nxt not in reached:
                    reached.add(nxt)
                    queue.append(nxt)
        upstream = {nodes[i].device_id: nodes[i].name for i in reached if i in nodes and nodes[i].device_id}
        if upstream:
            rows = db.query(Alert).filter(Alert.org_id == org, Alert.device_id.in_(upstream), Alert.severity.in_(("warning", "critical")),
                Alert.created_at >= first - dt.timedelta(minutes=60), Alert.created_at <= first + dt.timedelta(minutes=10)).order_by(Alert.created_at).all()
            for a in rows:
                if a.device_id in seen_devices:
                    continue
                seen_devices.add(a.device_id)
                at = _aware(a.created_at)
                found.append(_cause(85 if at <= first else 55, upstream[a.device_id],
                    f"The affected computers depend on it, and it raised \u201c{a.message[:200]}\u201d {_when(at, first)}.", at,
                    [f"Has the alert on {upstream[a.device_id]} cleared?",
                     f"Fix {upstream[a.device_id]} first, then see whether the alerts on the computers that depend on it clear."]))

    # 4. an implemented change request that names these computers
    if ids:
        for ch in db.query(ChangeRequest).filter(ChangeRequest.org_id == org, ChangeRequest.implemented_at >= first - dt.timedelta(hours=48), ChangeRequest.implemented_at <= first):
            try:
                touched = ids & {int(x) for x in json.loads(ch.device_ids or "[]")}
            except (ValueError, TypeError):
                continue
            if touched:
                at = _aware(ch.implemented_at)
                found.append(_cause(75 if first - at <= dt.timedelta(hours=6) else 50, f"Change: {ch.title}",
                    f"It was carried out {_when(at, first)} and covers {', '.join(sorted(names[i] for i in touched if i in names)[:5])}.", at,
                    ["Compare what the change altered with what is failing now.",
                     f"Its rollback plan: {ch.rollback_plan.strip()}" if (ch.rollback_plan or "").strip() else "No rollback plan was recorded for this change."]))

    # 5. jobs that ran on these computers beforehand: scripts, updates, installs
    if ids:
        runs = (db.query(ScriptRun, Script.name).join(Script, Script.id == ScriptRun.script_id)
                .filter(ScriptRun.org_id == org, Script.org_id == org, ScriptRun.device_id.in_(ids),
                        ScriptRun.completed_at >= first - dt.timedelta(hours=24), ScriptRun.completed_at <= first).all())
        jobs: dict[str, list[ScriptRun]] = {}
        for run, name in runs:
            jobs.setdefault(name, []).append(run)
        for name, group in jobs.items():
            at = max(_aware(r.completed_at) for r in group)
            gap = first - at
            score = 65 if gap <= dt.timedelta(hours=1) else 45 if gap <= dt.timedelta(hours=6) else 25
            failed = sum(1 for r in group if r.exit_code not in (None, 0))
            where = sorted({names[r.device_id] for r in group if r.device_id in names})
            place = where[0] if len(where) == 1 else f"{len(where)} of the affected computers"
            why = f"It finished on {place} {_when(at, first)}."
            if failed:
                score, why = score + 5, why + f" It failed {failed} {'time' if failed == 1 else 'times'}."
            found.append(_cause(score, f"Job: {name}", why, at,
                [f"Read the output of \u201c{name}\u201d on {place} for errors." if failed else f"Read what \u201c{name}\u201d changed on {place}.",
                 "Did the same job run on computers that are fine? If so, it is less likely to be the cause."]))

    found.sort(key=lambda c: (-c["score"], c["at"]))
    return found[:LIMIT]
