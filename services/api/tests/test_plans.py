"""Plans: price quotes, endpoint limits, feature gates, upgrade requests and who may change a plan."""
from __future__ import annotations

from app.services import plans


def _set_plan(org_id: int, plan: str) -> None:
    from app.core.db import SessionLocal
    from app.models.models import Org

    with SessionLocal() as db:
        db.get(Org, org_id).plan = plan
        db.commit()


def test_quotes():
    assert plans.quote("essentials", 10)["monthly"] == 99.0 and plans.quote("essentials", 10)["minimum_applied"]
    q = plans.quote("professional", 250)
    assert q["monthly"] == 1250.0 and q["yearly"] == 15000.0 and q["volume_discount_percent"] == 0
    assert plans.quote("professional", 250, annual=True)["yearly"] == 12500.0  # ten months for twelve
    big = plans.quote("assured", 2000)
    assert big["volume_discount_percent"] == 20 and big["monthly"] == 12000.0 and big["effective_per_endpoint"] == 6.0
    assert plans.quote("community", 25)["monthly"] == 0.0
    cat = plans.catalogue()
    assert [p["key"] for p in cat["plans"]] == ["community", "essentials", "professional", "assured"]
    assert cat["renewal_cap_percent"] == 5 and cat["monthly_minimum"] == 99.0
    keys = {p["key"]: {f["key"] for f in p["features"]} for p in cat["plans"]}
    assert "telemetry" not in keys["professional"] and "telemetry" in keys["assured"] and "psa" not in keys["essentials"]
    # 15 Dec 2026: basic SSO and compliance reports are Professional; timestamps and telemetry stay Assured.
    assert {"sso", "compliance"} <= keys["professional"] and not {"sso", "compliance"} & keys["essentials"]
    assert "timestamps" not in keys["professional"] and "timestamps" in keys["assured"]


def test_sso_and_compliance_on_professional_timestamps_on_assured(auth_client):
    c, org_id, _ = auth_client
    cfg = {"provider": "okta", "entity_id": "https://idp.example.test/x", "metadata_url": "https://idp.example.test/meta"}
    _set_plan(org_id, "essentials")
    assert c.post(f"/v1/sso/config?org_id={org_id}", json=cfg).status_code == 402
    assert c.get(f"/v1/audits?org_id={org_id}").status_code == 402
    _set_plan(org_id, "professional")
    assert c.post(f"/v1/sso/config?org_id={org_id}", json=cfg).status_code == 200
    assert c.get(f"/v1/audits?org_id={org_id}").status_code == 200 and c.get(f"/v1/reports?org_id={org_id}").status_code != 402
    locked = c.get(f"/v1/anchors?org_id={org_id}")
    assert locked.status_code == 402 and "Assured" in locked.json()["detail"] and c.get("/v1/telemetry/services").status_code == 402
    _set_plan(org_id, "assured")
    assert c.get(f"/v1/anchors?org_id={org_id}").status_code == 200


def test_gates_and_limits(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    assert c.get("/v1/plans/current").json()["plan"] == "assured"  # default keeps every feature
    _set_plan(org_id, "essentials")

    locked = c.get("/v1/telemetry/services")
    assert locked.status_code == 402 and "needs the Assured plan" in locked.json()["detail"]
    assert c.get("/v1/customers").status_code == 402
    assert c.get("/v1/posture").status_code == 402
    assert c.get(f"/v1/devices?org_id={org_id}").status_code == 200  # core RMM stays open
    assert c.get("/v1/software/catalog").status_code == 200
    assert c.get("/v1/plans/catalogue").status_code == 200

    _set_plan(org_id, "community")
    for i in range(25):
        assert c.post("/v1/devices", json={"org_id": org_id, "hostname": f"cap-{i}", "os": "Linux"}).status_code in (200, 201)
    over = c.post("/v1/devices", json={"org_id": org_id, "hostname": "cap-26", "os": "Linux"})
    assert over.status_code == 402 and "up to 25 endpoints" in over.json()["detail"]
    current = c.get("/v1/plans/current").json()
    assert current["endpoints"] == 25 and current["endpoint_limit"] == 25 and current["features"]["rmm"] and not current["features"]["psa"]

    # Customers cannot change their own plan; they request it.
    assert c.put("/v1/plans/current", json={"plan": "assured", "reason": "self upgrade"}).status_code == 403
    req = c.post("/v1/plans/upgrade-request", json={"plan": "professional", "note": "We need the portal"})
    assert req.status_code == 202 and req.json()["quote"]["monthly"] == 125.0
    assert any(t["title"] == "Plan upgrade request: Professional" for t in c.get(f"/v1/tickets?org_id={org_id}").json())

    from app.core.db import SessionLocal
    from app.models.models import User

    with SessionLocal() as db:
        email = db.query(User).filter(User.org_id == org_id).first().email
    monkeypatch.setenv("PROOFOS_PLATFORM_ADMINS", email)
    changed = c.put("/v1/plans/current", json={"plan": "assured", "reason": "contract signed"})
    assert changed.status_code == 200 and changed.json()["plan"] == "assured"
    assert c.get("/v1/telemetry/services").status_code == 200
    assert "plan.changed" in [p["what"] for p in c.get("/v1/proof?limit=50").json()]


def test_public_routes_are_not_gated(auth_client):
    c, org_id, _ = auth_client
    _set_plan(org_id, "community")
    # The customer portal authenticates with its own token, not a staff bearer token.
    assert c.get("/v1/portal/me", headers={"X-Portal-Token": "nope", "Authorization": ""}).status_code == 401


def test_free_trial_shows_sso_and_compliance_but_not_timestamps(auth_client):
    import datetime as dt

    from app.core.db import SessionLocal
    from app.models.models import Org

    c, org_id, _ = auth_client
    _set_plan(org_id, "community")
    before = c.get("/v1/plans/current").json()["features"]
    assert not before["sso"] and not before["compliance"]
    with SessionLocal() as db:
        db.get(Org, org_id).trial_ends_at = dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=3)
        db.commit()
    during = c.get("/v1/plans/current").json()
    assert during["features"]["sso"] and during["features"]["compliance"] and not during["features"]["timestamps"]
    assert during["trial"]["active"]
