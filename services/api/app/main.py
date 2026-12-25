from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware

from app.api import m365 as m365_api, migrate, playbooks, ai, analytics, approvals, audits, auth, automations, changes, cmdb, consulting, devices, enclaves, integrations, itechsmart, knowledge, mcp_registry, monitor, onboarding, ops, patches, proof, push, remote, scripts, secrets, sso, tickets, time_tracking, vms
from app.core import pubsub
from app.core.config import get_settings
from app.core.db import check_db, init_db
from app.core.security import decode_token
from app.api import reports, search
from app.api import automation as automation_api
from app.api import sales as sales_api
from app.api import access_map as access_map_api
from app.api import network_devices as network_devices_api
from app.api import storage as storage_api
from app.api import backups as backups_api
from app.api import autofix as autofix_api
from app.api import vybe as vybe_api
from app.api import continuum as continuum_api
from app.api import power as power_api
from app.api import defence as defence_api
from app.api import investigations
from app.api import plans as plans_api
from app.api import passkeys as passkeys_api
from app.api import scim as scim_api
from app.api import connectors
from app.services import metrics
from app.services import plans as plans_svc
from app.api import access, dashboards, software, fleet, recovery, telemetry, topology
from app.api import billing, customers, home, patching, thresholds
from app.api import agent, agent_fleet, anchors, terminal, posture, portal, slos, vulnerabilities

settings = get_settings()
logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger("proofos")

_ws_subscribers: dict[WebSocket, int | None] = {}


def _events_for_org(events: list[dict], org_id: int | None) -> list[dict]:
    if org_id is None:
        return []
    return [event for event in events if event.get("org_id") == org_id]


async def _broadcast_loop() -> None:
    while True:
        await asyncio.sleep(0.5)
        events = pubsub.drain()
        if not events:
            continue
        for ws, ws_org in list(_ws_subscribers.items()):
            # Tenant events must never fall through to every connected client.
            # Events without an org are intentionally omitted from tenant feeds.
            relevant = _events_for_org(events, ws_org)
            if not relevant:
                continue
            try:
                await ws.send_text(json.dumps({"events": relevant}))
            except Exception:
                _ws_subscribers.pop(ws, None)


async def _status_sync_loop() -> None:
    from app.core.db import SessionLocal
    from app.services.cmdb_sync import backfill
    from app.services.patch_scan import interrupt_overdue_scans
    from app.services.status_sync import sync_device_statuses

    needs_cmdb_backfill = True
    while True:
        await asyncio.sleep(60)
        try:
            def sweep() -> None:
                db = SessionLocal()
                try:
                    sync_device_statuses(db)
                    interrupt_overdue_scans(db)
                    if needs_cmdb_backfill:
                        backfill(db)
                finally:
                    db.close()

            await asyncio.to_thread(sweep)  # never on the event loop: it walks every device
            needs_cmdb_backfill = False
            metrics.job_ran("status_sync")
        except Exception as e:  # noqa: BLE001
            metrics.job_failed("status_sync")
            log.warning("status sync error: %s", e)


async def _patch_policy_loop() -> None:
    from app.core.db import SessionLocal
    from app.services.patching import run_due_policies

    while True:
        await asyncio.sleep(300)
        try:
            def policies() -> None:
                db = SessionLocal()
                try:
                    run_due_policies(db)
                finally:
                    db.close()

            await asyncio.to_thread(policies)
            metrics.job_ran("patch_policies")
        except Exception as e:  # noqa: BLE001
            metrics.job_failed("patch_policies")
            log.warning("patch policy scheduler error: %s", e)


async def _anchor_loop() -> None:
    """Timestamp the ledger head with an independent authority on a fixed interval."""
    import os

    from app.core.db import SessionLocal
    from app.services.anchoring import anchor_now

    minutes = int(os.getenv("PROOF_ANCHOR_INTERVAL_MINUTES", "60"))
    if minutes <= 0:
        return
    while True:
        await asyncio.sleep(minutes * 60)
        try:
            db = SessionLocal()
            try:
                await asyncio.to_thread(anchor_now, db)
            finally:
                db.close()
            metrics.job_ran("proof_anchor")
        except Exception as e:  # noqa: BLE001 - an unreachable authority must not stop the API
            metrics.job_failed("proof_anchor")
            log.warning("proof anchoring failed: %s", e)


