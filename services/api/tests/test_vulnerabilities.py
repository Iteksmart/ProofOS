"""OSV vulnerability matching against endpoint software inventory."""
from __future__ import annotations

import httpx
import pytest

from app.services import vulnerabilities

VULNS = {
    "USN-7000-1": {"id": "USN-7000-1", "summary": "OpenSSL vulnerabilities", "aliases": ["CVE-2026-1111"],
        "affected": [{"package": {"name": "openssl", "ecosystem": "Ubuntu:22.04:LTS"}, "ecosystem_specific": {"severity": "high"},
            "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "3.0.2-0ubuntu1.18"}]}]}]},
    "USN-7001-1": {"id": "USN-7001-1", "summary": "curl regression", "affected": [{"package": {"name": "curl", "ecosystem": "Ubuntu:22.04:LTS"},
        "database_specific": {"severity": "negligible"}}]},
}


class FakeOsv:
    def __init__(self):
        self.affected = {("openssl", "3.0.2-0ubuntu1.15"): ["USN-7000-1"], ("curl", "7.81.0-1ubuntu1.16"): ["USN-7001-1"]}
        self.queries = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/querybatch"):
            import json
            queries = json.loads(request.content)["queries"]
            self.queries.append(queries)
            return httpx.Response(200, json={"results": [{"vulns": [{"id": i} for i in self.affected.get((q["package"]["name"], q["version"]), [])]} for q in queries]})
        vuln_id = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=VULNS[vuln_id]) if vuln_id in VULNS else httpx.Response(404)


def test_ecosystem_mapping():
    assert vulnerabilities.ecosystem({"id": "ubuntu", "version_id": "22.04"}) == "Ubuntu:22.04:LTS"
    assert vulnerabilities.ecosystem({"id": "ubuntu", "version_id": "23.10"}) == "Ubuntu:23.10"
    assert vulnerabilities.ecosystem({"id": "debian", "version_id": "12"}) == "Debian:12"
    assert vulnerabilities.ecosystem({"id": "alpine", "version_id": "3.19.1"}) == "Alpine:v3.19"
    assert vulnerabilities.ecosystem({"id": "rocky", "version_id": "9.3"}) == "Rocky Linux:9"
    assert vulnerabilities.ecosystem({"id": "windows"}) is None


@pytest.mark.parametrize("failure", [httpx.ConnectError, httpx.RemoteProtocolError, httpx.ReadTimeout])
def test_transient_tls_handshake_is_retried_without_disabling_verification(monkeypatch, failure):
    attempts = []
    monkeypatch.setattr(vulnerabilities.time, "sleep", lambda _: None)

    def handler(request):
        attempts.append(1)
        if len(attempts) < 3:
            raise failure("transient transport failure", request=request)
        return httpx.Response(200, json={"results": [{}]})

    assert vulnerabilities.query("Ubuntu:24.04:LTS", [("curl", "1")], httpx.MockTransport(handler)) == {}
    assert len(attempts) == 3


def test_tls_compatibility_setting_keeps_certificate_checks(monkeypatch):
    import ssl

    captured = {}
    monkeypatch.setenv("OSV_TLS_MAX_VERSION", "1.2")
    monkeypatch.setattr(vulnerabilities.httpx, "Client", lambda **kw: captured.update(kw) or captured)
    vulnerabilities._client(30, None)
    assert captured["verify"].maximum_version == ssl.TLSVersion.TLSv1_2
    assert captured["verify"].check_hostname
    assert captured["verify"].verify_mode == ssl.CERT_REQUIRED
    assert captured["transport"] is None  # allow HTTPX to apply the configured environment proxy


def test_osv_retries_transient_status_and_respects_long_rate_limit(monkeypatch):
    delays = []
    monkeypatch.setattr(vulnerabilities.time, "sleep", delays.append)
    responses = iter((httpx.Response(503), httpx.Response(429, headers={"Retry-After": "1"}),
                      httpx.Response(200, json={"results": [{}]})))
    assert vulnerabilities.query("Debian:12", [("curl", "1")], httpx.MockTransport(lambda _: next(responses))) == {}
    assert delays == [.25, 1]
    delays.clear()
    with pytest.raises(httpx.HTTPStatusError):
        vulnerabilities.query("Debian:12", [("curl", "1")], httpx.MockTransport(
            lambda _: httpx.Response(429, headers={"Retry-After": "60"})))
    assert delays == []


def test_missing_advisory_details_do_not_discard_verified_package_matches(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    dev = c.post("/v1/devices", json={"org_id": org_id, "hostname": "partial-advisories", "os": "Ubuntu 22.04"}).json()
    c.post(f"/v1/devices/{dev['id']}/inventory", headers={"X-Agent-Token": dev["device_secret"]}, json={
        "os_release": {"id": "ubuntu", "version_id": "22.04"}, "software_status": "complete",
        "software": [{"name": "openssl", "version": "3.0.2"}]})

    def provider(request):
        if request.url.path.endswith("/querybatch"):
            return httpx.Response(200, json={"results": [{"vulns": [{"id": "UBUNTU-CVE-2026-EXAMPLE"}]}]})
        return httpx.Response(503)

    from app.core.db import SessionLocal
    with SessionLocal() as db:
        result = vulnerabilities.scan(db, org_id, httpx.MockTransport(provider))
    assert result["devices_covered"] == 1 and result["advisory_details_unavailable"] == 1
    findings = c.get("/v1/vulnerabilities").json()["findings"]
    assert len(findings) == 1 and findings[0]["severity"] == "unknown"
    from app.models.models import VulnerabilityFinding
    with SessionLocal() as db:
        row = db.get(VulnerabilityFinding, findings[0]["id"])
        row.severity, row.summary = "high", "Previously verified advisory details"
        db.commit()
        vulnerabilities.scan(db, org_id, httpx.MockTransport(provider))
    retained = c.get("/v1/vulnerabilities").json()["findings"][0]
    assert retained["severity"] == "high" and retained["summary"] == "Previously verified advisory details"


def test_severity_from_distro_rating_and_cvss_vectors():
    # Reference scores from the FIRST CVSS v3.1 calculator.
    assert vulnerabilities.cvss3_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H") == 9.8
    assert vulnerabilities.cvss3_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:C/C:H/I:H/A:H") == 10.0
    assert vulnerabilities.cvss3_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:L") == 5.3
    assert vulnerabilities.cvss3_score("CVSS:3.1/AV:L/AC:L/PR:L/UI:N/S:U/C:H/I:N/A:N") == 5.5
    assert vulnerabilities.cvss3_score("CVSS:3.1/AV:N/AC:H/PR:H/UI:R/S:C/C:L/I:L/A:N") == 4.0
    assert vulnerabilities.cvss3_score("garbage") is None
    ubuntu = {"severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:N/I:N/A:L"}, {"type": "Ubuntu", "score": "low"}]}
    assert vulnerabilities._severity(ubuntu, "openssl") == "low"
    debian = {"severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"}],
              "affected": [{"package": {"name": "openssl"}, "ecosystem_specific": {"urgency": "not yet assigned"}}]}
    assert vulnerabilities._severity(debian, "openssl") == "critical"


