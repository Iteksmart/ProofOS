"""24/7 security monitoring: alerts come from new facts, never repeat, and reviews skip when nothing changed."""
from __future__ import annotations

import copy

from app.services import security_ai, security_monitor

BASE = {"scope": "fleet", "endpoint_count": 2, "endpoints": [{"name": "web-01"}, {"name": "fin-07"}],
        "posture_failures": [], "open_vulnerabilities": [], "open_alerts": [], "missing_important_patches": [],
        "exposed_services": [], "active_directory": None}


def test_signals_are_stable_facts():
    facts = copy.deepcopy(BASE)
    facts["open_vulnerabilities"] = [
        {"id": "USN-1", "package": "openssl", "severity": "medium", "endpoints": ["web-01"], "actively_exploited": True},
        {"id": "USN-2", "package": "curl", "severity": "critical", "endpoints": ["fin-07"], "actively_exploited": False},
        {"id": "USN-3", "package": "vim", "severity": "low", "endpoints": ["fin-07"], "actively_exploited": False}]
    facts["posture_failures"] = [{"endpoint": "fin-07", "failing": ["Disk encryption"]}]
    facts["exposed_services"] = [{"ip": "10.0.0.5", "hostname": "", "services": ["rdp", "http"]}]
    keys = {s["key"]: s["severity"] for s in security_monitor.signals(facts)}
    assert keys == {"kev:USN-1:openssl:web-01": "critical", "vuln:USN-2:curl:fin-07": "high",
                    "posture:fin-07:Disk encryption": "high", "exposed:10.0.0.5:rdp": "high"}  # low vuln and http left out


def test_review_alerts_once_per_new_risk_and_skips_unchanged(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    c.post("/v1/devices", json={"org_id": org_id, "hostname": "web-01", "os": "Linux"})
    monkeypatch.setattr("app.services.llm.get_llm_client", lambda *a, **k: None)  # rule-based review in tests
    facts = copy.deepcopy(BASE)
    monkeypatch.setattr(security_ai, "gather", lambda db, org, device_id=None: copy.deepcopy(facts))

    from app.core.db import SessionLocal
    from app.models.models import Alert

    with SessionLocal() as db:
        first = security_monitor.review(db, org_id)
        assert first is not None and first.risk_level == "low"
        assert security_monitor.review(db, org_id) is None  # nothing changed, reviewed under a day ago

        facts["open_vulnerabilities"] = [{"id": "USN-9", "package": "openssl", "severity": "high", "endpoints": ["web-01"],
                                          "fixed_in": "3.0.14", "summary": "", "actively_exploited": True}]
        second = security_monitor.review(db, org_id)
        assert [s["key"] for s in security_monitor.out(second)["new_signals"]] == ["kev:USN-9:openssl:web-01"]
        alerts = db.query(Alert).filter(Alert.org_id == org_id, Alert.kind == "security").all()
        assert len(alerts) == 1 and alerts[0].severity == "critical" and "exploited in the wild" in alerts[0].message
        assert alerts[0].device_id is not None  # linked to the endpoint

        facts["posture_failures"] = [{"endpoint": "web-01", "failing": ["Firewall"]}]
        third = security_monitor.review(db, org_id)
        assert [s["key"] for s in security_monitor.out(third)["new_signals"]] == ["posture:web-01:Firewall"]  # the KEV one is not new again
        assert db.query(Alert).filter(Alert.org_id == org_id, Alert.kind == "security").count() == 2

    status = c.get("/v1/ai/security/monitor").json()
    assert status["enabled"] is True and status["latest"]["id"] == third.id and len(status["history"]) == 3
    assert status["latest"]["findings"] and status["latest"]["signals"]
    whats = [p["what"] for p in c.get("/v1/proof?limit=40").json()]
    assert whats.count("security.monitor.reviewed") == 3

    manual = c.post("/v1/ai/security/assess", json={}).json()
    assert manual["review_id"] and manual["new_signals"] == [] and manual["counts"]["actively_exploited"] == 1


def test_only_protected_workspaces_are_monitored(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    c.post("/v1/devices", json={"org_id": org_id, "hostname": "mon-01", "os": "Linux"})
    from app.core.db import SessionLocal
    from app.models.models import Org

    with SessionLocal() as db:
        assert org_id in security_monitor.protected_orgs(db)  # default plan includes security
        db.get(Org, org_id).plan = "essentials"
        db.commit()
        assert org_id not in security_monitor.protected_orgs(db)
    status = c.get("/v1/ai/security/monitor").json()
    assert status["enabled"] is False and status["plan_needed"] == "Professional"
