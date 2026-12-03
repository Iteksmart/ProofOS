"""Connectors: ServiceNow, Terraform run tasks, Ansible, AWS, Azure and GCP — outside services are simulated."""
from __future__ import annotations

import hashlib
import hmac
import json
import urllib.parse

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.api import connectors as api
from app.services import cloud_inventory, outbound, servicenow


@pytest.fixture(autouse=True)
def no_background_sync(monkeypatch):
    monkeypatch.setattr(outbound, "SYNC_ENABLED", False)


def _use(monkeypatch, handler):
    monkeypatch.setattr(api, "TRANSPORT", httpx.MockTransport(handler))


def _create(c, kind, settings, name=None):
    r = c.post("/v1/connectors", json={"kind": kind, "name": name or f"{kind} test", "settings": settings})
    assert r.status_code == 201, r.text
    return r.json()


# ----------------------------------------------------------------------------- ServiceNow

def test_servicenow_two_way(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    assert c.post("/v1/connectors", json={"kind": "servicenow", "name": "SN", "settings": {"instance_url": "http://x.service-now.com", "username": "u", "password": "p"}}).status_code == 422
    conn = _create(c, "servicenow", {"instance_url": "https://acme.service-now.com", "username": "proofos.integration", "password": "pw"})
    assert "password" not in json.dumps(conn) and conn["endpoints"]["webhook"].endswith("/servicenow/webhook")
    seen = []

    def sn(request: httpx.Request):
        seen.append((request.method, request.url.path, json.loads(request.content) if request.content else None))
        assert request.headers["authorization"].startswith("Basic ")
        if request.method == "GET":
            return httpx.Response(200, json={"result": []})
        return httpx.Response(201 if request.method == "POST" else 200, json={"result": {"sys_id": "a1b2c3", "number": "INC0010023"}})

    _use(monkeypatch, sn)
    assert c.post(f"/v1/connectors/{conn['id']}/test").json()["last_status"] == "ok"
    ticket = c.post("/v1/tickets", json={"org_id": org_id, "title": "VPN down for sales", "priority": "urgent"}).json()
    r = c.post(f"/v1/connectors/{conn['id']}/sync")
    assert r.status_code == 200 and r.json()["result"]["pushed"] >= 1
    post = next(s for s in seen if s[0] == "POST")
    assert post[1] == "/api/now/table/incident" and post[2]["urgency"] == "1" and post[2]["correlation_id"] == f"proofos:{org_id}:{ticket['id']}"

    from app.core.db import SessionLocal
    from app.models.models import Connector, Ticket, TicketComment

    with SessionLocal() as db:
        conn_row = db.get(Connector, conn["id"])
        t = db.get(Ticket, ticket["id"])
        t.status = "resolved"
        servicenow.push_ticket(db, conn_row, t, httpx.MockTransport(sn))
        db.commit()
        comment = TicketComment(ticket_id=t.id, org_id=org_id, author="tech@acme.com", body="Rebooted the firewall", public=True)
        db.add(comment)
        db.commit()
        assert servicenow.push_comment(db, conn_row, comment, httpx.MockTransport(sn))
    patch = [s for s in seen if s[0] == "PATCH"]
    assert patch[0][1] == "/api/now/table/incident/a1b2c3" and patch[0][2]["state"] == "6" and patch[0][2]["close_code"]
    assert patch[1][2] == {"comments": "[ProofOS] tech@acme.com: Rebooted the firewall"}

    # ServiceNow -> ProofOS: needs the connector token; ProofOS-originated text is ignored (no loop).
    hook = f"/v1/connectors/{conn['id']}/servicenow/webhook"
    assert c.post(hook, json={"sys_id": "a1b2c3", "state": "2"}, headers={"X-Integration-Token": "wrong", "Authorization": ""}).status_code == 401
    token = _token_for(conn)
    r = c.post(hook, headers={"X-Integration-Token": token, "Authorization": ""},
               json={"sys_id": "a1b2c3", "state": "2", "priority": "2", "assigned_to": "Pat Lee", "work_notes": "Escalated to network team",
                     "comments": "[ProofOS] tech@acme.com: Rebooted the firewall"})
    assert r.status_code == 200 and set(r.json()["changed"]) == {"status", "priority", "assignee", "work_notes"}
    t = c.get(f"/v1/tickets/{ticket['id']}").json()
    assert t["status"] == "in_progress" and t["priority"] == "high" and t["assignee"] == "Pat Lee"
    assert c.post(hook, headers={"X-Integration-Token": token, "Authorization": ""}, json={"sys_id": "zzz"}).json()["ignored"]


TOKENS: dict[int, str] = {}


def _token_for(conn):
    return conn.get("inbound_token") or TOKENS[conn["id"]]


# ----------------------------------------------------------------------------- Terraform

def test_terraform_run_task(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    conn = _create(c, "terraform", {"require_approved_change": True})
    key = conn["inbound_token"]
    url = f"/v1/connectors/{conn['id']}/terraform/run-task"
    callbacks = []
    _use(monkeypatch, lambda req: callbacks.append(json.loads(req.content)) or httpx.Response(200, json={}))
    monkeypatch.setattr(api.threading, "Thread", lambda target, args, daemon: type("T", (), {"start": lambda self: target(*args)})())

    def call(payload, sign_with=key):
        raw = json.dumps(payload).encode()
        sig = hmac.new(sign_with.encode(), raw, hashlib.sha512).hexdigest()
        return c.post(url, content=raw, headers={"X-TFC-Task-Signature": sig, "Content-Type": "application/json", "Authorization": ""})

    base = {"access_token": "tok", "task_result_callback_url": "https://app.terraform.io/api/v2/task-results/tr-1/callback",
            "run_id": "run-abc", "workspace_name": "payments-prod", "stage": "pre_apply", "organization_name": "acme", "is_speculative": False}
    assert call({"access_token": "test-token", "stage": "test"}).json() == {"ok": True}
    assert call(base, sign_with="not-the-key").status_code == 401
    assert call(base).json()["result"] == "failed" and "No approved ProofOS change" in callbacks[-1]["data"]["attributes"]["message"]

    ch = c.post("/v1/changes", json={"org_id": org_id, "title": "Terraform apply payments-prod", "risk": "low"}).json()
    from app.core.db import SessionLocal
    from app.models.models import ChangeRequest

    with SessionLocal() as db:
        db.get(ChangeRequest, ch["id"]).status = "approved"
        db.commit()
    assert call(base).json()["result"] == "passed" and f"CHG-{ch['id']}" in callbacks[-1]["data"]["attributes"]["message"]
    assert callbacks[-1]["data"]["type"] == "task-results"
    assert "terraform.run.checked" in [p["what"] for p in c.get("/v1/proof?limit=30").json()]


# ----------------------------------------------------------------------------- Ansible

def test_ansible_inventory_and_results(auth_client):
    c, org_id, _ = auth_client
    for host, os_name, ip in (("web-01", "Ubuntu 24.04", "10.0.0.5"), ("dc-01", "Windows Server 2022", "10.0.0.9")):
        c.post("/v1/devices", json={"org_id": org_id, "hostname": host, "os": os_name, "ip": ip, "device_type": "server"})
    conn = _create(c, "ansible", {})
    h = {"X-Integration-Token": conn["inbound_token"], "Authorization": ""}
    assert c.get(f"/v1/connectors/{conn['id']}/ansible/inventory", headers={"Authorization": ""}).status_code == 401
    inv = c.get(f"/v1/connectors/{conn['id']}/ansible/inventory", headers=h).json()
    assert inv["linux"]["hosts"] == ["web-01"] and inv["windows"]["hosts"] == ["dc-01"] and "server" in inv["all"]["children"]
    assert inv["_meta"]["hostvars"]["dc-01"] == {"ansible_host": "10.0.0.9", "proofos_id": inv["_meta"]["hostvars"]["dc-01"]["proofos_id"],
                                                 "proofos_status": "awaiting_agent", "proofos_os": "Windows Server 2022", "proofos_type": "server",
                                                 "ansible_connection": "winrm"}
    r = c.post(f"/v1/connectors/{conn['id']}/ansible/results", headers=h, json={"playbook": "patch.yml", "user": "ops",
               "stats": {"web-01": {"ok": 5, "changed": 2}, "dc-01": {"ok": 1, "failures": 1}}})
    assert r.status_code == 202 and r.json()["failed_hosts"] == ["dc-01"]
    from app.core.db import SessionLocal
    from app.models.models import Alert

    with SessionLocal() as db:
        alerts = db.query(Alert).filter(Alert.org_id == org_id, Alert.kind == "ansible").all()
    assert [a.message for a in alerts] == ["Ansible 'patch.yml' on dc-01: 1 failed, 0 unreachable"]
    assert "ansible.playbook.completed" in [p["what"] for p in c.get("/v1/proof?limit=30").json()]


# ----------------------------------------------------------------------------- AWS

EC2_XML = """<?xml version="1.0" encoding="UTF-8"?>
<DescribeInstancesResponse xmlns="http://ec2.amazonaws.com/doc/2016-11-15/"><reservationSet><item><instancesSet>
<item><instanceId>i-0abc</instanceId><instanceState><name>running</name></instanceState><privateIpAddress>172.31.5.4</privateIpAddress>
<platformDetails>Linux/UNIX</platformDetails><tagSet><item><key>Name</key><value>api-prod-1</value></item></tagSet></item>
<item><instanceId>i-0def</instanceId><instanceState><name>stopped</name></instanceState><platformDetails>Windows</platformDetails></item>
</instancesSet></item></reservationSet></DescribeInstancesResponse>"""


def test_aws_sigv4_and_import(auth_client, monkeypatch):
    # Signature matches AWS's documented example key derivation shape.
    h = cloud_inventory._sigv4_headers("POST", "ec2.us-east-1.amazonaws.com", "us-east-1", "ec2", "Action=DescribeInstances",
                                       "AKIDEXAMPLE", "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY")
    assert h["authorization"].startswith("AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/") and "/us-east-1/ec2/aws4_request" in h["authorization"]

    c, org_id, _ = auth_client
    assert c.post("/v1/connectors", json={"kind": "aws", "name": "x", "settings": {"access_key_id": "a", "secret_access_key": "b", "regions": "mars-1"}}).status_code == 422
    conn = _create(c, "aws", {"access_key_id": "AKIDEXAMPLE", "secret_access_key": "secret", "regions": "us-east-1"})

    def aws(request: httpx.Request):
        assert request.url.host == "ec2.us-east-1.amazonaws.com" and "AWS4-HMAC-SHA256" in request.headers["authorization"]
        assert urllib.parse.parse_qs(request.content.decode())["Action"] == ["DescribeInstances"]
        return httpx.Response(200, text=EC2_XML)

    _use(monkeypatch, aws)
    r = c.post(f"/v1/connectors/{conn['id']}/sync").json()
    assert r["result"]["created"] == 2 and r["result"]["running"] == 1
    devs = {d["hostname"]: d for d in c.get(f"/v1/devices?org_id={org_id}").json()}
    assert devs["api-prod-1"]["ip"] == "172.31.5.4" and devs["api-prod-1"]["status"] == "online" and devs["i-0def"]["status"] == "offline"
    again = c.post(f"/v1/connectors/{conn['id']}/sync").json()["result"]
    assert again["created"] == 0 and again["updated"] == 2  # no duplicates

    def denied(request):
        return httpx.Response(403, text="<Response><Errors><Error><Code>UnauthorizedOperation</Code></Error></Errors></Response>")

    _use(monkeypatch, denied)
    bad = c.post(f"/v1/connectors/{conn['id']}/sync")
    assert bad.status_code == 502 and "ec2:DescribeInstances" in bad.json()["detail"]


# ----------------------------------------------------------------------------- Azure

def test_azure_import(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    g = "11111111-2222-3333-4444-555555555555"
    conn = _create(c, "azure", {"tenant_id": g, "client_id": g, "subscription_id": g, "client_secret": "s"})

    def az(request: httpx.Request):
        if request.url.host == "login.microsoftonline.com":
            assert b"client_credentials" in request.content
            return httpx.Response(200, json={"access_token": "arm-token"})
        assert request.headers["authorization"] == "Bearer arm-token" and "statusOnly=true" in str(request.url)
        return httpx.Response(200, json={"value": [{"id": f"/subscriptions/{g}/resourceGroups/rg/providers/Microsoft.Compute/virtualMachines/sql-01",
            "name": "sql-01", "location": "eastus", "properties": {"storageProfile": {"osDisk": {"osType": "Windows"}},
            "instanceView": {"osName": "Windows Server 2022 Datacenter", "statuses": [{"code": "ProvisioningState/succeeded"}, {"code": "PowerState/running"}]}}}]})

    _use(monkeypatch, az)
    r = c.post(f"/v1/connectors/{conn['id']}/sync").json()["result"]
    assert r["created"] == 1 and r["running"] == 1
    d = next(x for x in c.get(f"/v1/devices?org_id={org_id}").json() if x["hostname"] == "sql-01")
    assert d["os"] == "Windows Server 2022 Datacenter" and d["status"] == "online"


# ----------------------------------------------------------------------------- Google Cloud

def test_gcp_import(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    sa = {"type": "service_account", "project_id": "acme-prod", "client_email": "proofos@acme-prod.iam.gserviceaccount.com", "private_key": pem}
    conn = _create(c, "gcp", {"service_account_json": json.dumps(sa)})

    def gcp(request: httpx.Request):
        if request.url.host == "oauth2.googleapis.com":
            assertion = urllib.parse.parse_qs(request.content.decode())["assertion"][0]
            header, claims, sig = assertion.split(".")
            from cryptography.hazmat.primitives import hashes
            from cryptography.hazmat.primitives.asymmetric import padding
            import base64
            dec = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))  # noqa: E731
            key.public_key().verify(dec(sig), f"{header}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256())
            assert json.loads(dec(claims))["scope"].endswith("compute.readonly")
            return httpx.Response(200, json={"access_token": "g-token"})
        assert request.url.path == "/compute/v1/projects/acme-prod/aggregated/instances"
        return httpx.Response(200, json={"items": {"zones/us-central1-a": {"instances": [{"id": "8812", "name": "web-gke-1", "status": "RUNNING",
            "zone": "https://www.googleapis.com/compute/v1/projects/acme-prod/zones/us-central1-a",
            "networkInterfaces": [{"networkIP": "10.128.0.7"}], "disks": [{"licenses": ["https://.../licenses/ubuntu-2404-lts"]}]}]}}})

    _use(monkeypatch, gcp)
    r = c.post(f"/v1/connectors/{conn['id']}/sync").json()["result"]
    assert r["created"] == 1
    d = next(x for x in c.get(f"/v1/devices?org_id={org_id}").json() if x["hostname"] == "web-gke-1")
    assert d["ip"] == "10.128.0.7" and d["os"] == "ubuntu 2404 lts"


def test_plan_and_permissions(auth_client):
    c, org_id, _ = auth_client
    from app.core.db import SessionLocal
    from app.models.models import Org

    with SessionLocal() as db:
        db.get(Org, org_id).plan = "essentials"
        db.commit()
    r = c.get("/v1/connectors")
    assert r.status_code == 402 and "Professional" in r.json()["detail"]