async def _vulnerability_loop() -> None:
    """Re-match every tenant's installed software against OSV once a day (configurable)."""
    import os

    from app.core.db import SessionLocal
    from app.models.models import Org
    from app.services import vulnerability_jobs
    import time

    hours = float(os.getenv("VULN_SCAN_INTERVAL_HOURS", "24"))
    next_daily = time.monotonic() + hours * 3600
    while True:
        await asyncio.sleep(5)
        try:
            if hours > 0 and time.monotonic() >= next_daily:
                def queue_daily():
                    with SessionLocal() as db:
                        for org_id in [o.id for o in db.query(Org).all()]:
                            vulnerability_jobs.queue(db, org_id, vulnerability_jobs.SYSTEM)
                await asyncio.to_thread(queue_daily)
                next_daily = time.monotonic() + hours * 3600
            await asyncio.to_thread(vulnerability_jobs.dispatch)
            metrics.job_ran("vulnerabilities")
        except Exception as e:  # noqa: BLE001 - provider outages must not stop schedulers
            metrics.job_failed("vulnerabilities")
            log.warning("vulnerability job scheduler failed: %s", e)


async def _security_monitor_loop() -> None:
    """24/7 security monitoring: Nemotron reviews each protected workspace when its facts change, at least daily."""
    import os

    from app.core.db import SessionLocal
    from app.services import security_monitor

    minutes = float(os.getenv("PROOFOS_SECURITY_MONITOR_MINUTES", "60"))
    if minutes <= 0:
        return
    await asyncio.sleep(120)  # let the API settle after a restart
    while True:
        db = SessionLocal()
        try:
            reviewed = await asyncio.to_thread(security_monitor.sweep, db)
            if reviewed:
                log.info("security monitor reviewed %s workspace(s)", reviewed)
            metrics.job_ran("security_monitor")
        except Exception as e:  # noqa: BLE001 - the monitor must keep running
            metrics.job_failed("security_monitor")
            db.rollback()
            log.warning("security monitor sweep failed: %s", e)
        finally:
            db.close()
        await asyncio.sleep(minutes * 60)


async def _slo_loop() -> None:
    """Evaluate every SLO each minute so error-budget burn pages promptly."""
    from app.core.db import SessionLocal
    from app.models.models import ServiceSlo
    from app.services.slo import check

    while True:
        await asyncio.sleep(60)
        db = SessionLocal()
        try:
            for org_id in {o for (o,) in db.query(ServiceSlo.org_id).distinct().all()}:
                await asyncio.to_thread(check, db, org_id)
            metrics.job_ran("slos")
        except Exception as e:  # noqa: BLE001
            metrics.job_failed("slos")
            db.rollback()
            log.warning("SLO evaluation failed: %s", e)
        finally:
            db.close()


async def _monitor_loop() -> None:
    """Run saved monitors (ping / tcp / http / snmp) when they are due."""
    from app.core.db import SessionLocal
    from app.services import monitoring

    def sweep() -> None:
        db = SessionLocal()
        try:
            try:
                from app.services import rollouts

                rollouts.sweep(db)  # promote healthy, soaked rings; pause failing ones
                from app.services import backups as backup_svc

                backup_svc.sweep(db)  # missed backups, runs that never reported back
                from app.services import autofix as autofix_svc

                autofix_svc.sweep(db)  # Nemotron fixes from the approved list; tickets opened and closed by themselves
                from app.services import change_postcheck

                change_postcheck.sweep(db)  # ten minutes after a change: did the computers it touched come back healthy
                monitoring.release_held(db)  # before incidents and push: what maintenance windows held back and is still true
                from app.services import incidents as incident_svc

                incident_svc.sweep(db)  # before push: related alerts become one incident, one notification
                from app.services import webpush

                webpush.sweep(db)  # phone notifications: new critical alerts and approvals waiting
                from app.services import continuum as continuum_svc

                continuum_svc.follow_drills(db)  # recovery drills: measure restore time and data age
                continuum_svc.watch_readiness(db)  # a ready service that stops being ready opens a ticket
                from app.services import escalation

                escalation.sweep(db)  # alerts nobody acknowledged are sent again
                from app.services import billing_jobs

                billing_jobs.sweep(db)  # monthly invoices and overdue reminders, for workspaces that asked
                from app.services import home_jobs

                home_jobs.sweep(db)  # households: new devices on the Wi-Fi and the weekly email
                from app.services import retention

                from app.services import patch_verify

                patch_verify.sweep(db)  # patches waiting on a restart get their confirming scan
                from app.services import remote_support

                remote_support.close_stale(db)  # before retention: links whose time or approval ran out
                retention.sweep(db)  # old terminal recordings, and signed records of access that expired
                metrics.job_ran("sweeps")
            except Exception as exc:  # noqa: BLE001
                db.rollback()
                metrics.job_failed("sweeps")
                log.warning("rollout sweep failed: %s", exc)
            for m in monitoring.due(db):
                try:
                    monitoring.run_definition(db, m)
                except Exception as exc:  # noqa: BLE001 - one bad monitor must not stop the rest
                    db.rollback()
                    log.warning("monitor %s failed: %s", m.id, exc)
        finally:
            db.close()

    while True:
        await asyncio.sleep(15)
        try:
            await asyncio.to_thread(sweep)
            metrics.job_ran("monitors")
        except Exception as e:  # noqa: BLE001
            metrics.job_failed("monitors")
            log.warning("monitor scheduler error: %s", e)


