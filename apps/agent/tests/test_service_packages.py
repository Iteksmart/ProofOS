"""install-service refuses to install when SYSTEM/root would not see the agent's packages."""
import subprocess
import sys

import pytest

from proofos_agent import service


def test_missing_system_packages_stop_install_with_the_fix(monkeypatch):
    monkeypatch.setattr(service.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "ModuleNotFoundError: No module named 'httpx'"))
    with pytest.raises(SystemExit) as stop:
        service.check_system_packages(sys.executable)
    text = str(stop.value)
    assert "No module named 'httpx'" in text and "pip install httpx psutil websockets cryptography" in text


def test_present_packages_pass(monkeypatch):
    monkeypatch.setattr(service.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, "", ""))
    service.check_system_packages(sys.executable)


def test_preview_python_is_refused_with_advice(monkeypatch):
    monkeypatch.setattr(service.sys, "version_info", type("V", (), {"releaselevel": "alpha"})())
    with pytest.raises(SystemExit) as stop:
        service.check_system_packages(sys.executable)
    assert "preview Python" in str(stop.value) and "py -3.13" in str(stop.value)


def test_dll_load_failure_gets_its_own_advice(monkeypatch):
    monkeypatch.setattr(service.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", "ImportError: DLL load failed while importing _rust"))
    with pytest.raises(SystemExit) as stop:
        service.check_system_packages(sys.executable)
    assert "Visual C++" in str(stop.value)


def test_options_work_before_or_after_the_command(monkeypatch, tmp_path):
    from proofos_agent import cli

    seen = {}
    monkeypatch.setattr(cli.pathlib.Path, "exists", lambda self: False)
    for argv in (["--config", str(tmp_path / "c.json"), "run"], ["run", "--config", str(tmp_path / "c.json")], ["-v", "run"], ["run", "-v"]):
        with pytest.raises(SystemExit) as stop:  # no config file: stops with a message, not an argparse error (code 2)
            cli.main(argv)
        assert stop.value.code != 2, argv
        seen[" ".join(argv)] = str(stop.value.code)
    assert "No configuration at" in seen["run -v"]


def test_service_definitions_put_config_before_run(tmp_path):
    pyz, cfg = tmp_path / "a.pyz", tmp_path / "c.json"
    assert f'--config "{cfg}" run' in service.windows_task_xml("pythonw.exe", pyz, cfg)
    assert f"--config {cfg} run" in service.systemd_unit("python3", pyz, cfg)
    assert service.launchd_plist("python3", pyz, cfg).index("--config") < service.launchd_plist("python3", pyz, cfg).index("<string>run</string>")


def test_forged_network_poll_list_is_rejected():
    import datetime as dt

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    from proofos_agent import jobs

    real = Ed25519PrivateKey.generate().public_key().public_bytes_raw().hex()
    env = {"purpose": jobs.NETPOLL_PURPOSE, "device_id": 7, "devices": [{"id": 1, "host": "10.0.0.1"}],
           "expires_at": (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=5)).isoformat()}
    with pytest.raises(jobs.Rejected):
        jobs.check_netpolls({"envelope": env, "signature": "AAAA"}, public_key_hex=real, device_id=7)


def test_reinstall_stops_the_running_agent_first(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(service, "check_system_packages", lambda py: None)
    monkeypatch.setattr(service, "_install_payload", lambda: tmp_path / "a.pyz")
    monkeypatch.setattr(service.subprocess, "run", lambda argv, **k: calls.append(argv) or subprocess.CompletedProcess(argv, 0, "", ""))
    monkeypatch.setattr(service.sys, "platform", "win32")
    service.install(tmp_path / "c.json")
    names = [" ".join(c[:2]) for c in calls]
    assert names.index("schtasks /End") < names.index("schtasks /Create") < names.index("schtasks /Run")
