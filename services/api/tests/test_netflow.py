"""Flow totals: the collector gets its exporter list, reports windows, and the summary adds them up."""
from __future__ import annotations

from app.core.db import SessionLocal
from app.models.models import Device, NetworkDevice
from app.services import flows


def test_flow_windows_are_summed_and_limited(auth_client):
    c, org_id, _ = auth_client
    db = SessionLocal()
    try:
        box = Device(org_id=org_id, hostname="edge")
        db.add(box)
        db.commit()
        nd = NetworkDevice(org_id=org_id, device_id=box.id, collector_id=box.id, host="192.0.2.1")
        db.add(nd)
        db.commit()
        top = [{"src": "10.0.0.5", "dst": "1.1.1.1", "proto": 17, "port": 53, "bytes": 400, "flows": 2}]
        assert flows.ingest(db, nd, {"bytes": 500, "flows": 3, "top": top}) == 1
        assert flows.ingest(db, nd, {"bytes": 100, "flows": 1, "top": top}) == 1
        db.commit()
        nd_id = nd.id
        r = c.get(f"/v1/network-devices/{nd_id}/flows").json()
        assert r["bytes"] == 600 and r["flows"] == 4
        assert r["conversations"] == [{"src": "10.0.0.5", "dst": "1.1.1.1", "service": "UDP/53", "bytes": 800}]
        assert sum(flows.ingest(db, nd, {"bytes": 1, "flows": 1}) for _ in range(40)) == 28  # 30 an hour at most
        assert c.get("/v1/network-devices/99999/flows").status_code == 404
    finally:
        db.close()
