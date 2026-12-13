"""The one-file agent replaces itself only with a signed, matching program that actually starts."""
from __future__ import annotations

import hashlib

from proofos_agent import jobs, updater


class _Reply:
    def __init__(self, status=200, body=None, content=b""):
        self.status_code, self._body, self.content = status, body, content

    def json(self):
        return self._body


def _client(data, version="99.0.0", purpose=updater.BINARY_PURPOSE, served=None):
    info = {"purpose": purpose, "version": version, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data), "signature": "x"}

    class Client:
        def get(self, url, **_):
            return _Reply(content=served or data) if "download" in url else _Reply(body=info)

    return Client()


def _setup(monkeypatch, tmp_path, signed=True, starts=True):
    target = tmp_path / "proofos-agent.exe"
    target.write_bytes(b"old")
    monkeypatch.setattr(jobs, "verify_signature", lambda *a: signed)
    monkeypatch.setattr(updater, "starts_as", lambda *a: starts)
    return target


def test_good_release_replaces_the_program_and_keeps_the_old_one(monkeypatch, tmp_path):
    target = _setup(monkeypatch, tmp_path)
    assert updater.apply_binary_if_newer(_client(b"new"), "key", target)
    assert target.read_bytes() == b"new" and (tmp_path / "proofos-agent.old.exe").read_bytes() == b"old"


def test_bad_releases_leave_the_program_alone(monkeypatch, tmp_path):
    for kwargs, client in (({"signed": False}, _client(b"new")), ({"starts": False}, _client(b"new")),
                           ({}, _client(b"new", served=b"tampered")), ({}, _client(b"new", version="0.0.1")),
                           ({}, _client(b"new", purpose=jobs.RELEASE_PURPOSE))):
        target = _setup(monkeypatch, tmp_path, **kwargs)
        assert not updater.apply_binary_if_newer(client, "key", target)
        assert target.read_bytes() == b"old" and not (tmp_path / "proofos-agent.new.exe").exists()
