"""Viewers and auditors can change nothing: every change endpoint is tried, so a new one cannot slip through."""
from __future__ import annotations

import re

import pytest
from fastapi.routing import APIRoute

from app.core import security
from app.main import app


def _routes(items, prefix=""):
    for r in items:
        if isinstance(r, APIRoute):
            yield prefix + r.path, r
        elif hasattr(r, "original_router"):
            yield from _routes(r.original_router.routes, prefix + getattr(r.include_context, "prefix", ""))
        elif hasattr(r, "routes"):
            yield from _routes(r.routes, prefix + getattr(r, "prefix", ""))


def _calls(dep):
    yield dep.call
    for d in dep.dependencies:
        yield from _calls(d)


def _signed_in_changes():
    """(method, path) for every change endpoint that signs a person in."""
    for path, route in _routes(app.routes):
        if any(c is security.get_current_user for c in _calls(route.dependant)):
            for method in route.methods - {"GET", "HEAD", "OPTIONS"}:
                yield method, re.sub(r"\{[^}]+\}", "1", path)


def _login(c, org_id, role):
    email, pw = f"{role}@e2e-test.dev", "Read-only-pass-123"
    assert c.post("/v1/auth/users", json={"org_id": org_id, "email": email, "password": pw, "role": role}).status_code == 201
    return {"Authorization": f"Bearer {c.post('/v1/auth/login', json={'email': email, 'password': pw}).json()['access_token']}"}


@pytest.mark.parametrize("role", ["viewer", "auditor"])
def test_read_only_roles_are_refused_on_every_change_endpoint(auth_client, role):
    c, org_id, _ = auth_client
    h = _login(c, org_id, role)
    tried, let_through = 0, []
    for method, path in sorted(set(_signed_in_changes())):
        if security._READ_ONLY_MAY.match(path):
            continue
        r = c.request(method, path, headers=h, json={})
        tried += 1
        # a plan gate or a body error may answer first, but nothing may succeed or reach a lookup
        if r.status_code not in {401, 402, 403, 422}:
            let_through.append((method, path, r.status_code))
    assert tried > 100 and let_through == []


def test_engineers_cannot_change_sign_on_or_write_ledger_records(auth_client):
    c, org_id, _ = auth_client
    h = _login(c, org_id, "engineer")
    assert c.post("/v1/proof/emit", headers=h, json={"what": "fake.event", "payload": {}}).status_code == 403
    r = c.post(f"/v1/sso/config?org_id={org_id}", headers=h, json={"provider": "oidc", "entity_id": "x"})
    assert r.status_code in {402, 403}
