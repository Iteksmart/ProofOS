"""CISA Known Exploited Vulnerabilities (KEV): CVEs attackers are using right now.

A finding whose CVE is on this list is fixed before everything else, whatever its CVSS score. The
catalogue is public and refreshed once a day; if it cannot be fetched, the last good copy is used,
and with none at all findings are simply not flagged (never wrongly flagged).
"""
from __future__ import annotations

import json
import logging
import os
import pathlib
import threading
import time

import httpx

FEED = os.getenv("PROOFOS_KEV_URL", "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json")
CACHE = pathlib.Path(os.getenv("PROOFOS_KEV_CACHE", "/tmp/proofos-kev.json"))
MAX_AGE = 24 * 3600
log = logging.getLogger("proofos.kev")
_lock = threading.Lock()
_state: dict = {"loaded_at": 0.0, "entries": {}, "catalog_version": ""}


def _parse(doc: dict) -> dict[str, dict]:
    out = {}
    for v in doc.get("vulnerabilities") or []:
        cve = str(v.get("cveID") or "").upper()
        if cve.startswith("CVE-"):
            out[cve] = {"added": v.get("dateAdded", ""), "due": v.get("dueDate", ""), "name": v.get("vulnerabilityName", ""),
                        "ransomware": str(v.get("knownRansomwareCampaignUse", "")).lower() == "known",
                        "action": v.get("requiredAction", "")}
    return out


def catalog(transport: httpx.BaseTransport | None = None, force: bool = False) -> dict[str, dict]:
    """CVE id -> KEV entry. Fetched at most once a day; falls back to the disk cache, then to empty."""
    with _lock:
        if not force and _state["entries"] and time.time() - _state["loaded_at"] < MAX_AGE:
            return _state["entries"]
        try:
            with httpx.Client(timeout=20, transport=transport) as client:
                r = client.get(FEED)
                r.raise_for_status()
                doc = r.json()
            entries = _parse(doc)
            if entries:
                _state.update(loaded_at=time.time(), entries=entries, catalog_version=doc.get("catalogVersion", ""))
                try:
                    CACHE.write_text(json.dumps(doc), encoding="utf-8")
                except OSError:
                    pass
                return entries
        except Exception as exc:  # noqa: BLE001 - offline installs keep working
            log.warning("KEV catalogue unavailable: %s", type(exc).__name__)
        if not _state["entries"] and CACHE.exists():
            try:
                doc = json.loads(CACHE.read_text(encoding="utf-8"))
                _state.update(loaded_at=time.time() - MAX_AGE + 3600, entries=_parse(doc), catalog_version=doc.get("catalogVersion", ""))
            except (OSError, ValueError):
                pass
        else:
            _state["loaded_at"] = time.time() - MAX_AGE + 3600  # retry in an hour, not on every request
        return _state["entries"]


def version() -> str:
    return _state["catalog_version"]


def cves(vuln_id: str, aliases: list[str]) -> list[str]:
    return sorted({x.upper() for x in [vuln_id, *aliases] if isinstance(x, str) and x.upper().startswith("CVE-")})


def match(vuln_id: str, aliases: list[str], entries: dict[str, dict]) -> dict | None:
    for cve in cves(vuln_id, aliases):
        if cve in entries:
            return {"cve": cve, **entries[cve]}
    return None
