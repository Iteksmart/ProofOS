"""Home: tell the household admin when a new app appears on one of their computers."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.models import Alert, Device, Org


def note_new(db: Session, device: Device, old: dict, new: dict) -> None:
    org = db.get(Org, device.org_id)
    if not org or org.kind != "home":
        return
    before = {p.get("name") for p in old.get("software", [])}
    if not before:  # the first list only teaches what is normal
        return
    added = sorted({p.get("name") for p in new.get("software", [])} - before - {None, ""})
    if added:
        more = f" and {len(added) - 5} more" if len(added) > 5 else ""
        db.add(Alert(org_id=device.org_id, device_id=device.id, kind="home.new_app", severity="info",
                     message=f"New on {device.hostname}: {', '.join(added[:5])}{more}."[:500]))