def test_scan_matches_source_packages_resolves_fixed_and_scopes(auth_client, monkeypatch):
    c, org_id, _ = auth_client
    fake = FakeOsv()
    original = vulnerabilities.scan
    monkeypatch.setattr(vulnerabilities, "scan", lambda db, org, transport=None: original(db, org, httpx.MockTransport(fake.handler)))
    linux = c.post("/v1/devices", json={"org_id": org_id, "hostname": "vuln-ubuntu", "os": "Ubuntu 22.04"}).json()
    win = c.post("/v1/devices", json={"org_id": org_id, "hostname": "vuln-win", "os": "Windows 11"}).json()
    software = [{"name": "libssl3", "version": "3.0.2-0ubuntu1.15", "source": "openssl", "source_version": "3.0.2-0ubuntu1.15"},
                {"name": "curl", "version": "7.81.0-1ubuntu1.16"}, {"name": "bash", "version": "5.1-6ubuntu1"}]
    agent = {"X-Agent-Token": linux["device_secret"]}
    assert c.post(f"/v1/devices/{linux['id']}/inventory", headers=agent, json={"software": software, "software_status": "complete",
        "os_release": {"id": "ubuntu", "version_id": "22.04"}}).status_code == 200
    c.post(f"/v1/devices/{win['id']}/inventory", headers={"X-Agent-Token": win["device_secret"]}, json={"software": [{"name": "7-Zip", "version": "24"}], "software_status": "complete"})
    c.post("/v1/patches", json={"org_id": org_id, "device_id": linux["id"], "name": "openssl", "severity": "important"})

    result = c.post("/v1/vulnerabilities/scan").json()
    assert result["devices_covered"] == 1 and result["devices_not_covered"] == ["vuln-win"] and result["new_findings"] == 2
    queried = {q["package"]["name"] for q in fake.queries[0]}
    assert "openssl" in queried and "libssl3" not in queried  # the source package is what OSV indexes
    data = c.get("/v1/vulnerabilities").json()
    first = data["findings"][0]
    assert first["vuln_id"] == "USN-7000-1" and first["severity"] == "high" and first["fixed_version"] == "3.0.2-0ubuntu1.18"
    assert first["aliases"] == ["CVE-2026-1111"] and first["patch_pending"] is True and first["hostname"] == "vuln-ubuntu"
    assert data["findings"][1]["severity"] == "low" and data["counts"]["high"] == 1
    assert first["known_exploited"] is None and data["counts"]["known_exploited"] == 0

    # A CVE on CISA's Known Exploited list is flagged and listed first, whatever its severity.
    from app.services import kev

    low = data["findings"][1]
    flagged_cve = next((a for a in low["aliases"] if a.startswith("CVE-")), None) or "CVE-2026-1111"
    monkeypatch.setattr(kev, "catalog", lambda *a, **k: {flagged_cve: {"added": "2026-11-20", "due": "2026-12-11", "name": "x", "ransomware": True, "action": "Apply updates."}})
    ranked = c.get("/v1/vulnerabilities").json()
    top = ranked["findings"][0]
    assert top["known_exploited"]["cve"] == flagged_cve and top["known_exploited"]["ransomware"] is True
    assert ranked["counts"]["known_exploited"] == 1 and ranked["kev_available"] is True
    assert [f["id"] for f in c.get("/v1/vulnerabilities?exploited_only=true").json()["findings"]] == [top["id"]]
    monkeypatch.setattr(kev, "catalog", lambda *a, **k: {})

    # After an upgrade the finding is resolved, not deleted.
    fake.affected.pop(("openssl", "3.0.2-0ubuntu1.15"))
    software[0]["source_version"] = "3.0.2-0ubuntu1.18"
    c.post(f"/v1/devices/{linux['id']}/inventory", headers=agent, json={"software": software, "software_status": "complete", "os_release": {"id": "ubuntu", "version_id": "22.04"}})
    assert c.post("/v1/vulnerabilities/scan").json()["new_findings"] == 0
    assert [f["vuln_id"] for f in c.get("/v1/vulnerabilities?status=resolved").json()["findings"]] == ["USN-7000-1"]
    assert [f["vuln_id"] for f in c.get("/v1/vulnerabilities").json()["findings"]] == ["USN-7001-1"]

    other = c.post("/v1/auth/bootstrap", json={"name": "Other vuln tenant"}).json()
    assert c.get("/v1/vulnerabilities", headers={"Authorization": f"Bearer {other['access_token']}"}).json()["findings"] == []
    down = httpx.MockTransport(lambda r: httpx.Response(503))
    monkeypatch.setattr(vulnerabilities, "scan", lambda db, org, transport=None: original(db, org, down))
    assert c.post("/v1/vulnerabilities/scan").status_code == 502


