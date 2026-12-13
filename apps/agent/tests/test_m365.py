"""Microsoft 365 OneDrive copy: staging, incremental, safe names, failures keep the last good copy."""
from __future__ import annotations

import httpx
import pytest

from proofos_agent import m365

M = {"tenant_id": "t", "client_id": "c", "client_secret": "s"}


def graph(files, fail_download=False, user="alice@corp.com"):
    calls = {"downloads": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if u.startswith(m365.LOGIN):
            return httpx.Response(200, json={"access_token": "tok"})
        if u.startswith("https://dl.example/"):
            assert "authorization" not in req.headers  # the pre-signed link must not get the bearer token
            if fail_download:
                return httpx.Response(500)
            calls["downloads"] += 1
            return httpx.Response(200, content=files[u.rsplit("/", 1)[1]])
        assert req.headers["authorization"] == "Bearer tok"
        if "/users?" in u:
            return httpx.Response(200, json={"value": [{"id": "u1", "userPrincipalName": user}, {"id": "u2", "userPrincipalName": "bob@corp.com"}]})
        if "/users/u2/" in u:
            return httpx.Response(404)  # no OneDrive
        if "/items/f1/children" in u:
            return httpx.Response(200, json={"value": [{"id": "i2", "name": "..", "size": 3, "eTag": "e2", "file": {}, "@microsoft.graph.downloadUrl": "https://dl.example/b"}]})
        return httpx.Response(200, json={"value": [
            {"id": "i1", "name": "a/b:c.txt", "size": 5, "eTag": "e1", "file": {}, "@microsoft.graph.downloadUrl": "https://dl.example/a"},
            {"id": "f1", "name": "Docs", "folder": {}}]})

    return httpx.MockTransport(handler), calls


def test_copies_files_safely_and_only_changes_next_time(tmp_path):
    files = {"a": b"hello", "b": b"abc"}
    t, calls = graph(files)
    st = m365.sync(M, tmp_path / "stage", tmp_path / "m.json", t)
    assert st["users"] == 2 and st["no_onedrive"] == 1 and st["downloaded"] == 2 and not st["errors"]
    got = sorted(p.relative_to(tmp_path / "stage").as_posix() for p in (tmp_path / "stage").rglob("*") if p.is_file())
    assert got == ["alice@corp.com/Docs/_", "alice@corp.com/a_b_c.txt"]  # ".." and slashes cannot escape
    assert not any(".." in g.split("/") for g in got)
    t2, calls2 = graph(files)
    m365.sync(M, tmp_path / "stage", tmp_path / "m.json", t2)
    assert calls2["downloads"] == 0  # unchanged files are not downloaded again


def test_failed_download_keeps_the_last_good_copy_and_reports(tmp_path):
    t, _ = graph({"a": b"hello", "b": b"abc"})
    m365.sync(M, tmp_path / "stage", tmp_path / "m.json", t)
    changed = graph({"a": b"hello", "b": b"abc"}, fail_download=True)[0]

    def bump(req):  # same listing but new eTags, and downloads fail
        r = changed.handle_request(req)
        return r
    # force a re-download by clearing the manifest signature
    import json
    mp = tmp_path / "m.json"
    mp.write_text(json.dumps({k: "old|1" for k in json.loads(mp.read_text())}))
    st = m365.sync(M, tmp_path / "stage", mp, changed)
    assert st["downloaded"] == 0 and len(st["errors"]) == 2
    assert (tmp_path / "stage" / "alice@corp.com" / "a_b_c.txt").read_bytes() == b"hello"


def test_bad_credentials_stop_with_a_readable_error(tmp_path):
    t = httpx.MockTransport(lambda r: httpx.Response(401, json={"error_description": "AADSTS7000215: Invalid client secret.\r\nTrace ID: x"}))
    with pytest.raises(m365.M365Error, match="AADSTS7000215"):
        m365.sync(M, tmp_path / "s", tmp_path / "m.json", t)


def mailbox(denied=False):
    calls = {"mime": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if u.startswith(m365.LOGIN):
            return httpx.Response(200, json={"access_token": "tok"})
        if "/users?" in u:
            return httpx.Response(200, json={"value": [{"id": "u1", "userPrincipalName": "alice@corp.com"}]})
        if "/drive/" in u:
            return httpx.Response(404)
        if denied:
            return httpx.Response(403)
        if u.endswith("/$value"):
            calls["mime"] += 1
            return httpx.Response(200, content=b"Subject: hi\r\n\r\nbody")
        if "/childFolders" in u:
            return httpx.Response(200, json={"value": [{"id": "f2", "displayName": "..", "childFolderCount": 0}]})
        if "/f1/messages" in u:
            return httpx.Response(200, json={"value": [{"id": "AAA/b=", "receivedDateTime": "2026-12-01T10:00:00Z"}]})
        if "/messages?" in u:
            return httpx.Response(200, json={"value": []})
        return httpx.Response(200, json={"value": [{"id": "f1", "displayName": "Inbox", "childFolderCount": 1}]})

    return httpx.MockTransport(handler), calls


def test_mail_is_saved_once_and_kept_when_access_is_lost(tmp_path):
    cfg = {**M, "include_mail": True}
    t, calls = mailbox()
    st = m365.sync(cfg, tmp_path / "stage", tmp_path / "m.json", t)
    assert st["messages"] == 1 and st["messages_downloaded"] == 1 and not st["errors"]
    (eml,) = list((tmp_path / "stage").rglob("*.eml"))
    assert eml.relative_to(tmp_path / "stage").as_posix().startswith("_mailboxes/alice@corp.com/Inbox/2026-12-01T100000-")
    t2, calls2 = mailbox()
    m365.sync(cfg, tmp_path / "stage", tmp_path / "m.json", t2)
    assert calls2["mime"] == 0
    st = m365.sync(cfg, tmp_path / "stage", tmp_path / "m.json", mailbox(denied=True)[0])
    assert "Mail.Read" in st["errors"][0] and eml.exists()


def sharepoint(denied=False):
    def handler(req: httpx.Request) -> httpx.Response:
        u = str(req.url)
        if u.startswith(m365.LOGIN):
            return httpx.Response(200, json={"access_token": "tok"})
        if u.startswith("https://dl.example/"):
            return httpx.Response(200, content=b"plan")
        if "/users?" in u:
            return httpx.Response(200, json={"value": []})
        if "/sites?" in u:
            if denied:
                return httpx.Response(403)
            return httpx.Response(200, json={"value": [{"id": "s1", "displayName": "Sales", "webUrl": "https://corp.sharepoint.com/sites/sales"},
                                                       {"id": "p1", "displayName": "Alice", "webUrl": "https://corp-my.sharepoint.com/personal/alice"}]})
        if "/sites/s1/drives" in u:
            return httpx.Response(200, json={"value": [{"id": "d1", "name": "Documents"}]})
        assert "/drives/d1/root/children" in u
        return httpx.Response(200, json={"value": [{"id": "i1", "name": "plan.txt", "size": 4, "eTag": "e", "file": {}, "@microsoft.graph.downloadUrl": "https://dl.example/p"}]})

    return httpx.MockTransport(handler)


def test_sharepoint_libraries_are_copied_and_kept_when_access_is_lost(tmp_path):
    cfg = {**M, "include_sharepoint": True}
    st = m365.sync(cfg, tmp_path / "stage", tmp_path / "m.json", sharepoint())
    assert st["sites"] == 1 and st["downloaded"] == 1 and not st["errors"]  # the personal site is not copied twice
    (f,) = list((tmp_path / "stage").rglob("plan.txt"))
    assert f.relative_to(tmp_path / "stage").parts[0] == "_sharepoint" and f.parent.name == "Documents"
    st = m365.sync(cfg, tmp_path / "stage", tmp_path / "m.json", sharepoint(denied=True))
    assert "Sites.Read.All" in st["errors"][0] and f.exists()
