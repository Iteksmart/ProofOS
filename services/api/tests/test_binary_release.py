"""The one-file release is offered only when published, and signed as its own kind of build."""
from __future__ import annotations

import hashlib

from app.services import agent_jobs


def test_release_appears_only_when_published(client, monkeypatch, tmp_path):
    monkeypatch.setattr(agent_jobs, "EXE", tmp_path / "proofos-agent.exe")
    assert client.get("/v1/agent/release/windows-exe").status_code == 404
    (tmp_path / "proofos-agent.exe").write_bytes(b"program")
    (tmp_path / "proofos-agent.exe.version").write_text("9.9.9")
    info = client.get("/v1/agent/release/windows-exe").json()
    assert info["version"] == "9.9.9" and info["sha256"] == hashlib.sha256(b"program").hexdigest()
    assert info["purpose"] != agent_jobs.RELEASE_PURPOSE and info["signature"]
    assert client.get("/v1/agent/download/windows-exe").content == b"program"
