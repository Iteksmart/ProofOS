"""The telemetry API against a real ClickHouse. Skipped unless PROOFOS_TEST_CLICKHOUSE_URL is set.

    PROOFOS_TEST_CLICKHOUSE_URL=http://127.0.0.1:8123 CLICKHOUSE_PASSWORD=... pytest tests/test_telemetry_clickhouse.py
"""
from __future__ import annotations

import os
import time
import uuid

import pytest

from app.services import clickhouse_store, telemetry_query

URL = os.getenv("PROOFOS_TEST_CLICKHOUSE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="set PROOFOS_TEST_CLICKHOUSE_URL to run against ClickHouse")


@pytest.fixture
def ch(monkeypatch):
    monkeypatch.setenv("PROOFOS_TELEMETRY_STORE", "clickhouse")
    monkeypatch.setenv("CLICKHOUSE_URL", URL)
    monkeypatch.setenv("CLICKHOUSE_DATABASE", f"proofos_test_{uuid.uuid4().hex[:8]}")
    monkeypatch.setattr(clickhouse_store, "_client", None)
    monkeypatch.setattr(clickhouse_store, "_ready", False)
    yield
    clickhouse_store._http().post("/", content=f"DROP DATABASE IF EXISTS {clickhouse_store._db()}".encode())
    clickhouse_store._client = None
    clickhouse_store._ready = False


def _connection(c, org_id):
    r = c.post(f"/v1/integrations/connections?org_id={org_id}", json={"name": "Collector", "provider": "otlp"}).json()
    return r["id"], {"X-Integration-Token": r["token"]}


def test_clickhouse_traces_logs_metrics_and_queries(auth_client, ch):
    c, org_id, _ = auth_client
    cid, headers = _connection(c, org_id)
    now = time.time_ns()

    def res(service):
        return {"attributes": [{"key": "service.name", "value": {"stringValue": service}}]}

    spans = {"resourceSpans": [
        {"resource": res("frontend"), "scopeSpans": [{"spans": [{"traceId": "cd" * 16, "spanId": "a" * 16, "name": "GET /pay",
            "startTimeUnixNano": now, "endTimeUnixNano": now + 950_000_000, "status": {"code": 2, "message": "card declined"},
            "attributes": [{"key": "http.route", "value": {"stringValue": "/pay"}}]}]}]},
        {"resource": res("payments"), "scopeSpans": [{"spans": [{"traceId": "cd" * 16, "spanId": "b" * 16, "parentSpanId": "a" * 16,
            "name": "charge", "startTimeUnixNano": now, "endTimeUnixNano": now + 30_000_000}]}]}]}
    r = c.post(f"/v1/telemetry/otlp/{cid}/v1/traces", json=spans, headers=headers)
    assert r.status_code == 202, r.text
    assert r.json()["new_dependencies"] == [{"source": "frontend", "target": "payments"}]
    logs = {"resourceLogs": [{"resource": res("payments"), "scopeLogs": [{"logRecords": [
        {"timeUnixNano": now, "severityText": "ERROR", "body": {"stringValue": "token Bearer abcdefghijklmnopqrstuvwxyz123456 rejected"},
         "traceId": "cd" * 16}]}]}]}
    assert c.post(f"/v1/telemetry/otlp/{cid}/v1/logs", json=logs, headers=headers).status_code == 202
    metrics = {"resourceMetrics": [{"resource": res("payments"), "scopeMetrics": [{"metrics": [
        {"name": "queue.depth", "gauge": {"dataPoints": [{"timeUnixNano": now, "asInt": 4}, {"timeUnixNano": now, "asInt": 8}]}}]}]}]}
    assert c.post(f"/v1/telemetry/otlp/{cid}/v1/metrics", json=metrics, headers=headers).status_code == 202

    q = lambda text: c.get("/v1/telemetry/events", params={"query": text}).json()  # noqa: E731
    assert len(q("")) == 3
    assert [e["name"] for e in q("severity:error kind:span duration>500")] == ["GET /pay"]
    assert len(q("-service:frontend")) == 2
    assert len(q('"card declined"')) == 1
    assert len(q("attr.http.route:/pay")) == 1
    log = q("kind:log")[0]
    assert "[redacted:bearer_token]" in log["body"] and "abcdefghij" not in log["body"]
    assert c.get("/v1/telemetry/events", params={"query": "bad:1"}).status_code == 422
    # A value that looks like SQL is only ever a parameter.
    assert q("service:x') OR 1=1 --") == []

    svc = {s["service"]: s for s in c.get("/v1/telemetry/services").json()["services"]}
    assert svc["frontend"]["span_errors"] == 1 and svc["payments"]["logs"] == 1
    trace = c.get(f"/v1/telemetry/traces/{'cd' * 16}").json()
    assert len(trace["spans"]) == 2 and len(trace["logs"]) == 1
    assert c.get(f"/v1/telemetry/traces/{'ef' * 16}").status_code == 404
    assert [m["name"] for m in c.get("/v1/telemetry/metrics").json()] == ["queue.depth"]
    point = c.get("/v1/telemetry/metrics/series?name=queue.depth&minutes=60&points=12").json()["points"][-1]
    assert point["avg"] == 6.0 and point["count"] == 2

    other = c.post("/v1/auth/bootstrap", json={"name": "Other CH tenant"}).json()
    assert c.get("/v1/telemetry/events", headers={"Authorization": f"Bearer {other['access_token']}"}).json() == []

    d = c.post("/v1/dashboards", json={"name": "CH", "panels": [{"type": "query_count", "title": "Errors", "query": "severity:error", "minutes": 60}]}).json()
    assert c.get(f"/v1/dashboards/{d['id']}/data").json()["panels"][0]["data"]["count"] == 2


def test_to_clickhouse_keeps_values_out_of_sql():
    params: dict = {}
    sql = telemetry_query.to_clickhouse("service:evil' -name:x \"drop table\" duration>=5", params)
    assert "evil" not in sql and "drop" not in sql and "{q0:String}" in sql and "NOT (" in sql
    assert params == {"q0": "evil'", "q1": "x", "q2": "drop table", "q3": 5.0}
