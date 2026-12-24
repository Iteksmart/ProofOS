"""/ready, /metrics, unknown addresses and security.txt."""
from __future__ import annotations

import datetime as dt
import hashlib
import pathlib
import re

import pytest

from app.core import db as core_db
from app.services import metrics, push_bridge, readiness

KEY = "k" * 48


class FakeRedis:
    """What metrics and readiness use of Redis, shared by several pretend API processes."""

    def __init__(self):
        self.hashes, self.down = {}, False

    def _check(self):
        if self.down:
            raise ConnectionError("redis is away")

    def ping(self):
        self._check()
        return True

    def pipeline(self, transaction=True):
        self.queued = []
        return self

    def hincrbyfloat(self, key, field, amount):
        self.queued.append((key, field, amount, True))

    def hset(self, key, mapping):
        self.queued.extend((key, f, v, False) for f, v in mapping.items())

    def execute(self):
        self._check()
        for key, field, value, add in self.queued:
            row = self.hashes.setdefault(key, {})
            row[field] = row.get(field, 0) + value if add else value

    def hgetall(self, key):
        self._check()
        return {f.encode(): str(v).encode() for f, v in self.hashes.get(key, {}).items()}


@pytest.fixture(autouse=True)
def clean_counts(monkeypatch):
    for name in ("_pending", "_pending_times", "_totals", "_times"):
        monkeypatch.setattr(metrics, name, {})


@pytest.fixture
def redis(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(push_bridge, "enabled", lambda: True)
    monkeypatch.setattr(push_bridge, "client", lambda: fake)
    return fake


@pytest.fixture
def scrape(client, monkeypatch):
    monkeypatch.setenv("PROOFOS_AUTOMATION_KEYS", f"prometheus|health|{hashlib.sha256(KEY.encode()).hexdigest()}")

    def get() -> dict[str, float]:
        r = client.get("/metrics", headers={"Authorization": f"Bearer {KEY}"})
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/plain; version=0.0.4")
        return {line.rpartition(" ")[0]: float(line.rpartition(" ")[2]) for line in r.text.splitlines() if not line.startswith("#")}

    return get


def test_ready_answers_get_and_head(client):
    r = client.get("/ready")
    assert r.status_code == 200 and r.json() == {"ok": True, "status": "ready", "checks": {"database": "ok"}}
    assert client.head("/ready").status_code == 200  # uptime monitors ask this way


def test_not_ready_when_the_database_is_away(client, monkeypatch):
    monkeypatch.setattr(core_db, "check_db", lambda: False)
    r = client.get("/ready")
    assert r.status_code == 503 and r.json()["checks"] == {"database": "failed"}


def test_not_ready_without_redis_and_the_reason_stays_private(redis, monkeypatch):
    assert readiness.checks() == {"database": True, "redis": True}
    redis.down = True
    assert readiness.checks() == {"database": True, "redis": False}


def test_not_ready_when_the_schema_is_behind(monkeypatch):
    monkeypatch.setattr(type(core_db.settings), "is_prod", property(lambda self: True))
    monkeypatch.setattr(core_db, "schema_revisions", lambda: ("old", "new"))
    assert readiness.checks()["schema"] is False
    monkeypatch.setattr(core_db, "schema_revisions", lambda: ("new", "new"))
    assert readiness.checks()["schema"] is True


def test_metrics_need_a_key_with_the_health_scope(client, monkeypatch):
    monkeypatch.setenv("PROOFOS_AUTOMATION_KEYS", f"other|events|{hashlib.sha256(KEY.encode()).hexdigest()}")
    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"Authorization": f"Bearer {KEY}"}).status_code == 403


