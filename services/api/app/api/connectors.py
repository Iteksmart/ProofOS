"""Connectors: ServiceNow, Terraform (HCP/Enterprise run tasks), Ansible, AWS, Azure and Google Cloud.

Each connector stores its non-secret settings as JSON and its credentials vault-encrypted. Every
connector also gets an inbound token (shown once) that the outside system uses to call ProofOS:
the ServiceNow business rule, the Terraform run task (as its HMAC key) and the Ansible plugins.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import hmac
import json
import logging
import re
import secrets
import threading
from typing import Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.db import SessionLocal, get_db
from app.core.proof import emit
from app.core.security import actor_of, get_current_user
from app.core.workspace import bind
from app.models.models import ChangeRequest, Connector, Customer, Device, ExternalLink, Script, ScriptRun, Ticket
from app.services import active_directory, alert_channels, autotask, cloud_inventory, connectwise, generic_connectors, jira, outbound, servicenow, vault  # noqa: F401 - outbound registers listeners

router = APIRouter()
log = logging.getLogger("proofos.connectors")
Kind = Literal["active_directory", "servicenow", "jira", "connectwise", "autotask", "slack", "teams", "pagerduty", "terraform", "ansible", "aws", "azure", "gcp", "mcp_server", "http_api"]
SECRET_FIELDS = {"active_directory": set(), "jira": {"api_token"}, "connectwise": {"public_key", "private_key"}, "autotask": {"secret"}, "slack": {"webhook_url"}, "teams": {"webhook_url"}, "pagerduty": {"routing_key", "webhook_secret"},
                 "servicenow": {"username", "password", "oauth_token"}, "aws": {"access_key_id", "secret_access_key", "session_token"},
                 "azure": {"client_secret"}, "gcp": {"service_account_json"}, "terraform": set(), "ansible": set(),
                 "mcp_server": {"token"}, "http_api": {"api_key"}}
CONFIG_FIELDS = {"active_directory": {"dc_device_id"}, "connectwise": {"site_url", "company_id", "client_id", "board", "company_identifier", "status_new", "status_closed", "priority_urgent", "priority_high", "priority_normal", "priority_low"},
                 "autotask": {"site_url", "integration_code", "username", "company_id", "queue_id", "status_new", "status_complete", "priority_urgent", "priority_high", "priority_normal", "priority_low"}, "jira": {"site_url", "project_key", "email", "issue_type"}, "slack": {"min_severity"}, "teams": {"min_severity"},
                 "pagerduty": {"min_severity"}, "servicenow": {"instance_url", "push_tickets"}, "aws": {"regions"}, "azure": {"tenant_id", "client_id", "subscription_id"},
                 "gcp": {"project_id"}, "terraform": {"require_approved_change"}, "ansible": set(),
                 "mcp_server": {"url", "auth_header", "auth_scheme"}, "http_api": {"base_url", "auth_header", "auth_scheme", "test_path"}}
REQUIRED = {"active_directory": ["dc_device_id"], "connectwise": ["site_url", "company_id", "client_id", "board", "company_identifier", "public_key", "private_key"],
            "autotask": ["site_url", "integration_code", "username", "company_id", "secret"], "jira": ["site_url", "project_key", "email", "api_token"], "slack": ["webhook_url"], "teams": ["webhook_url"],
            "pagerduty": ["routing_key"], "servicenow": ["instance_url"], "aws": ["access_key_id", "secret_access_key"], "azure": ["tenant_id", "client_id", "subscription_id", "client_secret"],
            "gcp": ["service_account_json"], "terraform": [], "ansible": [], "mcp_server": ["url"], "http_api": ["base_url"]}


def _admin(user) -> None:
    if user.role not in {"admin", "manager"}:
        raise HTTPException(status_code=403, detail="admin/manager only")


def _own(db: Session, user, connector_id: int) -> Connector:
    c = db.query(Connector).filter(Connector.id == connector_id, Connector.org_id == user.org_id).first()
    if not c:
        raise HTTPException(status_code=404, detail="connector not found")
    return c


def _out(c: Connector) -> dict:
    cfg = {k: v for k, v in json.loads(c.config or "{}").items() if k != "inbound_token_sha256"}
    base = f"/v1/connectors/{c.id}"
    endpoints = {"pagerduty": {"webhook": f"{base}/pagerduty/webhook"}, "servicenow": {"webhook": f"{base}/servicenow/webhook"}, "jira": {"webhook": f"{base}/jira/webhook?token=<inbound token>"}, "connectwise": {"callback": f"{base}/connectwise/webhook?token=<inbound token>"}, "terraform": {"run_task": f"{base}/terraform/run-task"},
                 "ansible": {"inventory": f"{base}/ansible/inventory", "results": f"{base}/ansible/results"}}.get(c.kind, {})
    return {"id": c.id, "kind": c.kind, "name": c.name, "config": cfg, "has_credentials": bool(c.secret_enc), "enabled": c.enabled,
            "last_status": c.last_status, "last_message": c.last_message, "last_sync_at": c.last_sync_at, "endpoints": endpoints,
            "created_at": c.created_at}


class ConnectorIn(BaseModel):
    kind: Kind
    name: str = Field(min_length=2, max_length=100)
    settings: dict = Field(default_factory=dict)


@router.get("")
def listing(db: Session = Depends(get_db), user=Depends(get_current_user)):
    return [_out(c) for c in db.query(Connector).filter(Connector.org_id == user.org_id).order_by(Connector.id).all()]


@router.post("", status_code=201)
def create(payload: ConnectorIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    s = {k: v for k, v in payload.settings.items() if v not in (None, "")}
    missing = [f for f in REQUIRED[payload.kind] if f not in s]
    if payload.kind == "servicenow" and not ({"username", "password"} <= s.keys() or "oauth_token" in s):
        missing.append("username and password, or oauth_token")
    if missing:
        raise HTTPException(status_code=422, detail=f"missing: {', '.join(missing)}")
    if payload.kind == "servicenow" and not servicenow.valid_instance(s["instance_url"]):
        raise HTTPException(status_code=422, detail="instance_url must be an https address such as https://acme.service-now.com")
    if payload.kind == "active_directory":
        try:
            dc = db.query(Device).filter(Device.id == int(s["dc_device_id"]), Device.org_id == user.org_id).first()
        except (TypeError, ValueError):
            dc = None
        if dc is None or not (dc.os or "").lower().startswith("windows"):
            raise HTTPException(status_code=422, detail="choose a Windows domain controller that has the ProofOS agent")
        s["dc_device_id"] = dc.id
    if payload.kind == "jira":
        if not jira.valid_site(s["site_url"]):
            raise HTTPException(status_code=422, detail="site_url must look like https://acme.atlassian.net")
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{1,9}", str(s["project_key"])):
            raise HTTPException(status_code=422, detail="project_key must be a Jira project key such as OPS")
    if payload.kind == "connectwise" and not connectwise.valid_site(s["site_url"]):
        raise HTTPException(status_code=422, detail="site_url must look like https://api-na.myconnectwise.net")
    if payload.kind == "autotask":
        if not autotask.valid_site(s["site_url"]):
            raise HTTPException(status_code=422, detail="site_url must look like https://webservices5.autotask.net (your Autotask zone)")
        if not str(s["company_id"]).isdigit():
            raise HTTPException(status_code=422, detail="company_id must be the numeric Autotask company ID")
    if payload.kind in {"slack", "teams"} and not alert_channels.valid_webhook(payload.kind, s["webhook_url"]):
        raise HTTPException(status_code=422, detail="webhook_url must be a Slack incoming webhook (hooks.slack.com)" if payload.kind == "slack"
                            else "webhook_url must be a Teams Workflows webhook address")
    if payload.kind == "pagerduty" and not re.fullmatch(r"[A-Za-z0-9]{32}", str(s["routing_key"])):
        raise HTTPException(status_code=422, detail="routing_key must be a 32-character Events API v2 integration key")
    if "min_severity" in s and s["min_severity"] not in {"info", "warning", "critical"}:
        raise HTTPException(status_code=422, detail="min_severity must be info, warning or critical")
    if payload.kind == "aws":
        regions = s.get("regions") or ["us-east-1"]
        if isinstance(regions, str):
            regions = [r.strip() for r in regions.split(",") if r.strip()]
        if not all(re.fullmatch(r"[a-z]{2}(-gov)?-[a-z]+-\d", r) for r in regions):
            raise HTTPException(status_code=422, detail="regions must look like us-east-1, eu-west-2")
        s["regions"] = regions
    if payload.kind == "gcp":
        try:
            key = json.loads(s["service_account_json"])
            assert key.get("type") == "service_account" and key.get("private_key") and key.get("client_email")
        except (ValueError, AssertionError) as exc:
            raise HTTPException(status_code=422, detail="service_account_json must be a Google service-account key file") from exc
    for f in ("tenant_id", "client_id", "subscription_id"):
        if f in s and not re.fullmatch(r"[0-9a-fA-F-]{36}", str(s[f])):
            raise HTTPException(status_code=422, detail=f"{f} must be a GUID")
    inbound = secrets.token_urlsafe(32)
    config = {k: s[k] for k in CONFIG_FIELDS[payload.kind] if k in s}
    config["inbound_token_sha256"] = hashlib.sha256(inbound.encode()).hexdigest()
    secret = {k: s[k] for k in SECRET_FIELDS[payload.kind] if k in s}
    if payload.kind in {"mcp_server", "http_api"}:
        try:
            generic_connectors.check_url(s["url" if payload.kind == "mcp_server" else "base_url"])
            generic_connectors.check_header(s.get("auth_header", "Authorization"))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if payload.kind == "terraform":
        secret["hmac_key"] = inbound  # HCP Terraform signs each request with this key (HMAC-SHA512)
    c = Connector(org_id=user.org_id, kind=payload.kind, name=payload.name, config=json.dumps(config),
                  secret_enc=vault.encrypt(json.dumps(secret)) if secret else "")
    db.add(c)
    db.commit()
    emit(db, "connector.created", {"id": c.id, "kind": c.kind, "name": c.name}, actor_of(user), {"org_id": user.org_id},
         {"reason": "connect an outside system"})
    return {**_out(c), "inbound_token": inbound}


class CredentialsIn(BaseModel):
    settings: dict = Field(min_length=1)


@router.put("/{connector_id}/credentials")
def update_credentials(connector_id: int, payload: CredentialsIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Add or replace secret values later, e.g. the signing secret PagerDuty shows after its webhook is created."""
    _admin(user)
    c = _own(db, user, connector_id)
    allowed = SECRET_FIELDS[c.kind]
    unknown = set(payload.settings) - allowed
    if unknown:
        raise HTTPException(status_code=422, detail=f"not a credential for {c.kind}: {', '.join(sorted(unknown))}")
    if c.kind == "pagerduty" and "webhook_secret" in payload.settings and not 16 <= len(str(payload.settings["webhook_secret"])) <= 200:
        raise HTTPException(status_code=422, detail="webhook_secret looks wrong: copy it from PagerDuty's webhook subscription")
    secret = json.loads(vault.decrypt(c.secret_enc)) if c.secret_enc else {}
    secret.update({k: v for k, v in payload.settings.items() if v not in (None, "")})
    c.secret_enc = vault.encrypt(json.dumps(secret))
    db.commit()
    emit(db, "connector.credentials.updated", {"id": c.id, "kind": c.kind, "fields": sorted(payload.settings)}, actor_of(user),
         {"org_id": user.org_id}, {"reason": "connector credentials changed"})
    return {**_out(c), "credentials": sorted(secret)}


