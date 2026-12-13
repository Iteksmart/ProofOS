"""NetFlow totals from collectors: store each window, keep a week, and answer "what is using the link?"."""
from __future__ import annotations

import collections
import datetime as dt
import json

from sqlalchemy.orm import Session

from app.models.models import FlowWindow, NetworkDevice

KEEP_DAYS = 7
MAX_PER_DEVICE = 2100  # a week of five-minute windows, with room
PROTOCOLS = {1: "ICMP", 6: "TCP", 17: "UDP", 47: "GRE", 50: "ESP"}


def _n(v) -> int:
    return min(max(v, 0), 2**62) if isinstance(v, int) else 0


def ingest(db: Session, nd: NetworkDevice, summary: dict) -> int:
    now = dt.datetime.now(dt.timezone.utc)
    recent = db.query(FlowWindow.id).filter(FlowWindow.network_device_id == nd.id, FlowWindow.created_at >= now - dt.timedelta(hours=1)).count()
    if recent >= 30:  # a collector sends twelve an hour
        return 0
    top = [{"src": str(c.get("src", ""))[:45], "dst": str(c.get("dst", ""))[:45], "proto": _n(c.get("proto")) % 256, "port": _n(c.get("port")) % 65536,
            "bytes": _n(c.get("bytes")), "flows": _n(c.get("flows"))} for c in (summary.get("top") or [])[:100] if isinstance(c, dict)]
    db.add(FlowWindow(org_id=nd.org_id, network_device_id=nd.id, bytes=_n(summary.get("bytes")), flows=_n(summary.get("flows")), top=json.dumps(top)))
    db.flush()  # so the hourly limit counts windows added in this same request
    db.query(FlowWindow).filter(FlowWindow.network_device_id == nd.id, FlowWindow.created_at < now - dt.timedelta(days=KEEP_DAYS)).delete(synchronize_session=False)
    old = db.query(FlowWindow.id).filter(FlowWindow.network_device_id == nd.id).order_by(FlowWindow.id.desc()).offset(MAX_PER_DEVICE).all()
    if old:
        db.query(FlowWindow).filter(FlowWindow.id.in_([i for (i,) in old])).delete(synchronize_session=False)
    return 1


def summary(db: Session, nd: NetworkDevice, hours: int) -> dict:
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)
    rows = db.query(FlowWindow).filter(FlowWindow.network_device_id == nd.id, FlowWindow.created_at >= since).all()
    talkers: collections.Counter = collections.Counter()
    services: collections.Counter = collections.Counter()
    pairs: collections.Counter = collections.Counter()
    for r in rows:
        for c in json.loads(r.top):
            service = f"{PROTOCOLS.get(c['proto'], c['proto'])}/{c['port']}" if c["port"] else str(PROTOCOLS.get(c["proto"], c["proto"]))
            talkers[c["src"]] += c["bytes"]
            services[service] += c["bytes"]
            pairs[(c["src"], c["dst"], service)] += c["bytes"]
    return {"hours": hours, "windows": len(rows), "bytes": sum(r.bytes for r in rows), "flows": sum(r.flows for r in rows),
            "talkers": [{"address": a, "bytes": b} for a, b in talkers.most_common(10)],
            "services": [{"service": s, "bytes": b} for s, b in services.most_common(10)],
            "conversations": [{"src": k[0], "dst": k[1], "service": k[2], "bytes": b} for k, b in pairs.most_common(10)]}
