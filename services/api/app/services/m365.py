"""Microsoft 365 backup connections: verify access and describe how the collector reaches the tenant.

The server only checks that the credentials work (one sign-in and a short user count). The files themselves are copied
by the collector endpoint straight to the customer's own backup repository.
"""
from __future__ import annotations

import json
import re

import httpx

from app.models.models import M365Connection
from app.services import vault

GUID = re.compile(r"^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")
TENANT = re.compile(r"^([0-9a-fA-F-]{36}|[A-Za-z0-9][A-Za-z0-9.-]{1,120}\.[A-Za-z]{2,})$")
LOGIN = "https://login.microsoftonline.com"
GRAPH = "https://graph.microsoft.com/v1.0"


class M365Problem(Exception):
    pass


def verify(tenant: str, client_id: str, secret: str, transport: httpx.BaseTransport | None = None) -> int:
    """Sign in and list users. Returns how many users were found (first page); raises M365Problem with a readable reason."""
    try:
        with httpx.Client(transport=transport, timeout=30.0, follow_redirects=False) as c:
            r = c.post(f"{LOGIN}/{tenant}/oauth2/v2.0/token", data={
                "client_id": client_id, "client_secret": secret, "scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials"})
            if r.status_code != 200:
                try:
                    msg = (r.json().get("error_description") or "").splitlines()[0]
                except (ValueError, IndexError):
                    msg = ""
                raise M365Problem(f"Microsoft rejected the sign-in: {msg[:200] or r.status_code}")
            u = c.get(f"{GRAPH}/users?$select=id&$top=999", headers={"Authorization": f"Bearer {r.json()['access_token']}"})
            if u.status_code == 403:
                raise M365Problem("Signed in, but the app cannot list users. Grant the application permissions User.Read.All and Files.Read.All, then give admin consent.")
            if u.status_code != 200:
                raise M365Problem(f"Microsoft Graph returned {u.status_code}")
            return len(u.json().get("value", []))
    except httpx.HTTPError as exc:
        raise M365Problem(f"Could not reach Microsoft: {type(exc).__name__}") from exc


def task_block(conn: M365Connection | None) -> dict | None:
    """What the collector needs to copy the tenant's files. Sent only to the assigned endpoint, never stored in a task."""
    if conn is None:
        return None
    return {"tenant_id": conn.tenant_id, "client_id": conn.client_id, "client_secret": json.loads(vault.decrypt(conn.secret_enc))["secret"],
            "include_mail": bool(conn.include_mail), "include_sharepoint": bool(conn.include_sharepoint)}
