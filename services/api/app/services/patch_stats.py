"""Patch statistics service for app/services/patch_stats.py."""

from __future__ import annotations

from sqlalchemy import and_, case, func, literal, select
from sqlalchemy.orm import Session

from app.models.models import Customer, Device, Patch


def success_rates(db: Session, org_id: int, days: int = 90) -> list[dict]:
    """
    Return per-customer patch success rates for one org.

    Parameters
    ----------
    db:
        SQLAlchemy session.
    org_id:
        Tenant/organization id; every query is filtered by this value.
    days:
        Retained for signature compatibility. ``Patch`` has no install or
        status-change timestamp, so a time window cannot be applied to
        installed/failed counts. ``created_at`` reflects when the patch
        record was created, not when it was deployed.

    Returns
    -------
    list[dict]
        One row per customer plus an ``Unassigned`` row for devices without
        a customer. Each dict contains ``customer``, ``installed``,
        ``failed``, ``success_percent`` (``None`` when there are no
        attempts), and ``pending``.
    """
    installed = case((Patch.status == "installed", 1), else_=0)
    failed = case((Patch.status == "failed", 1), else_=0)
    pending = case((Patch.status == "pending", 1), else_=0)

    customer_expr = func.coalesce(Customer.name, literal("Unassigned"))

    stmt = (
        select(
            customer_expr.label("customer"),
            func.sum(installed).label("installed_count"),
            func.sum(failed).label("failed_count"),
            func.sum(pending).label("pending_count"),
        )
        .select_from(Patch)
        .join(Device, Patch.device_id == Device.id)
        .outerjoin(
            Customer,
            and_(Device.customer_id == Customer.id, Customer.org_id == org_id),
        )
        .where(Patch.org_id == org_id)
        .where(Device.org_id == org_id)
        .group_by(customer_expr)
        .order_by(customer_expr)
    )

    rows = db.execute(stmt).all()

    result: list[dict] = []
    for customer, installed_count, failed_count, pending_count in rows:
        installed_count = int(installed_count or 0)
        failed_count = int(failed_count or 0)
        pending_count = int(pending_count or 0)

        attempts = installed_count + failed_count
        success_percent = (
            round(installed_count / attempts * 100, 2) if attempts else None
        )

        result.append(
            {
                "customer": customer,
                "installed": installed_count,
                "failed": failed_count,
                "success_percent": success_percent,
                "pending": pending_count,
            }
        )

    return result
