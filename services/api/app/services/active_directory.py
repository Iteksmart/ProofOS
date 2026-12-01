"""Active Directory and Group Policy through the ProofOS agent on a domain controller.

No domain credentials are stored in ProofOS: a signed, read-only PowerShell job runs on a domain
controller the customer chooses, collects computers, user hygiene, privileged group members, the
password policy and every GPO, and returns it compressed. ProofOS imports the computers as endpoints
and turns the rest into security findings (stale and unsupported computers, stale or never-expiring
accounts, oversized admin groups, weak password policy, unlinked or disabled GPOs).
"""
from __future__ import annotations

import base64
import datetime as dt
import gzip
import hashlib
import json
import re
import secrets

from app.models.models import Device

SCRIPT_NAME = "ad-collect"
MARKER = "ADCOLLECT:"
STALE_DAYS = 90
UNSUPPORTED_OS = re.compile(r"windows (xp|vista|7|8(\.1)?)\b|server (2003|2008|2012)", re.IGNORECASE)

COLLECT_SCRIPT = r"""#proofos:shell=powershell
$ErrorActionPreference = 'Stop'
Import-Module ActiveDirectory
Import-Module GroupPolicy
$stale = (Get-Date).AddDays(-90)
$iso = { param($d) if ($d) { $d.ToUniversalTime().ToString('o') } else { $null } }
$domain = Get-ADDomain
$computers = @(Get-ADComputer -Filter * -Properties OperatingSystem,OperatingSystemVersion,LastLogonDate,Enabled,DNSHostName,IPv4Address | ForEach-Object {
  [ordered]@{ n = $_.Name; dns = $_.DNSHostName; os = $_.OperatingSystem; ver = $_.OperatingSystemVersion; ip = $_.IPv4Address;
              on = $_.Enabled; last = (& $iso $_.LastLogonDate); ou = ($_.DistinguishedName -replace '^CN=[^,]+,', '') } })
$users = @(Get-ADUser -Filter * -Properties LastLogonDate,Enabled,PasswordNeverExpires)
$enabled = @($users | Where-Object Enabled)
$staleUsers = @($enabled | Where-Object { $_.LastLogonDate -and $_.LastLogonDate -lt $stale } | Select-Object -First 300 | ForEach-Object { [ordered]@{ u = $_.SamAccountName; last = (& $iso $_.LastLogonDate) } })
$neverUsers = @($enabled | Where-Object PasswordNeverExpires | Select-Object -First 300 | ForEach-Object { $_.SamAccountName })
$admins = @(foreach ($g in 'Domain Admins','Enterprise Admins','Schema Admins','Administrators') {
  try { Get-ADGroupMember $g -Recursive | Where-Object objectClass -eq 'user' | ForEach-Object { [ordered]@{ g = $g; u = $_.SamAccountName } } } catch {} })
$linked = @($domain.LinkedGroupPolicyObjects) + @(Get-ADOrganizationalUnit -Filter * | ForEach-Object { $_.LinkedGroupPolicyObjects })
$linkedIds = @($linked | ForEach-Object { if ($_ -match '\{([0-9A-Fa-f-]{36})\}') { $Matches[1].ToLower() } } | Sort-Object -Unique)
$gpos = @(Get-GPO -All | ForEach-Object { [ordered]@{ name = $_.DisplayName; id = $_.Id.ToString().ToLower(); status = [string]$_.GpoStatus;
  modified = (& $iso $_.ModificationTime); linked = ($linkedIds -contains $_.Id.ToString().ToLower()) } })
$p = Get-ADDefaultDomainPasswordPolicy
$out = [ordered]@{ domain = $domain.DNSRoot; collected = (Get-Date).ToUniversalTime().ToString('o'); computers = $computers;
  users = [ordered]@{ total = $users.Count; enabled = $enabled.Count; stale = $staleUsers; never_expire = $neverUsers }; admins = $admins; gpos = $gpos;
  policy = [ordered]@{ min_length = $p.MinPasswordLength; complexity = $p.ComplexityEnabled; lockout = $p.LockoutThreshold;
                       max_age_days = [int]$p.MaxPasswordAge.TotalDays; history = $p.PasswordHistoryCount } }
$bytes = [Text.Encoding]::UTF8.GetBytes(($out | ConvertTo-Json -Depth 6 -Compress))
$ms = New-Object IO.MemoryStream
$gz = New-Object IO.Compression.GZipStream($ms, [IO.Compression.CompressionMode]::Compress)
$gz.Write($bytes, 0, $bytes.Length); $gz.Close()
Write-Output ('ADCOLLECT:' + [Convert]::ToBase64String($ms.ToArray()))
"""


def parse(output: str) -> dict | None:
    idx = (output or "").find(MARKER)
    if idx < 0:
        return None
    blob = output[idx + len(MARKER):].split()[0]
    try:
        return json.loads(gzip.decompress(base64.b64decode(blob)).decode("utf-8"))
    except (ValueError, OSError):
        return None


def _when(value) -> dt.datetime | None:
    try:
        d = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)
    except (TypeError, ValueError):
        return None


