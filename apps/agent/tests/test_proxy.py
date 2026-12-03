import os

import httpx

from proofos_agent import network, service


def test_bracketed_ipv6_no_proxy_does_not_prevent_httpx_startup(monkeypatch):
    monkeypatch.delenv("no_proxy", raising=False)
    monkeypatch.setenv("NO_PROXY", "localhost,[::1],[2001:db8::1],.example.com")
    network.prepare_proxy_environment()
    assert os.environ["NO_PROXY"] == "localhost,::1,2001:db8::1,.example.com"
    with httpx.Client() as client:
        assert client is not None


def test_service_keeps_proxy_after_reboot_and_reinstall(monkeypatch, tmp_path):
    for key in network.PROXY_NAMES:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:8080")
    monkeypatch.setenv("NO_PROXY", "localhost,[::1]")
    cfg = tmp_path / "config.json"
    service.persist_proxy_environment(cfg)
    path = tmp_path / "proxy.env"
    assert 'HTTPS_PROXY="http://proxy.example:8080"' in path.read_text()
    assert 'NO_PROXY="localhost,::1"' in path.read_text()
    assert f"EnvironmentFile=-{path}" in service.systemd_unit("python3", tmp_path / "agent.pyz", cfg)
    if os.name != "nt":
        assert path.stat().st_mode & 0o777 == 0o600
    for key in network.PROXY_NAMES:
        monkeypatch.delenv(key, raising=False)
    service.persist_proxy_environment(cfg)
    assert path.exists()  # repair does not silently remove a working service proxy


def test_repair_with_only_no_proxy_preserves_existing_proxy(monkeypatch, tmp_path):
    for key in network.PROXY_NAMES:
        monkeypatch.delenv(key, raising=False)
    path = tmp_path / "proxy.env"
    path.write_text('HTTPS_PROXY="http://proxy.example:8080"\n', encoding="utf-8")
    monkeypatch.setenv("NO_PROXY", "localhost,[::1]")
    service.persist_proxy_environment(tmp_path / "config.json")
    assert 'HTTPS_PROXY="http://proxy.example:8080"' in path.read_text()
    assert 'NO_PROXY="localhost,::1"' in path.read_text()
