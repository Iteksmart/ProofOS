"""How far AI and automations may go on one client's computers.

default: the workspace's own settings decide. ask: nothing runs until a person approves. off: nothing is proposed or run.
The setting can only make things stricter than the workspace settings, never looser.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.models import Customer, Device

LEVELS = ("default", "ask", "off")


def for_device(db: Session, device: Device | None) -> str:
    if device is None or not device.customer_id:
        return "default"
    row = db.get(Customer, device.customer_id)
    if row is None or row.org_id != device.org_id:
        return "default"
    return row.ai_autonomy if row.ai_autonomy in LEVELS else "off"  # an unreadable setting fails closed
