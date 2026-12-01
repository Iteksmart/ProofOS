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