def findings(snap: dict, now: dt.datetime | None = None) -> list[dict]:
    now = now or dt.datetime.now(dt.timezone.utc)
    cutoff = now - dt.timedelta(days=STALE_DAYS)
    out: list[dict] = []

    def add(severity, title, detail, items=None):
        out.append({"severity": severity, "title": title, "detail": detail, "items": (items or [])[:50]})

    comps = snap.get("computers") or []
    stale = [c["n"] for c in comps if c.get("on") and (_when(c.get("last")) or now) < cutoff]
    if stale:
        add("warning", f"{len(stale)} enabled computer accounts not seen for {STALE_DAYS}+ days",
            "Disable or remove them: stale accounts are a common foothold.", stale)
    old = [f"{c['n']} ({c.get('os')})" for c in comps if c.get("on") and UNSUPPORTED_OS.search(c.get("os") or "")]
    if old:
        add("critical", f"{len(old)} computers run an unsupported Windows version", "They no longer receive security updates. Upgrade or isolate them.", old)
    users = snap.get("users") or {}
    if users.get("stale"):
        add("warning", f"{len(users['stale'])} enabled user accounts unused for {STALE_DAYS}+ days", "Disable accounts that are no longer needed.",
            [u["u"] for u in users["stale"]])
    if users.get("never_expire"):
        add("warning", f"{len(users['never_expire'])} enabled accounts have passwords that never expire",
            "Allow only for managed service accounts; rotate the rest.", users["never_expire"])
    admins = snap.get("admins") or []
    domain_admins = sorted({a["u"] for a in admins if a.get("g") in {"Domain Admins", "Enterprise Admins", "Schema Admins"}})
    if len(domain_admins) > 5:
        add("critical", f"{len(domain_admins)} accounts hold Domain, Enterprise or Schema Admin rights",
            "Keep this to a handful of named, separate admin accounts; use just-in-time access for the rest.", domain_admins)
    never = set(users.get("never_expire") or [])
    risky = sorted(never & set(domain_admins))
    if risky:
        add("critical", "Privileged accounts with non-expiring passwords", "Rotate these passwords and enforce expiry or a managed account.", risky)
    p = snap.get("policy") or {}
    if p:
        weak = []
        if (p.get("min_length") or 0) < 12:
            weak.append(f"minimum length {p.get('min_length')} (recommend 12+)")
        if not p.get("complexity"):
            weak.append("complexity off")
        if not p.get("lockout"):
            weak.append("no account lockout")
        if weak:
            add("warning", "Domain password policy is weak", "; ".join(weak) + ".")
    gpos = snap.get("gpos") or []
    unlinked = [g["name"] for g in gpos if not g.get("linked")]
    if unlinked:
        add("info", f"{len(unlinked)} Group Policy objects are not linked anywhere", "Unlinked GPOs do nothing; remove or link them.", unlinked)
    disabled = [g["name"] for g in gpos if str(g.get("status", "")).lower() == "allsettingsdisabled"]
    if disabled:
        add("info", f"{len(disabled)} Group Policy objects have all settings disabled", "Confirm these are intentional.", disabled)
    order = {"critical": 0, "warning": 1, "info": 2}
    return sorted(out, key=lambda f: order[f["severity"]])


def import_computers(db, org_id: int, snap: dict) -> dict:
    """Create or update an endpoint per enabled AD computer, matching existing endpoints by hostname."""
    from fastapi import HTTPException

    from app.services.plans import require_endpoint_capacity

    by_name = {d.hostname.lower(): d for d in db.query(Device).filter(Device.org_id == org_id).all()}
    created = updated = skipped = 0
    for c in snap.get("computers") or []:
        if not c.get("on") or not c.get("n"):
            continue
        name = str(c["n"])[:255]
        dev = by_name.get(name.lower()) or by_name.get(str(c.get("dns") or "").lower())
        os_name = " ".join(x for x in (c.get("os"), c.get("ver")) if x)[:100]
        if dev is None:
            try:
                require_endpoint_capacity(db, org_id)
            except HTTPException:
                skipped += 1
                continue
            dev = Device(org_id=org_id, hostname=name, os=os_name or "Windows", ip=str(c.get("ip") or "")[:50],
                         device_type="server" if "server" in os_name.lower() else "workstation", status="unknown",
                         cloud_provider="ad", cloud_id=name.lower(), cloud_region=str(c.get("ou") or "")[:80],
                         secret_hash=hashlib.sha256(secrets.token_bytes(32)).hexdigest())
            db.add(dev)
            by_name[name.lower()] = dev
            created += 1
        else:
            if not dev.agent_version:
                dev.os = os_name or dev.os
            dev.ip = str(c.get("ip") or "")[:50] or dev.ip
            if not dev.cloud_provider:
                dev.cloud_region = str(c.get("ou") or "")[:80]
            updated += 1
    db.flush()
    return {"created": created, "updated": updated, "skipped_over_limit": skipped}


def summary(snap: dict) -> dict:
    comps = snap.get("computers") or []
    users = snap.get("users") or {}
    gpos = snap.get("gpos") or []
    return {"domain": snap.get("domain"), "collected": snap.get("collected"), "computers": len(comps),
            "enabled_computers": sum(1 for c in comps if c.get("on")), "users": users.get("total"), "enabled_users": users.get("enabled"),
            "privileged_accounts": len({a["u"] for a in snap.get("admins") or []}), "gpos": len(gpos),
            "linked_gpos": sum(1 for g in gpos if g.get("linked")), "password_policy": snap.get("policy") or {},
            "gpo_list": [{"name": g["name"], "status": g.get("status"), "linked": g.get("linked"), "modified": g.get("modified")} for g in gpos][:500]}
