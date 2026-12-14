"""The Windows program is signed only when a certificate is configured."""
from __future__ import annotations

import importlib.util
import pathlib

spec = importlib.util.spec_from_file_location("agent_build", pathlib.Path(__file__).resolve().parents[1] / "build.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


def test_signing_is_skipped_without_a_certificate(monkeypatch):
    monkeypatch.delenv("PROOFOS_SIGN_THUMBPRINT", raising=False)
    monkeypatch.setattr(build.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not run")))
    assert build.sign_binary(pathlib.Path("agent.exe")) is False


def test_signing_signs_then_verifies(monkeypatch):
    calls = []
    monkeypatch.setenv("PROOFOS_SIGN_THUMBPRINT", "ab cd")
    monkeypatch.setenv("PROOFOS_SIGNTOOL", "signtool.exe")
    monkeypatch.setattr(build.subprocess, "run", lambda args, **k: calls.append(args))
    assert build.sign_binary(pathlib.Path("agent.exe")) is True
    assert [c[1] for c in calls] == ["sign", "verify"] and calls[0][3] == "abcd"
