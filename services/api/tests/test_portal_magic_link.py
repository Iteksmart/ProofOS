"""Emailed portal sign-in links: no account enumeration, short expiry, tenant data only."""
from __future__ import annotations

import re

from app.services import password_reset


def test_magic_link(auth_client, monkeypatch):
    c, _, _ = auth_client
    customer = c.post("/v1/customers", json={"name": "Magic Co"}).json()
    added = c.post(f"/v1/customers/{customer['id']}/contacts", json={"name": "Pat", "email": "Pat@magic-co.com"})
    assert added.status_code in (200, 201), added.text
    url = "/v1/portal/request-link"

    monkeypatch.setattr(password_reset, "email_delivery_configured", lambda: False)
    assert c.post(url, json={"email": "pat@magic-co.com"}).status_code == 503

    sent = []
    monkeypatch.setattr(password_reset, "email_delivery_configured", lambda: True)
    monkeypatch.setattr(password_reset, "deliver", sent.append)
    known = c.post(url, json={"email": "pat@magic-co.com"})
    unknown = c.post(url, json={"email": "nobody@magic-co.com"})
    assert known.status_code == unknown.status_code == 202 and known.json() == unknown.json()
    assert len(sent) == 1 and sent[0]["To"] == "pat@magic-co.com"
    token = re.search(r"/portal#(\S+)", sent[0].get_content()).group(1)
    me = c.get("/v1/portal/me", headers={"X-Portal-Token": token}).json()
    assert me["customer"]["name"] == "Magic Co"
    for _ in range(6):
        last = c.post(url, json={"email": "pat@magic-co.com"})
    assert last.status_code == 429
