"""AI security review with Nemotron: posture, vulnerabilities, alerts, patches, exposed services and Active
Directory hygiene for one endpoint or the whole fleet, ranked into findings with concrete fixes.

The model only reads facts ProofOS already holds and only proposes; it changes nothing. If the AI bridge
is unavailable or returns something unusable, a rule-based review over the same facts is returned, and
the response says which engine produced it. Every review is a signed record with a hash of its inputs.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re

from sqlalchemy.orm import Session

from app.models.models import Alert, Connector, Device, DevicePosture, Patch, Script, ScriptRun, VulnerabilityFinding
from app.services import active_directory, kev

log = logging.getLogger("proofos.security_ai")
SEVERITIES = ("critical", "high", "medium", "low")
SYSTEM = (
    "You are a security analyst for an IT operations platform. You receive JSON facts about a customer's endpoints. "
    "Return ONLY a JSON object: {\"risk_level\": \"critical|high|medium|low\", \"summary\": \"two sentences\", "
    "\"findings\": [{\"title\": str, \"severity\": \"critical|high|medium|low\", \"evidence\": str, \"recommendation\": str, "
    "\"endpoints\": [hostnames]}]}. Rank by real-world exploitability; anything with actively_exploited=true (CISA KEV) comes first. Use only the facts given; never invent endpoints, "
    "CVEs or numbers. Recommendations must be specific actions an IT team can take, and anything destructive must say it "
    "needs approval. At most 10 findings."
)


def gather(db: Session, org_id: int, device_id: int | None = None) -> dict:
    devices = db.query(Device).filter(Device.org_id == org_id)
    if device_id:
        devices = devices.filter(Device.id == device_id)
    devs = {d.id: d for d in devices.limit(2000).all()}
    ids = list(devs)
    name = lambda i: devs[i].hostname if i in devs else f"#{i}"  # noqa: E731
    posture = []
    for row in db.query(DevicePosture).filter(DevicePosture.org_id == org_id, DevicePosture.device_id.in_(ids)).all():
        failed = [c.get("label") for c in json.loads(row.results or "[]") if c.get("status") == "fail" and c.get("required")]
        if failed:
            posture.append({"endpoint": name(row.device_id), "failing": failed})
    vulns = {}
    known = kev.catalog()
    for v in db.query(VulnerabilityFinding).filter(VulnerabilityFinding.org_id == org_id, VulnerabilityFinding.device_id.in_(ids),
                                                    VulnerabilityFinding.status == "open").limit(500).all():
        key = (v.vuln_id, v.package)
        item = vulns.setdefault(key, {"id": v.vuln_id, "package": v.package, "severity": v.severity, "fixed_in": v.fixed_version,
                                      "summary": (v.summary or "")[:160], "endpoints": [],
                                      "actively_exploited": bool(kev.match(v.vuln_id, json.loads(v.aliases or "[]"), known))})
        item["endpoints"].append(name(v.device_id))
    alerts = [{"endpoint": name(a.device_id) if a.device_id else "", "severity": a.severity, "kind": a.kind, "message": (a.message or "")[:200]}
              for a in db.query(Alert).filter(Alert.org_id == org_id, Alert.acked.is_(False)).order_by(Alert.id.desc()).limit(40).all()
              if not device_id or a.device_id == device_id]
    patches = {}
    for p in db.query(Patch).filter(Patch.org_id == org_id, Patch.device_id.in_(ids), Patch.status.in_(["pending", "failed"]),
                                    Patch.severity.in_(["critical", "important"])).limit(400).all():
        patches.setdefault(p.name, {"patch": p.name, "severity": p.severity, "endpoints": []})["endpoints"].append(name(p.device_id))
    exposed = _exposed_services(db, org_id)
    endpoints = [{"name": d.hostname, "os": d.os, "type": d.device_type, "status": d.status, "agent": bool(d.agent_version),
                  "reboot_required": d.reboot_required, "remote_exec": d.agent_exec_enabled} for d in list(devs.values())[:200]]
    ad = None
    if not device_id:
        conn = db.query(Connector).filter(Connector.org_id == org_id, Connector.kind == "active_directory").first()
        snap = latest_ad_snapshot(db, conn) if conn else None
        if snap:
            ad = {"summary": {k: v for k, v in active_directory.summary(snap).items() if k != "gpo_list"},
                  "findings": [{k: f[k] for k in ("severity", "title", "detail")} for f in active_directory.findings(snap)]}
    return {"scope": name(device_id) if device_id else "fleet", "endpoint_count": len(devs), "endpoints": endpoints,
            "posture_failures": posture[:100], "open_vulnerabilities": sorted(vulns.values(), key=lambda v: (not v["actively_exploited"], SEVERITIES.index(v["severity"]) if v["severity"] in SEVERITIES else 9))[:60],
            "open_alerts": alerts, "missing_important_patches": list(patches.values())[:60], "exposed_services": exposed[:60],
            "active_directory": ad}


def _exposed_services(db: Session, org_id: int) -> list[dict]:
    from app.services import discovery

    runs = db.query(ScriptRun).join(Script, Script.id == ScriptRun.script_id).filter(
        ScriptRun.org_id == org_id, Script.name == discovery.SWEEP_SCRIPT, ScriptRun.status == "completed").order_by(ScriptRun.id.desc()).limit(5).all()
    seen = {}
    for r in runs:
        for row in discovery.parse_sweep(r.output or ""):
            risky = [s for s in row["services"] if s in {"rdp", "smb", "vnc", "windows-rpc", "http"}]
            if risky:
                seen.setdefault(row["ip"], {"ip": row["ip"], "hostname": row.get("hostname", ""), "services": risky})
    return list(seen.values())


def latest_ad_snapshot(db: Session, conn: Connector) -> dict | None:
    cfg = json.loads(conn.config or "{}")
    run = db.query(ScriptRun).join(Script, Script.id == ScriptRun.script_id).filter(
        ScriptRun.org_id == conn.org_id, ScriptRun.device_id == cfg.get("dc_device_id"), Script.name == active_directory.SCRIPT_NAME,
        ScriptRun.status == "completed", ScriptRun.exit_code == 0).order_by(ScriptRun.id.desc()).first()
    return active_directory.parse(run.output) if run else None


def rule_based(facts: dict) -> dict:
    findings = []
    for v in facts["open_vulnerabilities"][:10]:
        findings.append({"title": f"{v['id']} in {v['package']}" + (" (actively exploited)" if v.get("actively_exploited") else ""),
                         "severity": "critical" if v.get("actively_exploited") else v["severity"] if v["severity"] in SEVERITIES else "medium",
                         "evidence": v["summary"] or "Known vulnerability in installed software.",
                         "recommendation": f"Update {v['package']}" + (f" to {v['fixed_in']}" if v["fixed_in"] else "") + " through a staged rollout.",
                         "endpoints": v["endpoints"][:20]})
    for e in facts["exposed_services"][:5]:
        findings.append({"title": f"{', '.join(e['services']).upper()} reachable on {e['ip']}", "severity": "high" if {"rdp", "smb", "vnc"} & set(e["services"]) else "medium",
                         "evidence": "Seen by a network sweep from an agent.", "recommendation": "Restrict to a management network or VPN; require MFA for remote access.",
                         "endpoints": [e["hostname"] or e["ip"]]})
    for p in facts["posture_failures"][:10]:
        findings.append({"title": f"{p['endpoint']} fails required security checks", "severity": "high", "evidence": ", ".join(p["failing"]),
                         "recommendation": "Fix the failing checks; its secure workspaces stay suspended until then.", "endpoints": [p["endpoint"]]})
    if facts["missing_important_patches"]:
        names = [p["patch"] for p in facts["missing_important_patches"][:5]]
        findings.append({"title": f"{len(facts['missing_important_patches'])} important patches not installed", "severity": "high",
                         "evidence": ", ".join(names), "recommendation": "Approve them in a patch policy with a pilot ring.",
                         "endpoints": sorted({e for p in facts["missing_important_patches"] for e in p["endpoints"]})[:20]})
    for f in (facts.get("active_directory") or {}).get("findings", [])[:5]:
        findings.append({"title": f["title"], "severity": {"critical": "critical", "warning": "medium", "info": "low"}[f["severity"]],
                         "evidence": "Active Directory review.", "recommendation": f["detail"], "endpoints": []})
    findings.sort(key=lambda f: SEVERITIES.index(f["severity"]))
    level = findings[0]["severity"] if findings else "low"
    return {"risk_level": level, "summary": f"{len(findings)} issues found across {facts['endpoint_count']} endpoints." if findings else
            "No open security issues in the data ProofOS holds.", "findings": findings[:10]}


def _clean(data: dict, facts: dict) -> dict | None:
    if not isinstance(data, dict) or data.get("risk_level") not in SEVERITIES or not isinstance(data.get("findings"), list):
        return None
    known = {e["name"] for e in facts["endpoints"]} | {e["ip"] for e in facts["exposed_services"]} | {e["hostname"] for e in facts["exposed_services"]}
    out = []
    for f in data["findings"][:10]:
        if not isinstance(f, dict) or not f.get("title"):
            continue
        out.append({"title": str(f["title"])[:200], "severity": f.get("severity") if f.get("severity") in SEVERITIES else "medium",
                    "evidence": str(f.get("evidence", ""))[:600], "recommendation": str(f.get("recommendation", ""))[:600],
                    "endpoints": [e for e in (f.get("endpoints") or []) if isinstance(e, str) and e in known][:20]})  # drop invented hosts
    return {"risk_level": data["risk_level"], "summary": str(data.get("summary", ""))[:600], "findings": out}


def _last_json(text: str) -> dict | None:
    """The last complete JSON object carrying the expected keys; tolerates reasoning or an echoed schema before it."""
    decoder, found = json.JSONDecoder(), None
    for index, char in enumerate(text):
        if char == "{":
            try:
                value, _ = decoder.raw_decode(text, index)
            except ValueError:
                continue
            if isinstance(value, dict) and "risk_level" in value and "findings" in value:
                found = value
    return found


def assess(db: Session, org_id: int, device_id: int | None = None, facts: dict | None = None) -> dict:
    from app.services.llm import get_llm_client

    facts = facts if facts is not None else gather(db, org_id, device_id)
    digest = hashlib.sha256(json.dumps(facts, sort_keys=True, default=str).encode()).hexdigest()
    client = get_llm_client(org_id)
    result, engine, model = None, "rules", None
    if client is not None:
        for attempt in range(2):  # one retry: the model or the bridge occasionally fails once
            try:
                text = client.chat([{"role": "system", "content": SYSTEM}, {"role": "user", "content": json.dumps(facts, default=str)[:60000]}], max_tokens=6000)
                result = _clean(_last_json(text or ""), facts)
                ident = client.identity()
                engine, model = ident.get("engine"), ident.get("model")
                if result is not None:
                    break
                log.warning("AI security review attempt %s: unusable answer from %s", attempt + 1, engine)
            except Exception as exc:  # noqa: BLE001 - fall back to rules, and say so
                log.warning("AI security review attempt %s failed: %s", attempt + 1, type(exc).__name__)
                result = None
    if result is None:
        result, engine, model = rule_based(facts), ("rules (AI unavailable or unusable answer)" if client else "rules"), None
    return {"scope": facts["scope"], "engine": engine, "model": model, "facts_sha256": digest, **result, "counts": counts(facts)}


def counts(facts: dict) -> dict:
    return {"endpoints": facts["endpoint_count"], "vulnerabilities": len(facts["open_vulnerabilities"]),
            "actively_exploited": sum(1 for v in facts["open_vulnerabilities"] if v.get("actively_exploited")),
            "posture_failures": len(facts["posture_failures"]), "open_alerts": len(facts["open_alerts"]),
            "missing_patches": len(facts["missing_important_patches"]), "exposed_services": len(facts["exposed_services"])}