def test_partial_inventory_and_provider_outage_preserve_findings(auth_client, monkeypatch):
    import json

    from app.core.db import SessionLocal

    c, org_id, _ = auth_client
    monkeypatch.setattr(vulnerabilities.time, "sleep", lambda _: None)
    devices = {}
    for host in ("ubuntu-complete", "ubuntu-partial", "debian-complete"):
        devices[host] = c.post("/v1/devices", json={"org_id": org_id, "hostname": host, "os": "Linux"}).json()

    def inventory(host, *, inventory_status="complete", name="openssl"):
        device = devices[host]
        ubuntu = host.startswith("ubuntu")
        response = c.post(f"/v1/devices/{device['id']}/inventory", headers={"X-Agent-Token": device["device_secret"]}, json={
            "software": [{"name": name, "version": "1"}], "software_status": inventory_status,
            "os_release": {"id": "ubuntu" if ubuntu else "debian", "version_id": "22.04" if ubuntu else "12"}})
        assert response.status_code == 200

    for host in devices:
        inventory(host)

    def initial_provider(request):
        if request.url.path.endswith("/querybatch"):
            return httpx.Response(200, json={"results": [{"vulns": [{"id": "USN-7000-1"}]}]})
        return httpx.Response(200, json=VULNS["USN-7000-1"])

    def partial_provider(request):
        queries = json.loads(request.content)["queries"]
        if queries[0]["package"]["ecosystem"] == "Debian:12":
            return httpx.Response(503)
        return httpx.Response(200, json={"results": [{} for _ in queries]})

    with SessionLocal() as db:
        assert vulnerabilities.scan(db, org_id, httpx.MockTransport(initial_provider))["devices_covered"] == 3
        inventory("ubuntu-partial", inventory_status="partial", name="curl")
        result = vulnerabilities.scan(db, org_id, httpx.MockTransport(partial_provider))
    assert result["devices_covered"] == 1
    assert result["devices_with_partial_inventory"] == ["ubuntu-partial"]
    assert result["provider_unavailable_endpoints"] == ["debian-complete"]
    findings = c.get("/v1/vulnerabilities?status=all").json()["findings"]
    assert {finding["hostname"]: finding["status"] for finding in findings} == {
        "ubuntu-complete": "resolved", "ubuntu-partial": "open", "debian-complete": "open",
    }