@router.post("/{connector_id}/pagerduty/webhook")
async def pagerduty_webhook(connector_id: int, request: Request, db: Session = Depends(get_db)):
    """PagerDuty v3 webhook: acknowledging or resolving an incident acknowledges the ProofOS alert."""
    raw = await request.body()
    c = db.query(Connector).filter(Connector.id == connector_id, Connector.kind == "pagerduty", Connector.enabled.is_(True)).first()
    if c is None:
        raise HTTPException(status_code=404, detail="connector not found")
    if not alert_channels.verify_pagerduty(c, raw, request.headers.get("x-pagerduty-signature", "")):
        raise HTTPException(status_code=401, detail="invalid PagerDuty signature (add the webhook's signing secret to this connector)")
    bind(db, c.org_id)
    try:
        payload = json.loads(raw)
        assert isinstance(payload, dict)
    except (ValueError, AssertionError) as exc:
        raise HTTPException(status_code=422, detail="JSON object expected") from exc
    result = alert_channels.apply_pagerduty(db, c, payload)
    db.commit()
    if result.get("changed"):
        emit(db, f"pagerduty.{result['event']}", {"connector_id": c.id, **result}, {"actor_id": f"pagerduty:{result['by']}", "actor_type": "integration"},
             {"org_id": c.org_id}, {"reason": "PagerDuty incident changed"})
        c.last_status, c.last_message, c.last_sync_at = "ok", f"Alert #{result['alert_id']} {result['event'].split('.')[1]} by {result['by']}", dt.datetime.now(dt.timezone.utc)
        db.commit()
    return result