async def _defence_loop() -> None:
    """Endpoint defence: second opinions from Nemotron, proposals, automatic containment under guardrails, event retention."""
    from app.core.db import SessionLocal
    from app.services import secdetect, secrespond

    def work(prune: bool) -> None:
        db = SessionLocal()
        try:
            secrespond.sweep(db)
            if prune:
                secdetect.prune(db)
        finally:
            db.close()

    tick = 0
    while True:
        await asyncio.sleep(30)
        tick += 1
        try:
            await asyncio.to_thread(work, tick % 120 == 0)
            metrics.job_ran("defence")
        except Exception as e:  # noqa: BLE001
            metrics.job_failed("defence")
            log.warning("defence loop failed: %s", e)


async def _scheduler_leader() -> None:
    """Run the background schedulers in exactly one API process (Redis lock); take over if the leader dies."""
    from app.services import push_bridge

    loops = (_status_sync_loop, _patch_policy_loop, _anchor_loop, _vulnerability_loop, _security_monitor_loop, _slo_loop, _monitor_loop, _defence_loop)
    tasks: list[asyncio.Task] = []
    try:
        while True:
            leading = await asyncio.to_thread(push_bridge.try_lead)
            if leading and not tasks:
                log.info("this process runs the schedulers (%s)", push_bridge.PROCESS_ID)
                tasks = [asyncio.create_task(loop()) for loop in loops]
            elif not leading and tasks:
                log.warning("scheduler leadership lost; stopping schedulers here")
                for task in tasks:
                    task.cancel()
                tasks = []
            await asyncio.sleep(20)
    finally:
        for task in tasks:
            task.cancel()


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings.validate_production()
    init_db()
    from app.services import push_bridge

    push_bridge.start()
    metrics.start()
    broadcast = asyncio.create_task(_broadcast_loop())
    leader = asyncio.create_task(_scheduler_leader())
    log.info("ProofOS API ready env=%s db_ok=%s", settings.api_env, check_db())
    yield
    broadcast.cancel()
    leader.cancel()
    await asyncio.gather(leader, return_exceptions=True)
    push_bridge.stop_leading()  # the next process need not wait for the lock to expire
    metrics.flush()


from app.services.kill_switch import KillSwitchEngaged

app = FastAPI(
    title="ProofOS API",
    version="1.0.0",
    docs_url=None if settings.is_prod else "/docs",
    redoc_url=None if settings.is_prod else "/redoc",
    openapi_url=None if settings.is_prod else "/openapi.json",
    lifespan=lifespan,
)


class LogMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        start = time.perf_counter()
        try:
            resp = await call_next(request)
        except Exception:  # answered with a 500 further out
            metrics.request_done(request.method, metrics.route_name(request.scope), 500, time.perf_counter() - start)
            raise
        dur = (time.perf_counter() - start) * 1000
        metrics.request_done(request.method, metrics.route_name(request.scope), resp.status_code, dur / 1000)
        log.info("%s %s -> %s (%.1fms)", request.method, request.url.path, resp.status_code, dur)
        if settings.apm_enabled:
            try:
                import uuid

                from app.core.db import SessionLocal
                from app.models.models import TraceSpan

                db = SessionLocal()
                try:
                    db.add(TraceSpan(org_id=getattr(request.state, "org_id", None), trace_id=uuid.uuid4().hex[:32], span_id=uuid.uuid4().hex[:16], name=metrics.route_name(request.scope), method=request.method, path=metrics.route_name(request.scope), status_code=resp.status_code, duration_ms=round(dur, 2)))
                    db.commit()
                finally:
                    db.close()
            except Exception:
                pass
        return resp


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("X-XSS-Protection", "0")
        if settings.is_prod:
            resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        return resp


