"""User-built dashboards: saved panels over metrics, telemetry searches, fleet counts and monitors."""
from __future__ import annotations

import datetime as dt
import json
from typing import Annotated, Literal, Union

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import get_current_user
from app.models.models import Alert, Dashboard, Device, DevicePosture, MonitorDefinition, TelemetryEvent
from app.services import clickhouse_store, telemetry_query

router = APIRouter()


class MetricPanel(BaseModel):
    type: Literal["metric"]
    title: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=255)
    service: str = Field(default="", max_length=255)
    minutes: int = Field(default=60, ge=5, le=43200)


class QueryPanel(BaseModel):
    type: Literal["query_count"]
    title: str = Field(min_length=1, max_length=80)
    query: str = Field(default="", max_length=500)
    minutes: int = Field(default=60, ge=5, le=43200)


class FleetPanel(BaseModel):
    type: Literal["fleet"]
    title: str = Field(min_length=1, max_length=80)
    stat: Literal["online", "offline", "open_alerts", "critical_alerts", "non_compliant", "reboot_required"]


class MonitorsPanel(BaseModel):
    type: Literal["monitors"]
    title: str = Field(min_length=1, max_length=80)


Panel = Annotated[Union[MetricPanel, QueryPanel, FleetPanel, MonitorsPanel], Field(discriminator="type")]


class DashboardIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    panels: list[Panel] = Field(default_factory=list, max_length=24)


def _writer(user) -> None:
    if user.role not in {"admin", "manager", "engineer"}:
        raise HTTPException(status_code=403, detail="staff only")


def _out(d: Dashboard) -> dict:
    return {"id": d.id, "name": d.name, "panels": json.loads(d.panels or "[]"), "updated_at": d.updated_at}


def _own(db: Session, user, dashboard_id: int) -> Dashboard:
    d = db.query(Dashboard).filter(Dashboard.id == dashboard_id, Dashboard.org_id == user.org_id).first()
    if not d:
        raise HTTPException(status_code=404, detail="dashboard not found")
    return d


@router.get("")
def listing(db: Session = Depends(get_db), user=Depends(get_current_user)):
    return [_out(d) for d in db.query(Dashboard).filter(Dashboard.org_id == user.org_id).order_by(Dashboard.name).all()]


@router.post("", status_code=201)
def create(payload: DashboardIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    _check_queries(payload)
    d = Dashboard(org_id=user.org_id, name=payload.name, panels=json.dumps([p.model_dump() for p in payload.panels]),
                  created_by=user.id, updated_at=dt.datetime.now(dt.timezone.utc))
    db.add(d)
    db.commit()
    return _out(d)


@router.put("/{dashboard_id}")
def update(dashboard_id: int, payload: DashboardIn, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    _check_queries(payload)
    d = _own(db, user, dashboard_id)
    d.name, d.panels, d.updated_at = payload.name, json.dumps([p.model_dump() for p in payload.panels]), dt.datetime.now(dt.timezone.utc)
    db.commit()
    return _out(d)


@router.delete("/{dashboard_id}", status_code=204)
def delete(dashboard_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    _writer(user)
    db.delete(_own(db, user, dashboard_id))
    db.commit()


def _check_queries(payload: DashboardIn) -> None:
    for p in payload.panels:
        if isinstance(p, QueryPanel):
            try:
                telemetry_query.parse(p.query)
            except telemetry_query.QueryError as exc:
                raise HTTPException(status_code=422, detail=f"panel '{p.title}': {exc}") from exc


def _fleet(db: Session, org_id: int, stat: str) -> int:
    devices = db.query(Device).filter(Device.org_id == org_id)
    if stat in ("online", "offline"):
        from app.services.status_sync import effective_status

        return sum(effective_status(d) == stat for d in devices.all())
    if stat == "reboot_required":
        return devices.filter(Device.reboot_required.is_(True)).count()
    if stat == "non_compliant":
        return db.query(DevicePosture).filter(DevicePosture.org_id == org_id, DevicePosture.compliant.is_(False)).count()
    alerts = db.query(Alert).filter(Alert.org_id == org_id, Alert.acked.is_(False))
    return alerts.filter(Alert.severity == "critical").count() if stat == "critical_alerts" else alerts.count()


@router.get("/{dashboard_id}/data")
def data(dashboard_id: int, db: Session = Depends(get_db), user=Depends(get_current_user)):
    """Every panel's current data in one call."""
    from app.api.telemetry import metric_series

    d = _own(db, user, dashboard_id)
    now = dt.datetime.now(dt.timezone.utc)
    out = []
    for p in json.loads(d.panels or "[]"):
        kind = p.get("type")
        try:
            if kind == "metric":
                value = metric_series(name=p["name"], service=p.get("service") or None, minutes=p["minutes"], points=60, db=db, user=user)
            elif kind == "query_count":
                if clickhouse_store.enabled():
                    value = {"count": clickhouse_store.count(user.org_id, p.get("query") or "", p["minutes"])}
                else:
                    q = db.query(func.count(TelemetryEvent.id)).filter(TelemetryEvent.org_id == user.org_id,
                        TelemetryEvent.observed_at >= now - dt.timedelta(minutes=p["minutes"]))
                    condition = telemetry_query.parse(p.get("query") or "")
                    if condition is not None:
                        q = q.filter(condition)
                    value = {"count": q.scalar() or 0}
            elif kind == "fleet":
                value = {"count": _fleet(db, user.org_id, p["stat"])}
            elif kind == "monitors":
                rows = db.query(MonitorDefinition.last_status, func.count()).filter(MonitorDefinition.org_id == user.org_id,
                    MonitorDefinition.enabled.is_(True)).group_by(MonitorDefinition.last_status).all()
                value = {"by_status": {s: n for s, n in rows}}
            else:
                value = {"error": "unknown panel type"}
        except Exception as exc:  # noqa: BLE001 - one bad panel must not blank the dashboard
            value = {"error": str(exc)[:200]}
        out.append({**p, "data": value})
    return {"id": d.id, "name": d.name, "generated_at": now, "panels": out}
