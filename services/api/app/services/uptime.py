"""How reachable a client's monitored computers and services were during a month.

Read straight from the checks ProofOS ran. Availability is the share of checks that passed, and an outage is a
run of failed checks, measured from the first failure to the next pass. A check that could not run counts as
a failure. Outages shorter than the gap between checks can be missed, and the report says so.
"""
from __future__ import annotations

import datetime as dt
import math

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.models import MonitorCheck

FAILED = ("critical", "unknown")
LIMIT = 40
KINDS = {"ping": "Ping", "tcp": "Port", "http": "Website", "snmp": "SNMP"}


def _aware(t):
    return t.replace(tzinfo=dt.timezone.utc) if t is not None and t.tzinfo is None else t


def _pct(ok: int, total: int) -> float:
    """Never rounds a month with failures up to 100."""
    value = math.floor(10000 * ok / total) / 100
    return min(value, 99.99) if ok < total else 100.0


def _minutes(seconds: float) -> int:
    return max(1, round(seconds / 60)) if seconds > 0 else 0


def _p95(db: Session, base, total: int) -> int | None:
    row = (db.query(MonitorCheck.latency_ms).filter(*base, MonitorCheck.status.notin_(FAILED), MonitorCheck.latency_ms > 0)
           .order_by(MonitorCheck.latency_ms).all())
    values = [v for (v,) in row]
    return round(values[min(len(values) - 1, int(len(values) * 0.95))]) if values else None


def build(db: Session, org_id: int, devices: dict[int, str], start: dt.datetime, end: dt.datetime) -> dict:
    empty = {"overall": None, "targets": [], "truncated": False,
             "note": "No uptime monitors cover this client's computers yet, so there is nothing to report on availability."}
    if not devices:
        return empty
    window = (MonitorCheck.org_id == org_id, MonitorCheck.device_id.in_(devices), MonitorCheck.created_at >= start, MonitorCheck.created_at < end)
    groups = (db.query(MonitorCheck.device_id, MonitorCheck.kind, MonitorCheck.target, func.count(MonitorCheck.id),
                       func.sum(func.cast(MonitorCheck.status.notin_(FAILED), MonitorCheck.id.type)), func.min(MonitorCheck.created_at), func.max(MonitorCheck.created_at))
              .filter(*window).group_by(MonitorCheck.device_id, MonitorCheck.kind, MonitorCheck.target)
              .order_by(MonitorCheck.device_id, MonitorCheck.kind, MonitorCheck.target).all())
    if not groups:
        return empty
    targets, checks, passed, outages, downtime, shortest_gap = [], 0, 0, 0, 0.0, None
    for device_id, kind, target, total, ok, first, last in groups[:LIMIT]:
        ok = int(ok or 0)
        base = (*window, MonitorCheck.device_id == device_id, MonitorCheck.kind == kind, MonitorCheck.target == target)
        down_at, runs, ongoing = None, [], False
        for at, status in db.query(MonitorCheck.created_at, MonitorCheck.status).filter(*base).order_by(MonitorCheck.created_at, MonitorCheck.id).yield_per(1000):
            at = _aware(at)
            if status in FAILED:
                down_at = down_at or at
            elif down_at is not None:
                runs.append((at - down_at).total_seconds())
                down_at = None
        if down_at is not None:
            runs.append((_aware(last) - down_at).total_seconds())
            ongoing = True
        span = (_aware(last) - _aware(first)).total_seconds()
        gap = span / (total - 1) if total > 1 else None
        checks, passed, outages, downtime = checks + total, passed + ok, outages + len(runs), downtime + sum(runs)
        targets.append({"name": f"{devices[device_id]}: {KINDS.get(kind, kind)} {target}".strip()[:200], "checks": total, "availability": _pct(ok, total),
                        "p95_ms": _p95(db, base, total), "outages": len(runs), "longest_outage_minutes": _minutes(max(runs, default=0)),
                        "downtime_minutes": _minutes(sum(runs)), "still_down": ongoing, "minutes_between_checks": round(gap / 60, 1) if gap else None})
    targets.sort(key=lambda t: (t["availability"], t["name"].lower()))
    cut = len(groups) > LIMIT
    return {"overall": {"checks": checks, "availability": _pct(passed, checks), "outages": outages, "downtime_minutes": _minutes(downtime), "targets": len(targets)},
            "targets": targets, "truncated": cut,
            "note": "Availability is the share of checks that passed. An outage runs from the first failed check to the next passing one, "
                    "so one shorter than the time between checks can be missed. A check that could not run counts as a failure."}
