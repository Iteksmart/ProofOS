import hashlib
import json

from app.core.proof import canonical


def test_ticket_rule_raises_priority(auth_client):
    client, org_id, _ = auth_client
    rule = client.post("/v1/automations", json={
        "org_id": org_id, "name": "Triage low-priority intake",
        "action": "raise_ticket_priority",
        "condition": json.dumps({"field": "title", "value": "Printer support"}),
    })
    assert rule.status_code == 201, rule.text
    for title, priority, expected in [
        ("Printer support", "low", "high"),
        ("Other request", "low", "low"),
        ("Printer support", "urgent", "urgent"),
    ]:
        ticket = client.post("/v1/tickets", json={
            "org_id": org_id, "title": title, "priority": priority,
        })
        assert ticket.status_code == 201, ticket.text
        assert ticket.json()["priority"] == expected


def test_audit_export_receipt_binds_findings(auth_client):
    import base64

    client, org_id, _ = auth_client
    audit = client.post("/v1/audits/run", params={"org_id": org_id})
    assert audit.status_code == 201, audit.text
    audit_id = audit.json()["audit"]["id"]
    response = client.get(f"/v1/audits/{audit_id}/evidence.json")
    assert response.status_code == 200, response.text
    assert "attachment" in response.headers["content-disposition"]
    export = response.json()
    receipt, = export["audit_run_receipts"]
    assert receipt["verification"]["verified"]
    payload = json.loads(base64.urlsafe_b64decode(receipt["canonical_bytes"]))["payload"]
    assert payload["findings_sha256"] == hashlib.sha256(canonical(export["findings"])).hexdigest()