app.add_middleware(LogMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(Exception)
async def unhandled(request: Request, exc: Exception):
    log.exception("unhandled %s %s: %s", request.method, request.url.path, exc)
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=500, content={"ok": False, "error": "internal"})


@app.exception_handler(KillSwitchEngaged)
async def kill_switch_handler(request: Request, exc: Exception):
    from fastapi.responses import JSONResponse

    return JSONResponse(status_code=409, content={"ok": False, "error": str(exc)})


app.add_exception_handler(scim_api.ScimError, scim_api.scim_error)


@app.get("/health")
def health():
    db_ok = check_db()
    # Body and HTTP status must agree (no ok:true + 503).
    if db_ok:
        return {"ok": True, "status": "ok", "platform": "ProofOS", "version": "1.0.0", "db": "ok"}
    from fastapi import Response

    return Response(
        content='{"ok": false, "status": "degraded", "platform": "ProofOS", "version": "1.0.0", "db": "unreachable"}',
        status_code=503,
        media_type="application/json",
    )


@app.api_route("/ready", methods=["GET", "HEAD"])
def ready():
    """200 only when this process can do its whole job; 503 names what is missing."""
    from fastapi.responses import JSONResponse

    from app.services import readiness

    checks = readiness.checks()
    ok = all(checks.values())
    return JSONResponse(status_code=200 if ok else 503, headers={"Cache-Control": "no-store"},
                        content={"ok": ok, "status": "ready" if ok else "not_ready", "checks": {k: "ok" if v else "failed" for k, v in checks.items()}})


@app.get("/metrics", dependencies=[Depends(automation_api.require_scope("health"))])
def prometheus_metrics():
    """Prometheus format. Needs an automation key with the "health" scope; the public website does not forward it."""
    from fastapi.responses import PlainTextResponse

    return PlainTextResponse(metrics.render(), media_type="text/plain; version=0.0.4; charset=utf-8", headers={"Cache-Control": "no-store"})


@app.get("/")
def root():
    return {
        "service": "proofos-api",
        "version": "1.0.0",
        "docs": "/docs",
        "proof": "GET /v1/proof",
        "verify": "GET /v1/proof/verify/{id}",
        "chain": "GET /v1/proof/chain",
        "ai": "POST /v1/ai/ask",
        "auth": "POST /v1/auth/bootstrap",
    }


@app.get("/.well-known/agent.json")
def agent_card():
    """A2A agent card (discovery for MCP / A2A clients)."""
    return {
        "name": "ProofOS",
        "description": "Autonomous IT operations platform with proof-verified actions (Detect · Decide · Do · Prove).",
        "version": "1.0.0",
        "capabilities": {"mcp": True, "a2a": True, "streaming": True},
        "defaultInputModes": ["text"],
        "defaultOutputModes": ["text"],
        "endpoints": {"mcp_tools": "/v1/mcp/tools", "events": "/v1/ws/events", "health": "/health"},
    }


WS_RECHECK_SECONDS = 20


def _ws_session_ok(claims: dict) -> bool:
    """The same rules as an ordinary request: a live session, and a second factor where the workspace requires one."""
    from app.core.db import SessionLocal
    from app.core.security import session_ok
    from app.models.models import Org, User

    sub_ = str(claims["sub"])
    with SessionLocal() as db:
        user = db.get(User, int(sub_)) if sub_.isdigit() else db.query(User).filter(User.email == sub_).first()
        if not session_ok(user, claims):
            return False
        if user.totp_enabled or claims.get("auth_method", "password") != "password":
            return True
        org = db.get(Org, user.org_id)
        return not (org and org.require_mfa)