def test_findings_pagination_filters_and_sorts_the_whole_result(auth_client, monkeypatch):
    from app.core.db import SessionLocal
    from app.models.models import VulnerabilityFinding
    from app.services import kev

    c, org_id, _ = auth_client
    device = c.post("/v1/devices", json={"org_id": org_id, "hostname": "pagination", "os": "Ubuntu"}).json()
    with SessionLocal() as db:
        for package, severity, vuln_id in (("a-tool", "medium", "TEST-1"), ("b-tool", "critical", "TEST-2"),
                                          ("c-tool", "high", "TEST-3"), ("d-tool", "low", "CVE-2026-9999")):
            db.add(VulnerabilityFinding(org_id=org_id, device_id=device["id"], package=package, severity=severity, vuln_id=vuln_id))
        db.commit()
    monkeypatch.setattr(kev, "catalog", lambda: {"CVE-2026-9999": {"name": "Example"}})
    first = c.get("/v1/vulnerabilities?limit=2").json()
    second = c.get("/v1/vulnerabilities?limit=2&offset=2").json()
    assert first["findings_total"] == second["findings_total"] == 4
    assert first["affected_endpoints"] == 1
    assert [row["package"] for row in first["findings"]] == ["d-tool", "b-tool"]
    assert [row["package"] for row in second["findings"]] == ["c-tool", "a-tool"]
    filtered = c.get("/v1/vulnerabilities?limit=1&severity=high").json()
    assert filtered["findings_total"] == 1 and filtered["findings"][0]["package"] == "c-tool"
    assert filtered["counts"] == first["counts"]


def test_kev_catalogue_parse_cache_and_offline(tmp_path, monkeypatch):
    import importlib

    from app.services import kev as kev_module

    kev = importlib.reload(kev_module)  # the autouse fixture patched the old module object, not this one
    monkeypatch.setattr(kev, "CACHE", tmp_path / "kev.json")
    feed = {"catalogVersion": "2026.12.01", "vulnerabilities": [
        {"cveID": "CVE-2026-0001", "dateAdded": "2026-11-30", "dueDate": "2026-12-21", "vulnerabilityName": "Example RCE",
         "knownRansomwareCampaignUse": "Known", "requiredAction": "Apply updates."},
        {"cveID": "not-a-cve"}]}
    ok = httpx.MockTransport(lambda r: httpx.Response(200, json=feed))
    entries = kev.catalog(transport=ok, force=True)
    assert set(entries) == {"CVE-2026-0001"} and entries["CVE-2026-0001"]["ransomware"] is True and kev.version() == "2026.12.01"
    assert kev.match("USN-1", ["cve-2026-0001"], entries)["cve"] == "CVE-2026-0001"
    assert kev.match("USN-2", ["CVE-2025-9"], entries) is None
    # Offline: the last good copy on disk is used; with nothing at all, nothing is flagged.
    kev._state.update(loaded_at=0.0, entries={}, catalog_version="")
    down = httpx.MockTransport(lambda r: httpx.Response(503))
    assert "CVE-2026-0001" in kev.catalog(transport=down, force=True)
    (tmp_path / "kev.json").unlink()
    kev._state.update(loaded_at=0.0, entries={}, catalog_version="")
    assert kev.catalog(transport=down, force=True) == {}