@router.delete("/{connector_id}", status_code=204)
def remove(connector_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    c = _own(db, user, connector_id)
    db.query(ExternalLink).filter(ExternalLink.connector_id == c.id).delete()
    db.delete(c)
    db.commit()
    emit(db, "connector.deleted", {"id": connector_id, "kind": c.kind}, actor_of(user), {"org_id": user.org_id}, {"reason": "disconnect"})


def _record(db: Session, c: Connector, ok: bool, message: str) -> None:
    c.last_status, c.last_message, c.last_sync_at = ("ok" if ok else "error"), message[:500], dt.datetime.now(dt.timezone.utc)
    db.commit()


TRANSPORT = None  # tests inject an httpx.MockTransport here


@router.post("/{connector_id}/test")
def test(connector_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _admin(user)
    c = _own(db, user, connector_id)
    try:
        if c.kind == "servicenow":
            msg = servicenow.test_connection(c, TRANSPORT)
        elif c.kind == "jira":
            msg = jira.test_connection(c, TRANSPORT)
        elif c.kind == "connectwise":
            msg = connectwise.test_connection(c, TRANSPORT)
        elif c.kind == "autotask":
            msg = autotask.test_connection(c, TRANSPORT)
        elif c.kind in {"slack", "teams", "pagerduty"}:
            msg = alert_channels.test(c, TRANSPORT)
        elif c.kind in {"mcp_server", "http_api"}:
            cfg, sec = json.loads(c.config or "{}"), json.loads(vault.decrypt(c.secret_enc)) if c.secret_enc else {}
            msg = (generic_connectors.test_mcp if c.kind == "mcp_server" else generic_connectors.test_http)(cfg, sec, TRANSPORT)
        elif c.kind in cloud_inventory.LISTERS:
            found = cloud_inventory.LISTERS[c.kind](json.loads(c.config), json.loads(vault.decrypt(c.secret_enc)), TRANSPORT)
            msg = f"Connected: {len(found)} virtual machine{'s' if len(found) != 1 else ''} visible."
        else:
            msg = "Nothing to test: this connector waits for calls from the outside system."
    except (RuntimeError, httpx.HTTPError, KeyError, ValueError) as exc:
        _record(db, c, False, str(exc))
        raise HTTPException(status_code=502, detail=f"{type(exc).__name__}: {exc}"[:400]) from exc
    _record(db, c, True, msg)
    return _out(c)


@router.post("/{connector_id}/sync")
def sync_now(connector_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Cloud connectors: import instances as endpoints. ServiceNow: push every open ticket."""
    _admin(user)
    c = _own(db, user, connector_id)
    try:
        if c.kind in cloud_inventory.LISTERS:
            instances = cloud_inventory.LISTERS[c.kind](json.loads(c.config), json.loads(vault.decrypt(c.secret_enc)), TRANSPORT)
            result = cloud_inventory.sync(db, user.org_id, c.kind, instances)
            msg = f"{result['found']} found, {result['created']} added, {result['updated']} updated" + (
                f", {result['skipped_over_limit']} over the plan's endpoint limit" if result["skipped_over_limit"] else "")
        elif c.kind == "active_directory":
            dc = db.get(Device, json.loads(c.config)["dc_device_id"])
            if dc is None or not dc.agent_exec_enabled:
                raise RuntimeError("the domain controller is missing or remote execution is blocked for it")
            from app.services import kill_switch

            kill_switch.require_disengaged(db, user.org_id)
            script = Script(org_id=user.org_id, name=active_directory.SCRIPT_NAME, body=active_directory.COLLECT_SCRIPT, version="1.0.0")
            db.add(script)
            db.flush()
            run = ScriptRun(org_id=user.org_id, device_id=dc.id, script_id=script.id, status="pending")
            db.add(run)
            db.flush()
            result, msg = {"run_id": run.id}, f"Collection queued on {dc.hostname}; results appear when the agent reports back"
        elif c.kind in {"servicenow", "jira", "connectwise", "autotask"}:
            tracker = {"servicenow": servicenow, "jira": jira, "connectwise": connectwise, "autotask": autotask}[c.kind]
            label = {"servicenow": "ServiceNow", "jira": "Jira", "connectwise": "ConnectWise Manage", "autotask": "Autotask"}[c.kind]
            tickets = db.query(Ticket).filter(Ticket.org_id == user.org_id, Ticket.status.in_(["open", "in_progress", "pending"])).limit(500).all()
            for t in tickets:
                tracker.push_ticket(db, c, t, TRANSPORT)
            result, msg = {"pushed": len(tickets)}, f"{len(tickets)} open tickets pushed to {label}"
            if c.kind == "autotask":  # no callbacks: read the status of linked tickets back now
                pulled = autotask.pull_status(db, c, TRANSPORT)
                result.update(pulled)
                msg += f"; {pulled['changed']} status change(s) read back"
        else:
            raise HTTPException(status_code=409, detail="this connector has nothing to sync")
    except (RuntimeError, httpx.HTTPError, KeyError, ValueError) as exc:
        db.rollback()
        _record(db, c, False, str(exc))
        raise HTTPException(status_code=502, detail=f"{type(exc).__name__}: {exc}"[:400]) from exc
    _record(db, c, True, msg)
    emit(db, "connector.synced", {"id": c.id, "kind": c.kind, **{k: v for k, v in result.items() if k != "missing_from_cloud"}},
         actor_of(user), {"org_id": user.org_id}, {"reason": msg})
    return {**_out(c), "result": result}


# ----------------------------------------------------------------------------- inbound calls

def _inbound(db: Session, connector_id: int, kind: str, token: str) -> Connector:
    c = db.query(Connector).filter(Connector.id == connector_id, Connector.kind == kind, Connector.enabled.is_(True)).first()
    expected = json.loads(c.config or "{}").get("inbound_token_sha256", "") if c else ""
    if not c or not token or not hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), expected):
        raise HTTPException(status_code=401, detail="invalid connector token")
    bind(db, c.org_id)
    return c


def _token(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    return request.headers.get("x-integration-token", "") or (auth[7:] if auth.lower().startswith("bearer ") else "")


@router.post("/{connector_id}/servicenow/webhook")
async def servicenow_webhook(connector_id: int, request: Request, db: Session = Depends(get_db)):
    c = _inbound(db, connector_id, "servicenow", _token(request))
    try:
        payload = json.loads(await request.body())
        assert isinstance(payload, dict)
    except (ValueError, AssertionError) as exc:
        raise HTTPException(status_code=422, detail="JSON object expected") from exc
    result = servicenow.apply_inbound(db, c, payload)
    db.commit()
    if result.get("changed"):
        emit(db, "servicenow.incident.updated", {"connector_id": c.id, **result}, {"actor_id": f"connector:{c.id}", "actor_type": "integration"},
             {"org_id": c.org_id, "ticket_id": result["ticket_id"]}, {"reason": "ServiceNow incident changed"})
    return result


@router.get("/{connector_id}/active-directory")
def active_directory_view(connector_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Latest collection from the domain controller: imports computers (idempotent) and returns findings."""
    from app.services.security_ai import latest_ad_snapshot

    c = _own(db, user, connector_id)
    if c.kind != "active_directory":
        raise HTTPException(status_code=404, detail="not an Active Directory connector")
    snap = latest_ad_snapshot(db, c)
    pending = db.query(ScriptRun).join(Script, Script.id == ScriptRun.script_id).filter(
        ScriptRun.org_id == user.org_id, Script.name == active_directory.SCRIPT_NAME, ScriptRun.status.in_(["pending", "running"])).count()
    if snap is None:
        failed = db.query(ScriptRun).join(Script, Script.id == ScriptRun.script_id).filter(
            ScriptRun.org_id == user.org_id, Script.name == active_directory.SCRIPT_NAME, ScriptRun.status == "completed").order_by(ScriptRun.id.desc()).first()
        return {"collected": False, "pending": pending, "error": (failed.output or "")[-600:] if failed else None}
    imported = active_directory.import_computers(db, user.org_id, snap) if user.role in {"admin", "manager"} else None
    db.commit()
    return {"collected": True, "pending": pending, "summary": active_directory.summary(snap), "findings": active_directory.findings(snap),
            "imported": imported}


class FindingTicketIn(BaseModel):
    title: str


@router.post("/{connector_id}/active-directory/ticket")
def active_directory_ticket(connector_id: int, payload: FindingTicketIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Open a ticket for one current finding. The text comes from the collection, not from the caller."""
    from app.api.tickets import TICKET_STAFF, _severity, _sla_due
    from app.models.models import Ticket
    from app.services.security_ai import latest_ad_snapshot

    if user.role not in TICKET_STAFF:
        raise HTTPException(status_code=403, detail="ticket staff only")
    c = _own(db, user, connector_id)
    if c.kind != "active_directory":
        raise HTTPException(status_code=404, detail="not an Active Directory connector")
    snap = latest_ad_snapshot(db, c)
    finding = next((f for f in active_directory.findings(snap or {}) if f["title"] == payload.title), None) if snap else None
    if finding is None:
        raise HTTPException(status_code=404, detail="that finding is not in the latest collection")
    title = f"Active Directory: {finding['title']}"[:500]
    existing = db.query(Ticket.id).filter(Ticket.org_id == user.org_id, Ticket.title == title, Ticket.status.in_(["open", "in_progress", "pending"])).first()
    if existing:
        return {"ticket_id": existing[0], "created": False}
    body = finding["detail"] + ("\n\nAffected:\n" + "\n".join(str(i) for i in finding["items"]) if finding["items"] else "")
    priority = {"critical": "high", "warning": "normal"}.get(finding["severity"], "low")
    config = json.loads(c.config or "{}") if isinstance(c.config, str) else (c.config or {})
    t = Ticket(org_id=user.org_id, title=title, body=body, priority=priority, severity=_severity(priority, title, body),
               category="general", device_id=config.get("dc_device_id"), due_at=_sla_due(priority))
    db.add(t)
    db.commit()
    emit(db, "ticket.created", {"title": t.title, "id": t.id, "priority": t.priority}, actor_of(user),
         {"org_id": t.org_id, "ticket_id": t.id}, {"reason": "Active Directory finding"})
    return {"ticket_id": t.id, "created": True}


@router.post("/{connector_id}/connectwise/webhook")
async def connectwise_webhook(connector_id: int, request: Request, db: Session = Depends(get_db)):
    """ConnectWise callbacks cannot set headers, so the inbound token travels as ?token=. The body only names the ticket."""
    c = _inbound(db, connector_id, "connectwise", _token(request) or request.query_params.get("token", ""))
    try:
        payload = json.loads(await request.body())
        assert isinstance(payload, dict)
    except (ValueError, AssertionError) as exc:
        raise HTTPException(status_code=422, detail="JSON object expected") from exc
    try:
        result = connectwise.apply_inbound(db, c, payload, TRANSPORT)
    except (RuntimeError, httpx.HTTPError) as exc:
        raise HTTPException(status_code=502, detail=f"ConnectWise could not be read: {exc}"[:300]) from exc
    db.commit()
    if result.get("changed"):
        emit(db, "connectwise.ticket.updated", {"connector_id": c.id, **result}, {"actor_id": f"connector:{c.id}", "actor_type": "integration"},
             {"org_id": c.org_id, "ticket_id": result["ticket_id"]}, {"reason": "ConnectWise ticket changed"})
    return result


@router.post("/{connector_id}/jira/webhook")
async def jira_webhook(connector_id: int, request: Request, db: Session = Depends(get_db)):
    """Jira webhooks cannot set headers, so the inbound token travels as ?token=."""
    c = _inbound(db, connector_id, "jira", _token(request) or request.query_params.get("token", ""))
    try:
        payload = json.loads(await request.body())
        assert isinstance(payload, dict)
    except (ValueError, AssertionError) as exc:
        raise HTTPException(status_code=422, detail="JSON object expected") from exc
    result = jira.apply_inbound(db, c, payload)
    db.commit()
    if result.get("changed"):
        emit(db, "jira.issue.updated", {"connector_id": c.id, **result}, {"actor_id": f"connector:{c.id}", "actor_type": "integration"},
             {"org_id": c.org_id, "ticket_id": result["ticket_id"]}, {"reason": "Jira issue changed"})
    return result


# --- Terraform: HCP Terraform / Terraform Enterprise run task ----------------------------------

def _approved_change(db: Session, org_id: int, workspace: str) -> ChangeRequest | None:
    now = dt.datetime.now(dt.timezone.utc)
    for ch in db.query(ChangeRequest).filter(ChangeRequest.org_id == org_id, ChangeRequest.status == "approved").all():
        start = ch.window_start if not ch.window_start or ch.window_start.tzinfo else ch.window_start.replace(tzinfo=dt.timezone.utc)
        end = ch.window_end if not ch.window_end or ch.window_end.tzinfo else ch.window_end.replace(tzinfo=dt.timezone.utc)
        in_window = (start is None or start <= now) and (end is None or now <= end)
        if in_window and workspace.lower() in f"{ch.title} {ch.description}".lower():
            return ch
    return None


def _send_result(callback: str, access_token: str, status: str, message: str) -> None:
    try:
        with httpx.Client(timeout=15, transport=TRANSPORT) as client:
            client.patch(callback, headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/vnd.api+json"},
                         json={"data": {"type": "task-results", "attributes": {"status": status, "message": message[:2000]}}}).raise_for_status()
    except httpx.HTTPError as exc:
        log.warning("Terraform callback failed: %s", exc)


@router.post("/{connector_id}/terraform/run-task")
async def terraform_run_task(connector_id: int, request: Request, db: Session = Depends(get_db)):
    """Called by HCP Terraform before plan/apply. Signed with HMAC-SHA512 using this connector's token as the HMAC key."""
    raw = await request.body()
    c = db.query(Connector).filter(Connector.id == connector_id, Connector.kind == "terraform", Connector.enabled.is_(True)).first()
    if c is None:
        raise HTTPException(status_code=404, detail="connector not found")
    key = _load_hmac_key(c)
    sig = request.headers.get("x-tfc-task-signature", "")
    if not key or not hmac.compare_digest(hmac.new(key.encode(), raw, hashlib.sha512).hexdigest(), sig):
        raise HTTPException(status_code=401, detail="invalid run task signature")
    bind(db, c.org_id)
    p = json.loads(raw)
    if p.get("access_token") == "test-token" or p.get("stage") == "test":  # HCP Terraform's verification ping
        return {"ok": True}
    callback = str(p.get("task_result_callback_url") or "")
    if not callback.startswith("https://"):
        raise HTTPException(status_code=422, detail="callback must be https")
    workspace = str(p.get("workspace_name") or "")
    from app.services import kill_switch

    if kill_switch.engaged(db, c.org_id):
        status, message = "failed", "ProofOS kill switch is engaged: all automated changes are frozen."
    elif json.loads(c.config).get("require_approved_change") and not p.get("is_speculative"):
        ch = _approved_change(db, c.org_id, workspace)
        status, message = ("passed", f"Approved change CHG-{ch.id} covers this run.") if ch else \
            ("failed", f"No approved ProofOS change for workspace '{workspace}' is open now. Create and approve one in Changes.")
    else:
        status, message = "passed", "Recorded in ProofOS."
    emit(db, "terraform.run.checked", {"connector_id": c.id, "run_id": p.get("run_id"), "workspace": workspace, "stage": p.get("stage"),
         "organization": p.get("organization_name"), "speculative": bool(p.get("is_speculative")), "result": status, "message": message},
         {"actor_id": f"terraform:{p.get('run_created_by', 'unknown')}", "actor_type": "integration"}, {"org_id": c.org_id},
         {"reason": "Terraform run task"})
    threading.Thread(target=_send_result, args=(callback, str(p.get("access_token") or ""), status, message), daemon=True).start()
    return {"ok": True, "result": status}


def _load_hmac_key(c: Connector) -> str:
    secret = json.loads(vault.decrypt(c.secret_enc)) if c.secret_enc else {}
    return secret.get("hmac_key", "")


# --- Ansible: dynamic inventory and playbook results -------------------------------------------

def _family(os_name: str) -> str:
    n = (os_name or "").lower()
    return "windows" if "windows" in n else "macos" if "mac" in n or "darwin" in n else "linux"


def _group(name: str) -> str:
    return re.sub(r"[^a-z0-9_]", "_", name.lower()).strip("_") or "other"


@router.get("/{connector_id}/ansible/inventory")
def ansible_inventory(connector_id: int, request: Request, db: Session = Depends(get_db)):
    """Ansible dynamic inventory (the --list format): groups by OS, type, customer and cloud."""
    c = _inbound(db, connector_id, "ansible", _token(request))
    customers = {x.id: x.name for x in db.query(Customer).filter(Customer.org_id == c.org_id).all()}
    groups: dict[str, list[str]] = {}
    hostvars = {}
    for d in db.query(Device).filter(Device.org_id == c.org_id).order_by(Device.hostname).all():
        family = _family(d.os)
        hostvars[d.hostname] = {"ansible_host": d.ip or d.hostname, "proofos_id": d.id, "proofos_status": d.status, "proofos_os": d.os,
                                "proofos_type": d.device_type, **({"ansible_connection": "winrm"} if family == "windows" else {})}
        for g in (family, d.device_type, f"customer_{customers[d.customer_id]}" if d.customer_id in customers else "",
                  f"cloud_{d.cloud_provider}" if d.cloud_provider else "", "status_" + d.status):
            if g:
                groups.setdefault(_group(g), []).append(d.hostname)
    inventory = {name: {"hosts": hosts} for name, hosts in groups.items()}
    inventory["all"] = {"children": sorted(groups)}
    inventory["_meta"] = {"hostvars": hostvars}
    return inventory


class HostStats(BaseModel):
    ok: int = 0
    changed: int = 0
    failures: int = 0
    unreachable: int = 0
    skipped: int = 0


class PlaybookResult(BaseModel):
    playbook: str = Field(min_length=1, max_length=255)
    user: str = Field(default="", max_length=100)
    check_mode: bool = False
    started: str = Field(default="", max_length=40)
    finished: str = Field(default="", max_length=40)
    stats: dict[str, HostStats] = Field(default_factory=dict, max_length=5000)


@router.post("/{connector_id}/ansible/results", status_code=202)
def ansible_results(connector_id: int, payload: PlaybookResult, request: Request, db: Session = Depends(get_db)):
    """Sent by the ProofOS callback plugin when a playbook ends: signed record, and alerts for failed hosts."""
    c = _inbound(db, connector_id, "ansible", _token(request))
    from app.services.monitoring import raise_alert

    devices = {d.hostname.lower(): d for d in db.query(Device).filter(Device.org_id == c.org_id).all()}
    failed = {h: s for h, s in payload.stats.items() if s.failures or s.unreachable}
    for host, s in failed.items():
        d = devices.get(host.lower())
        raise_alert(db, c.org_id, d.id if d else None, "ansible", "critical" if s.unreachable else "warning",
                    f"Ansible '{payload.playbook}' on {host}: {s.failures} failed, {s.unreachable} unreachable", key=f"{payload.playbook}:{host}")
    db.commit()
    totals = {k: sum(getattr(s, k) for s in payload.stats.values()) for k in ("ok", "changed", "failures", "unreachable", "skipped")}
    rec = emit(db, "ansible.playbook.completed", {"connector_id": c.id, "playbook": payload.playbook, "user": payload.user, "check_mode": payload.check_mode,
               "hosts": len(payload.stats), "failed_hosts": sorted(failed), "totals": totals, "started": payload.started, "finished": payload.finished},
               {"actor_id": f"ansible:{payload.user or 'unknown'}", "actor_type": "integration"}, {"org_id": c.org_id},
               {"reason": "Ansible playbook run"})
    c.last_status, c.last_message, c.last_sync_at = ("error" if failed else "ok"), f"{payload.playbook}: {len(payload.stats)} hosts, {len(failed)} failed", dt.datetime.now(dt.timezone.utc)
    db.commit()
    return {"accepted": True, "hosts": len(payload.stats), "failed_hosts": sorted(failed), "proof_id": rec.id}