@app.websocket("/v1/ws/events")
async def ws_events(ws: WebSocket):
    token = ws.query_params.get("token", "")
    org_id = None
    try:
        claims = decode_token(token)
        org_id = claims.get("org_id")
        if not isinstance(org_id, int) or org_id < 1 or not claims.get("sub"):
            raise ValueError("missing user or organization claim")
        if claims.get("purpose") or not await asyncio.to_thread(_ws_session_ok, claims):
            raise ValueError("not an accepted sign-in")
    except Exception:
        await ws.close(code=1008)
        return
    await ws.accept()
    _ws_subscribers[ws] = org_id

    async def watch_session():
        while True:
            await asyncio.sleep(WS_RECHECK_SECONDS)
            if not await asyncio.to_thread(_ws_session_ok, claims):
                _ws_subscribers.pop(ws, None)  # no more events, even if closing is slow
                await ws.close(code=1008)
                return

    watcher = asyncio.create_task(watch_session())
    try:
        while True:
            await ws.receive_text()
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        watcher.cancel()
        _ws_subscribers.pop(ws, None)


app.include_router(auth.router, prefix="/v1/auth", tags=["auth"])
app.include_router(passkeys_api.router, prefix="/v1/auth/passkeys", tags=["auth"])
app.include_router(proof.router, prefix="/v1/proof", tags=["proof"])
app.include_router(migrate.router, prefix="/v1/migrate", tags=["migrate"])
app.include_router(m365_api.router, prefix="/v1/m365", tags=["m365"])
app.include_router(devices.router, prefix="/v1/devices", tags=["devices"])
app.include_router(tickets.router, prefix="/v1/tickets", tags=["tickets"])
app.include_router(scripts.router, prefix="/v1/scripts", tags=["scripts"])
app.include_router(automations.router, prefix="/v1/automations", tags=["automations"])
app.include_router(monitor.router, prefix="/v1/monitor", tags=["monitor"])
app.include_router(ai.router, prefix="/v1/ai", tags=["ai"])
app.include_router(approvals.router, prefix="/v1/approvals", tags=["approvals"])
app.include_router(audits.router, prefix="/v1/audits", tags=["audits"], dependencies=[Depends(plans_svc.gate("compliance"))])
app.include_router(onboarding.router, prefix="/v1/onboarding", tags=["onboarding"], dependencies=[Depends(plans_svc.gate("psa"))])
app.include_router(consulting.router, prefix="/v1/consulting", tags=["consulting"], dependencies=[Depends(plans_svc.gate("psa"))])
app.include_router(cmdb.router, prefix="/v1/cmdb", tags=["cmdb"])
app.include_router(knowledge.router, prefix="/v1/knowledge", tags=["knowledge"])
app.include_router(playbooks.router, prefix="/v1/playbooks", tags=["playbooks"])
app.include_router(secrets.router, prefix="/v1/secrets", tags=["secrets"])
app.include_router(time_tracking.router, prefix="/v1/time", tags=["time"], dependencies=[Depends(plans_svc.gate("psa"))])
app.include_router(vms.router, prefix="/v1/vms", tags=["vms"])
app.include_router(remote.router, prefix="/v1/remote", tags=["remote"], dependencies=[Depends(plans_svc.gate("remote"))])
app.include_router(patches.router, prefix="/v1/patches", tags=["patches"])
app.include_router(push.router, prefix="/v1/push", tags=["push"])
app.include_router(sso.router, prefix="/v1/sso", tags=["sso"])
app.include_router(scim_api.router, prefix="/v1/scim", tags=["provisioning"])
app.include_router(ops.router, prefix="/v1/ops", tags=["ops"])
app.include_router(enclaves.router, prefix="/v1/enclaves", tags=["enclaves"], dependencies=[Depends(plans_svc.gate("security"))])
app.include_router(changes.router, prefix="/v1/changes", tags=["changes"], dependencies=[Depends(plans_svc.gate("psa"))])
app.include_router(analytics.router, prefix="/v1/analytics", tags=["analytics"])
app.include_router(integrations.router, prefix="/v1/integrations", tags=["integrations"])
app.include_router(reports.router, prefix="/v1/reports", tags=["reports"], dependencies=[Depends(plans_svc.gate("compliance"))])
app.include_router(search.router, prefix="/v1/search", tags=["search"])
app.include_router(investigations.router, prefix="/v1/ai", tags=["investigations"])
app.include_router(access.router, prefix="/v1/access", tags=["privileged access"], dependencies=[Depends(plans_svc.gate("security"))])
app.include_router(recovery.router, prefix="/v1/recovery", tags=["recovery"])
app.include_router(topology.router, prefix="/v1/topology", tags=["topology"])
app.include_router(fleet.router, prefix="/v1/fleet", tags=["fleet"])
app.include_router(patching.router, prefix="/v1/patching", tags=["patching"])
app.include_router(home.router, prefix="/v1/home", tags=["home"])
app.include_router(thresholds.router, prefix="/v1/thresholds", tags=["thresholds"])
app.include_router(customers.router, prefix="/v1/customers", tags=["customers"], dependencies=[Depends(plans_svc.gate("psa"))])
app.include_router(billing.router, prefix="/v1/billing", tags=["billing"], dependencies=[Depends(plans_svc.gate("psa"))])
app.include_router(anchors.router, prefix="/v1/anchors", tags=["anchors"], dependencies=[Depends(plans_svc.gate("timestamps"))])
app.include_router(vulnerabilities.router, prefix="/v1/vulnerabilities", tags=["vulnerabilities"])
from app.api import client_reports
from app.api import client_docs
app.include_router(client_docs.router, prefix="/v1/client-docs", tags=["client documentation"], dependencies=[Depends(plans_svc.gate("psa"))])
from app.api import service_desk
app.include_router(service_desk.router, prefix="/v1/service-desk", tags=["service desk"], dependencies=[Depends(plans_svc.gate("psa"))])
from app.api import incidents as incidents_api
app.include_router(incidents_api.router, prefix="/v1/incidents", tags=["incidents"])
app.include_router(client_reports.router, prefix="/v1/client-reports", tags=["client-reports"], dependencies=[Depends(plans_svc.gate("compliance"))])
app.include_router(client_reports.public_router, prefix="/v1/client-report-view", tags=["client-reports"])
app.include_router(portal.router, prefix="/v1/portal", tags=["portal"], dependencies=[Depends(plans_svc.gate("psa"))])
app.include_router(slos.router, prefix="/v1/slos", tags=["slos"])
app.include_router(agent_fleet.router, prefix="/v1/agent/fleet", tags=["agent"])
app.include_router(agent.router, prefix="/v1/agent", tags=["agent"])
app.include_router(terminal.router, tags=["remote"])
app.include_router(posture.router, prefix="/v1/posture", tags=["posture"], dependencies=[Depends(plans_svc.gate("security"))])
app.include_router(telemetry.router, prefix="/v1/telemetry", tags=["telemetry"], dependencies=[Depends(plans_svc.gate("telemetry"))])
app.include_router(dashboards.router, prefix="/v1/dashboards", tags=["dashboards"], dependencies=[Depends(plans_svc.gate("telemetry"))])
app.include_router(software.router, prefix="/v1/software", tags=["software"])
app.include_router(plans_api.router, prefix="/v1/plans", tags=["plans"])
app.include_router(connectors.router, prefix="/v1/connectors", tags=["connectors"], dependencies=[Depends(plans_svc.gate("integrations"))])
app.include_router(itechsmart.router, prefix="/v1/itechsmart", tags=["itechsmart"])
app.include_router(mcp_registry.router, prefix="/v1/mcp", tags=["mcp"])
app.include_router(automation_api.router, prefix="/v1/automation", tags=["automation"])
app.include_router(sales_api.router, prefix="/v1", tags=["sales"])
app.include_router(access_map_api.router, prefix="/v1/access-map", tags=["access map"])
app.include_router(network_devices_api.router, prefix="/v1/network-devices", tags=["network devices"], dependencies=[Depends(plans_svc.gate("rmm"))])
app.include_router(storage_api.router, prefix="/v1/storage", tags=["storage"], dependencies=[Depends(plans_svc.gate("rmm"))])
app.include_router(backups_api.router, prefix="/v1/backups", tags=["backups"], dependencies=[Depends(plans_svc.gate("rmm"))])
app.include_router(autofix_api.router, prefix="/v1/autofix", tags=["autofix"], dependencies=[Depends(plans_svc.gate("rmm"))])
app.include_router(vybe_api.router, prefix="/v1/vybe", tags=["vybe"])
app.include_router(continuum_api.router, prefix="/v1/continuum", tags=["continuum"], dependencies=[Depends(plans_svc.gate("rmm"))])
app.include_router(power_api.router, prefix="/v1/power", tags=["power"], dependencies=[Depends(plans_svc.gate("rmm"))])
app.include_router(defence_api.router, prefix="/v1/defence", tags=["defence"], dependencies=[Depends(plans_svc.gate("security"))])
