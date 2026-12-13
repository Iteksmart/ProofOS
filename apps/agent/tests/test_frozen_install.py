"""The one-file build installs itself, without pointing Windows at a Python script."""
from __future__ import annotations

import pathlib
import sys

from proofos_agent import service


def test_task_runs_the_program_itself():
    xml = service.windows_task_xml(r"C:\Program Files\ProofOS\Agent\proofos-agent.exe", None, pathlib.Path(r"C:\c\config.json"))
    assert "proofos-agent.exe</Command>" in xml and ".pyz" not in xml
    assert "<Arguments>--config" in xml.replace("&quot;", '"')


def test_frozen_install_copies_the_program(monkeypatch, tmp_path):
    exe = tmp_path / "download.exe"
    exe.write_bytes(b"program")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(exe))
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(service, "install_dir", lambda: tmp_path / "installed")
    monkeypatch.setattr(service.subprocess, "run", lambda *a, **k: None)
    assert service._install_payload().read_bytes() == b"program"
