"""OTLP metrics ingestion and series, and the telemetry search language."""
from __future__ import annotations

import time

import pytest

from app.services import telemetry_query


def _connection(c, org_id):
    r = c.post(f"/v1/integrations/connections?org_id={org_id}", json={"name": "Collector", "provider": "otlp"}).json()
    return r["id"], {"X-Integration-Token": r["token"]}


def test_metrics_ingest_and_series(auth_client):
    c, org_id, _ = auth_client
    cid, headers = _connection(c, org_id)
    now = time.time_ns()
    resource = {"attributes": [{"key": "service.name", "value": {"stringValue": "checkout"}}]}
    body = {"resourceMetrics": [{"resource": resource, "scopeMetrics": [{"metrics": [
        {"name": "http.server.duration", "unit": "ms", "histogram": {"dataPoints": [{"timeUnixNano": now, "count": 4, "sum": 400}]}},
        {"name": "queue.depth", "gauge": {"dataPoints": [{"timeUnixNano": now, "asInt": "7"}, {"timeUnixNano": now, "asDouble": 9.0}]}},
        {"name": "requests", "sum": {"dataPoints": [{"timeUnixNano": now, "asInt": 120}]}}]}]}]}
    r = c.post(f"/v1/telemetry/otlp/{cid}/v1/metrics", json=body, headers=headers)
    assert r.status_code == 202 and r.json()["accepted"] == 4
    assert c.post(f"/v1/telemetry/otlp/{cid}/v1/metrics", json=body, headers={"X-Integration-Token": "bad"}).status_code == 401
    names = {m["name"] for m in c.get("/v1/telemetry/metrics").json()}
    assert names == {"http.server.duration", "queue.depth", "requests"}
    series = c.get("/v1/telemetry/metrics/series?name=queue.depth&service=checkout&minutes=60&points=12").json()
    point = series["points"][-1]
    assert point["avg"] == 8.0 and point["min"] == 7.0 and point["max"] == 9.0 and point["count"] == 2
    assert c.get("/v1/telemetry/metrics/series?name=http.server.duration").json()["points"][-1]["avg"] == 100.0


def test_query_language(auth_client):
    c, org_id, _ = auth_client
    cid, headers = _connection(c, org_id)
    now = time.time_ns()

    def span(service, sid, ms, error=False, name="GET /pay"):
        return {"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": service}}]},
                "scopeSpans": [{"spans": [{"traceId": "ab" * 16, "spanId": sid, "name": name, "startTimeUnixNano": now,
                    "endTimeUnixNano": now + ms * 1_000_000, "status": {"code": 2 if error else 1, "message": "card declined" if error else ""},
                    "attributes": [{"key": "http.route", "value": {"stringValue": "/pay"}}]}]}]}
    c.post(f"/v1/telemetry/otlp/{cid}/v1/traces", headers=headers, json={"resourceSpans": [
        span("checkout", "1" * 16, 900, True), span("checkout", "2" * 16, 20), span("health", "3" * 16, 5, name="GET /health")]})

    def q(text):
        r = c.get("/v1/telemetry/events", params={"query": text})
        assert r.status_code == 200, r.text
        return r.json()
    assert len(q("service:checkout")) == 2
    assert [e["span_id"] for e in q("service:checkout severity:error duration>500")] == ["1" * 16]
    assert len(q("-service:health")) == 2
    assert len(q('"card declined"')) == 1
    assert len(q("attr.http.route:/pay service:checkout")) == 2
    assert len(q("duration<=25")) == 2
    assert c.get("/v1/telemetry/events", params={"query": "bogus:x"}).status_code == 422
    with pytest.raises(telemetry_query.QueryError):
        telemetry_query.parse("service:")
