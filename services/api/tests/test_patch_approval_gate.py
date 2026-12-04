"""P0 safety regression: an unreviewed patch can never be deployed, from any caller."""
from __future__ import annotations

import pytest


def _device_and_patch(client, org_id: int, name: str = "openssl") -> tuple[dict, dict]:
    device = client.post("/v1/devices", json={"org_id": org_id, "hostname": f"gate-{name}", "os": "Ubuntu 24.04"}).json()
    patch = client.post("/v1/patches", json={"org_id": org_id, "device_id": device["id"], "name": name}).json()
    return device, patch


def _jobs_for(client, org_id: int, patch_id: int) -> tuple[int, int]:
    from app.core.db import SessionLocal
    from app.models.models import Script, ScriptRun

    with SessionLocal() as db:
        scripts = db.query(Script).filter(Script.org_id == org_id, Script.name == f"patch-deploy:{patch_id}").count()
        runs = db.query(ScriptRun).join(Script, Script.id == ScriptRun.script_id).filter(
            Script.org_id == org_id, Script.name == f"patch-deploy:{patch_id}").count()
    return scripts, runs


def test_deploy_pending_patch_returns_409_and_creates_no_job(auth_client):
    client, org_id, _ = auth_client
    device, patch = _device_and_patch(client, org_id)
    assert _jobs_for(client, org_id, patch["id"]) == (0, 0)

    response = client.post(f"/v1/patches/{patch['id']}/deploy", json={})

    assert response.status_code == 409
    assert response.json()["detail"] == "Patch must be approved before deployment"
    assert _jobs_for(client, org_id, patch["id"]) == (0, 0)
    assert client.get(f"/v1/patches?org_id={org_id}&device_id={device['id']}").json()[0]["status"] == "pending"


def test_service_layer_gate_blocks_direct_callers(auth_client):
    """Even a caller that skips the route cannot queue an unapproved deployment."""
    from app.core.db import SessionLocal
    from app.models.models import Device, Patch
    from app.services import patching

    client, org_id, _ = auth_client
    device, patch = _device_and_patch(client, org_id, "curl")

    with SessionLocal() as db:
        with pytest.raises(patching.PatchDeploymentError, match="must be approved"):
            patching.deploy_one(db, db.get(Device, device["id"]), db.get(Patch, patch["id"]), {"actor_id": "test"})

    assert _jobs_for(client, org_id, patch["id"]) == (0, 0)


def test_approve_endpoint_is_idempotent_and_enables_deploy(auth_client):
    client, org_id, _ = auth_client
    device, patch = _device_and_patch(client, org_id, "vim")

    first = client.patch(f"/v1/patches/{patch['id']}/approve")
    assert first.status_code == 200, first.text
    approved = first.json()
    assert approved["approval"] == "approved"
    assert approved["approved_at"] and approved["approved_by"]

    second = client.patch(f"/v1/patches/{patch['id']}/approve")
    assert second.status_code == 200
    assert second.json()["approval"] == "approved"
    assert second.json()["approved_at"] == approved["approved_at"]  # idempotent, not re-stamped

    deployed = client.post(f"/v1/patches/{patch['id']}/deploy", json={})
    assert deployed.status_code == 200, deployed.text
    assert deployed.json()["status"] == "deploying"
    scripts, runs = _jobs_for(client, org_id, patch["id"])
    assert (scripts, runs) == (1, 1)
    assert client.get(f"/v1/patches?org_id={org_id}&device_id={device['id']}").json()[0]["status"] == "deploying"
