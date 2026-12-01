"""Slack, Microsoft Teams and PagerDuty: alerts (and urgent tickets) sent where the team works.

Slack and Teams receive a message for each new alert at or above the connector's minimum severity,
and a "resolved" message when it clears. PagerDuty receives an Events API v2 trigger with a stable
dedup key, and a resolve when the alert is acknowledged or recovers, so incidents close themselves.
"""
from __future__ import annotations

import json
import re

import httpx

from app.models.models import Connector
from app.services import vault

RANK = {"info": 0, "warning": 1, "critical": 2}
PD_EVENTS = "https://events.pagerduty.com/v2/enqueue"
_SLACK = re.compile(r"^https://hooks\.slack\.com/services/[A-Za-z0-9/_\-]+$")
_TEAMS = re.compile(r"^https://[A-Za-z0-9.\-]+\.(logic\.azure\.com|webhook\.office\.com|environment\.api\.powerplatform\.com)(:\d+)?/.+$")


def valid_webhook(kind: str, url: str) -> bool:
    return bool((_SLACK if kind == "slack" else _TEAMS).match(url or ""))


def _secret(conn: Connector) -> dict:
    return json.loads(vault.decrypt(conn.secret_enc)) if conn.secret_enc else {}


def wants(conn: Connector, severity: str) -> bool:
    minimum = json.loads(conn.config or "{}").get("min_severity") or ("critical" if conn.kind == "pagerduty" else "warning")
    return RANK.get(severity, 0) >= RANK.get(minimum, 1)


def _slack(text: str, detail: str, emoji: str) -> dict:
    return {"text": f"{emoji} {text}", "blocks": [{"type": "section", "text": {"type": "mrkdwn", "text": f"{emoji} *{text}*\n{detail}"}}]}


def _teams(text: str, detail: str, color: str) -> dict:
    card = {"type": "AdaptiveCard", "$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "version": "1.4",
            "body": [{"type": "TextBlock", "text": text, "weight": "Bolder", "wrap": True, "color": color},
                     {"type": "TextBlock", "text": detail, "wrap": True, "isSubtle": True}]}
    return {"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "content": card}]}


def _post(conn: Connector, text: str, detail: str, tone: str, transport=None) -> None:
    url = _secret(conn)["webhook_url"]
    body = _slack(text, detail, {"bad": ":red_circle:", "warn": ":large_orange_circle:", "good": ":white_check_mark:", "info": ":ticket:"}[tone]) \
        if conn.kind == "slack" else _teams(text, detail, {"bad": "Attention", "warn": "Warning", "good": "Good", "info": "Accent"}[tone])
    with httpx.Client(timeout=10, transport=transport) as c:
        c.post(url, json=body).raise_for_status()


def alert_opened(conn: Connector, alert: dict, host: str, transport=None) -> None:
    if conn.kind == "pagerduty":
        event = {"routing_key": _secret(conn)["routing_key"], "event_action": "trigger", "dedup_key": f"proofos-{alert['org_id']}-{alert['id']}",
                 "payload": {"summary": f"{alert['message']}"[:1024], "source": host or "ProofOS", "severity": "critical" if alert["severity"] == "critical" else "warning",
                             "component": alert.get("kind", ""), "custom_details": {"proofos_alert_id": alert["id"]}}}
        with httpx.Client(timeout=10, transport=transport) as c:
            c.post(PD_EVENTS, json=event).raise_for_status()
        return
    tone = "bad" if alert["severity"] == "critical" else "warn"
    _post(conn, f"{alert['severity'].title()} alert{f' on {host}' if host else ''}", alert["message"][:2000], tone, transport)


def alert_resolved(conn: Connector, alert: dict, host: str, transport=None) -> None:
    if conn.kind == "pagerduty":
        event = {"routing_key": _secret(conn)["routing_key"], "event_action": "resolve", "dedup_key": f"proofos-{alert['org_id']}-{alert['id']}"}
        with httpx.Client(timeout=10, transport=transport) as c:
            c.post(PD_EVENTS, json=event).raise_for_status()
        return
    _post(conn, f"Resolved{f' on {host}' if host else ''}", alert["message"][:2000], "good", transport)


def ticket_opened(conn: Connector, ticket: dict, transport=None) -> None:
    if conn.kind in {"slack", "teams"}:
        _post(conn, f"New {ticket['priority']} ticket #{ticket['id']}: {ticket['title'][:200]}", (ticket.get("body") or "")[:1000] or "No description.", "info", transport)


def test(conn: Connector, transport=None) -> str:
    if conn.kind == "pagerduty":
        key = _secret(conn)["routing_key"]
        with httpx.Client(timeout=10, transport=transport) as c:
            for action in ("trigger", "resolve"):
                body = {"routing_key": key, "event_action": action, "dedup_key": f"proofos-test-{conn.id}"}
                if action == "trigger":
                    body["payload"] = {"summary": "ProofOS connection test (resolves automatically)", "source": "ProofOS", "severity": "info"}
                r = c.post(PD_EVENTS, json=body)
                if r.status_code == 400:
                    raise RuntimeError("PagerDuty rejected the routing key: use an Events API v2 integration key.")
                r.raise_for_status()
        return "Sent a test incident to PagerDuty and resolved it."
    _post(conn, "ProofOS is connected", "Alerts and urgent tickets will appear here.", "good", transport)
    return f"Posted a test message to {'Slack' if conn.kind == 'slack' else 'Teams'}."