def test_requests_are_counted_by_route_not_by_address(auth_client, scrape):
    c, org_id, _ = auth_client
    device = c.post("/v1/devices", json={"org_id": org_id, "hostname": "m-01", "os": "Linux"}).json()
    metrics.flush()
    metrics._totals.clear()
    for ticket in (41, 42, 43):
        assert c.get(f"/v1/tickets/{ticket}").status_code in (404, 405)
    listed = c.get(f"/v1/devices?org_id={org_id}")
    assert listed.status_code == 200, listed.text
    c.get("/v1/no-such-thing/77")
    c.request("BREW", "/health")
    values = scrape()
    assert values['proofos_http_requests_total{method="GET",route="/v1/devices",status="200"}'] == 1
    assert values['proofos_http_requests_total{method="GET",route="unmatched",status="404"}'] >= 1
    assert any('method="OTHER"' in k for k in values) and not any("BREW" in k for k in values)
    assert not any(re.search(r"/(41|42|43|77)\b", k) for k in values)
    by_ticket = [k for k in values if k.startswith("proofos_http_requests_total") and "/v1/tickets/{" in k]
    assert len(by_ticket) == 1 and values[by_ticket[0]] == 3
    assert values['proofos_http_request_duration_seconds_bucket{le="+Inf"}'] == values["proofos_http_request_duration_seconds_count"]
    assert values['proofos_dependency_up{dependency="database"}'] == 1
    assert sum(v for k, v in values.items() if k.startswith("proofos_devices{")) == 1 and device["id"]


def test_a_crash_counts_as_a_500(client, monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app

    monkeypatch.setattr(readiness, "checks", lambda: 1 / 0)
    assert TestClient(app, raise_server_exceptions=False).get("/ready").status_code == 500
    metrics.flush()
    assert metrics._totals['proofos_http_requests_total{method="GET",route="/ready",status="500"}'] == 1


def test_totals_cover_every_process_and_survive_redis_going_away(redis):
    request = 'proofos_http_requests_total{method="GET",route="/v1/x",status="200"}'
    metrics.request_done("GET", "/v1/x", 200, 0.02)
    assert metrics.flush()
    metrics.request_done("GET", "/v1/x", 200, 0.2)  # as another process would, into the same Redis
    redis.down = True
    assert not metrics.flush()
    assert "proofos_http_requests_total" not in metrics.render()  # unknown is left out, not reported as zero
    assert 'proofos_dependency_up{dependency="redis"} 0' in metrics.render()
    metrics.request_done("GET", "/v1/x", 200, 0.2)
    redis.down = False
    text = metrics.render()
    assert f"{request} 3" in text  # nothing lost, nothing counted twice
    assert 'proofos_http_request_duration_seconds_bucket{le="0.025"} 1' in text
    assert 'proofos_http_request_duration_seconds_bucket{le="0.25"} 3' in text


def test_background_jobs_report_their_last_run_and_failures(redis):
    metrics.job_ran("monitors")
    metrics.job_failed("sweeps")
    text = metrics.render()
    last = float(re.search(r'last_run_timestamp_seconds\{job="monitors"\} (\S+)', text)[1])
    assert abs(last - dt.datetime.now(dt.timezone.utc).timestamp()) < 5
    assert 'proofos_background_job_errors_total{job="sweeps"} 1' in text


def test_route_name_with_and_without_the_router_prefix():
    """Production's FastAPI reports the template without its prefix; older versions report all of it."""
    from starlette.routing import Route

    def name(template, path):
        return metrics.route_name({"route": Route(template, lambda r: None), "path": path})

    assert name("/{x}/runs", "/v1/scripts/5/runs") == "/v1/scripts/{x}/runs"
    assert name("/v1/scripts/{x}/runs", "/v1/scripts/5/runs") == "/v1/scripts/{x}/runs"
    assert metrics.route_name({"path": "/v1/none"}) == "unmatched"


def test_security_txt_is_valid_and_not_about_to_expire():
    path = pathlib.Path(__file__).resolve().parents[3] / "apps/web/public/.well-known/security.txt"
    fields = dict(re.findall(r"^([A-Z][\w-]+): (\S+)$", path.read_text(encoding="utf-8"), re.M))
    assert fields["Contact"].startswith(("mailto:", "https://"))
    left = dt.datetime.fromisoformat(fields["Expires"].replace("Z", "+00:00")) - dt.datetime.now(dt.timezone.utc)
    assert left.days > 30, "security.txt is about to expire: check its contact, then move Expires up to a year ahead"
    assert left.days <= 366
