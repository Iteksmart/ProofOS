"""Admin: vault rotate/delete, and connecting any MCP server or HTTP API with encrypted, tenant-scoped credentials."""
from __future__ import annotations

import json

import httpx
import pytest

from app.api import connectors
from app.services import generic_connectors


def test_vault_rotate_delete_and_tenant_scope(auth_client):
    c, org_id, _ = auth_client
    s = c.post("/v1/secrets", json={"org_id": org_id, "name": "backup-api", "value": "first-value", "category": "api"}).json()
    from app.core.db import SessionLocal
    from app.models.models import Secret

    with SessionLocal() as db:
        stored = db.get(Secret, s["id"]).value_encrypted
    assert "first-value" not in stored  # encrypted at rest
    assert c.put(f"/v1/secrets/{s['id']}", json={"value": "second-value", "notes": "rotated quarterly"}).status_code == 200
    other = c.post("/v1/auth/bootstrap", json={"name": "Vault other tenant"}).json()
    oh = {"Authorization": f"Bearer {other['access_token']}"}
    assert c.put(f"/v1/secrets/{s['id']}", json={"value": "stolen"}, headers=oh).status_code == 404
    assert c.delete(f"/v1/secrets/{s['id']}", headers=oh).status_code == 404
    whats = [p["what"] for p in c.get("/v1/proof?limit=20").json()]
    assert "vault.secret.rotated" in whats
    assert c.delete(f"/v1/secrets/{s['id']}").status_code == 204
    assert "vault.secret.deleted" in [p["what"] for p in c.get("/v1/proof?limit=20").json()]
    assert all(x["id"] != s["id"] for x in c.get(f"/v1/secrets?org_id={org_id}").json())


def test_url_guard_blocks_internal_targets(monkeypatch):
    monkeypatch.delenv("PROOFOS_ALLOW_PRIVATE_CONNECTORS", raising=False)
    for bad in ("http://example.com/mcp", "https://127.0.0.1/mcp", "https://10.0.0.5/api", "https://169.254.169.254/latest", "https://localhost/x"):
        with pytest.raises(ValueError):
            generic_connectors.check_url(bad)
    monkeypatch.setenv("PROOFOS_ALLOW_PRIVATE_CONNECTORS", "1")
    assert generic_connectors.check_url("https://10.0.0.5/api") == "https://10.0.0.5/api"  # self-hosted opt-in
    with pytest.raises(ValueError):
        generic_connectors.check_header("X-Key\r\nInjected")


def _mcp_server(request: httpx.Request) -> httpx.Response:
    assert request.headers["authorization"] == "Bearer mcp-secret-token"
    body = json.loads(request.content)
    if body.get("method") == "initialize":
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"serverInfo": {"name": "Acme Tools", "version": "2.1"}}},
                              headers={"mcp-session-id": "s-1"})
    if body.get("method") == "tools/list":
        assert request.headers["mcp-session-id"] == "s-1"
        sse = 'event: message\ndata: {"jsonrpc":"2.0","id":2,"result":{"tools":[{"name":"create_ticket"},{"name":"lookup_user"}]}}\n\n'
        return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
    return httpx.Response(202)


def test_mcp_and_http_connectors(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    monkeypatch.setenv("PROOFOS_ALLOW_PRIVATE_CONNECTORS", "1")  # no DNS in tests
    bad = c.post("/v1/connectors", json={"kind": "mcp_server", "name": "Plain HTTP", "settings": {"url": "http://tools.acme.com/mcp"}})
    assert bad.status_code == 422 and "https" in bad.json()["detail"]
    mcp = c.post("/v1/connectors", json={"kind": "mcp_server", "name": "Acme tools", "settings": {"url": "https://tools.acme.com/mcp", "token": "mcp-secret-token"}})
    assert mcp.status_code == 201, mcp.text
    assert "mcp-secret-token" not in mcp.text and mcp.json()["has_credentials"] is True  # never sent back
    monkeypatch.setattr(connectors, "TRANSPORT", httpx.MockTransport(_mcp_server))
    tested = c.post(f"/v1/connectors/{mcp.json()['id']}/test").json()
    assert tested["last_status"] == "ok" and tested["last_message"] == "Connected to Acme Tools 2.1: 2 tools (create_ticket, lookup_user)."

    api = c.post("/v1/connectors", json={"kind": "http_api", "name": "Backup vendor", "settings": {
        "base_url": "https://api.backup.example", "api_key": "k-123", "auth_header": "X-Api-Key", "auth_scheme": "none", "test_path": "/v1/status"}}).json()
    seen = {}

    def vendor(request):
        seen["key"], seen["path"] = request.headers.get("x-api-key"), request.url.path
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(connectors, "TRANSPORT", httpx.MockTransport(vendor))
    assert c.post(f"/v1/connectors/{api['id']}/test").json()["last_status"] == "ok"
    assert seen == {"key": "k-123", "path": "/v1/status"}
    monkeypatch.setattr(connectors, "TRANSPORT", httpx.MockTransport(lambda r: httpx.Response(401)))
    assert c.post(f"/v1/connectors/{api['id']}/test").status_code == 502

    other = c.post("/v1/auth/bootstrap", json={"name": "Connector other tenant"}).json()
    assert c.post(f"/v1/connectors/{api['id']}/test", headers={"Authorization": f"Bearer {other['access_token']}"}).status_code == 404
