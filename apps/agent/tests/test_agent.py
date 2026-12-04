"""Agent-side guarantees: nothing runs unless it is signed, current, addressed here and allowed locally."""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import pathlib
import sys
import threading
import time

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from proofos_agent import executor, inventory, jobs, service, updater  # noqa: E402
from proofos_agent.state import State  # noqa: E402

KEY = Ed25519PrivateKey.generate()
PUB = KEY.public_key().public_bytes_raw().hex()
NOW = dt.datetime(2026, 11, 17, 12, tzinfo=dt.timezone.utc)


def signed(body="echo hi", device_id=7, run_id=1, expires=NOW + dt.timedelta(hours=1), key=KEY, **override):
    env = {"purpose": jobs.JOB_PURPOSE, "run_id": run_id, "device_id": device_id, "org_id": 1, "name": "t", "body": body,
           "body_sha256": hashlib.sha256(body.encode()).hexdigest(), "timeout_s": 60, "issued_at": NOW.isoformat(),
           "expires_at": expires.isoformat(), "nonce": "ab", **override}
    return {"envelope": env, "signature": base64.b64encode(key.sign(jobs.canonical(env))).decode()}


def check(job, seen=frozenset()):
    return jobs.check(job, public_key_hex=PUB, device_id=7, seen=set(seen), now=NOW)


def test_valid_job_passes():
    assert check(signed())["body"] == "echo hi"


@pytest.mark.parametrize("tool, output, expected", [
    ("dpkg-query", "curl\t8.5\tUbuntu Developers <maintainers@example.invalid>\t\tcurl\t8.5-1\n",
     {"name": "curl", "version": "8.5", "publisher": "Ubuntu Developers", "source": "curl", "source_version": "8.5-1"}),
    ("rpm", "curl\t8.5-1\tFedora Project\tAnother Packager\n",
     {"name": "curl", "version": "8.5-1", "publisher": "Fedora Project", "source": "", "source_version": ""}),
    ("rpm", "curl\t8.5-1\t(none)\tFedora Packagers <maintainers@example.invalid>\n",
     {"name": "curl", "version": "8.5-1", "publisher": "Fedora Packagers", "source": "", "source_version": ""}),
    ("rpm", "curl\t8.5-1\t(none)\t(none)\n",
     {"name": "curl", "version": "8.5-1", "publisher": "", "source": "", "source_version": ""}),
])
def test_linux_software_inventory_reports_native_authority(monkeypatch, tool, output, expected):
    from types import SimpleNamespace

    def run(cmd, **kwargs):
        assert cmd[0] == tool and kwargs["check"]
        if tool == "dpkg-query":
            assert "${Maintainer}" in cmd[-1] and "${source:Version}" in cmd[-1]
        else:
            assert "%{VENDOR}" in cmd[-1] and "%{PACKAGER}" in cmd[-1]
        return SimpleNamespace(stdout=output)

    monkeypatch.setattr(inventory.platform, "system", lambda: "Linux")
    monkeypatch.setattr(inventory.shutil, "which", lambda name: name if name == tool else None)
    monkeypatch.setattr(inventory.subprocess, "run", run)
    assert inventory.software_inventory() == [expected]


@pytest.mark.parametrize("lsblk_output, expected_uuid", [
    ('{"blockdevices":[{"path":"/dev/dm-0","fstype":"btrfs","uuid":"rv-uuid"},'
     '{"path":"/dev/dm-1","fstype":"squashfs","uuid":null}]}', "rv-uuid"),
    ("", None),
])
def test_linux_inventory_reports_filesystem_uuid_for_each_mount(monkeypatch, lsblk_output, expected_uuid):
    from types import SimpleNamespace

    import psutil

    calls = []
    mount_calls = []

    def lsblk(command, timeout):
        calls.append((command, timeout))
        return lsblk_output

    def mounted_uuid(path, filesystem):
        mount_calls.append((path, filesystem))
        return {"btrfs": "rv-mounted-uuid", "erofs": "erofs-mounted-uuid"}[filesystem]

    realpath = inventory.os.path.realpath
    paths = {"/dev/mapper/rv": "/dev/dm-0", "/dev/dm-0": "/dev/dm-0", "/dev/dm-1": "/dev/dm-1"}
    monkeypatch.setattr(inventory.os.path, "realpath", lambda path, *args, **kwargs:
                        paths[path] if path in paths else realpath(path, *args, **kwargs))
    monkeypatch.setattr(inventory.platform, "system", lambda: "Linux")
    monkeypatch.setattr(inventory.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(inventory, "_run", lsblk)
    monkeypatch.setattr(inventory, "_linux_mounted_uuid", mounted_uuid)
    monkeypatch.setattr(inventory, "posture", dict)
    monkeypatch.setattr(inventory, "disk_health", list)
    monkeypatch.setattr(inventory, "software_inventory", list)
    monkeypatch.setattr(psutil, "disk_usage", lambda _mount: SimpleNamespace(total=1024, free=512))
    monkeypatch.setattr(psutil, "disk_partitions", lambda: [
        SimpleNamespace(device="/dev/mapper/rv", mountpoint="/home/hatch", fstype="btrfs"),
        SimpleNamespace(device="/dev/mapper/rv[/@data]", mountpoint="/data", fstype="btrfs"),
        SimpleNamespace(device="/dev/vdc1", mountpoint="/etc/hosts", fstype="erofs"),
        SimpleNamespace(device="/dev/vdc1", mountpoint="/opt/covered", fstype="erofs"),
        SimpleNamespace(device="/dev/dm-1", mountpoint="/opt/covered", fstype="squashfs"),
        SimpleNamespace(device="/dev/dm-1", mountpoint="/opt/hatch", fstype="squashfs"),
        SimpleNamespace(device="server:/export", mountpoint="/shared", fstype="nfs"),
    ])

    disks = inventory.detailed_inventory()["disks"]
    assert calls == [(["lsblk", "--json", "--list", "--paths", "--output", "PATH,FSTYPE,UUID"], 5)]
    btrfs_uuid = expected_uuid or "rv-mounted-uuid"
    assert [disk["fs_uuid"] for disk in disks] == [btrfs_uuid, btrfs_uuid, "erofs-mounted-uuid", None, None, None, None]
    assert mount_calls == ([] if expected_uuid else [("/home/hatch", "btrfs"), ("/data", "btrfs")]) + [("/etc/hosts", "erofs")]
    assert [disk["mountpoint"] for disk in disks] == ["/home/hatch", "/data", "/etc/hosts", "/opt/covered", "/opt/covered", "/opt/hatch", "/shared"]


@pytest.mark.parametrize("job, reason", [
    (signed(key=Ed25519PrivateKey.generate()), "signature"),
    (signed(device_id=8), "another device"),
    (signed(expires=NOW - dt.timedelta(seconds=1)), "expired"),
    (signed(purpose="proofos.agent.release.v1"), "not an agent job"),
    (signed(body_sha256="0" * 64), "signed hash"),
    ({"envelope": "x", "signature": 1}, "malformed"),
])
def test_rejections(job, reason):
    with pytest.raises(jobs.Rejected, match=reason):
        check(job)


def test_tampered_body_or_replay_is_rejected():
    job = signed()
    job["envelope"]["body"] = "rm -rf /"
    with pytest.raises(jobs.Rejected, match="signature"):
        check(job)
    with pytest.raises(jobs.Rejected, match="replay"):
        check(signed(run_id=5), seen={5})


def test_local_policy_wins():
    assert jobs.policy_block("ls", allow_commands=True, deny_patterns=[], locked=False) is None
    assert "locked" in jobs.policy_block("ls", allow_commands=True, deny_patterns=[], locked=True)
    assert "disabled" in jobs.policy_block("ls", allow_commands=False, deny_patterns=[], locked=False)
    assert "deny rule" in jobs.policy_block("Format-Volume -DriveLetter C", allow_commands=True, deny_patterns=[r"format-volume"], locked=False)


def test_state_persists_seen_runs_and_lockdown(tmp_path):
    state = State(tmp_path)
    state.mark_seen(41)
    state.set_lockdown(True)
    again = State(tmp_path)
    assert 41 in again.seen and again.locked
    again.set_lockdown(False)
    assert not State(tmp_path).locked
    state.spool_result(9, "out", 0)
    assert [p.name for p in State(tmp_path).spooled()] == ["9.json"]


def test_interpreter_directive():
    assert executor.interpreter_of("#proofos:shell=powershell\nGet-Date") == ("powershell", "Get-Date")
    assert executor.interpreter_of("#proofos:shell=evil\nx")[1].startswith("#proofos")
    assert executor.interpreter_of("ls")[0] == ("cmd" if sys.platform.startswith("win") else "sh")


def test_executor_streams_and_cancels(tmp_path):
    chunks = []
    out, code = executor.run(f'"{sys.executable}" -c "print(1); print(2)"', timeout=30, workdir=str(tmp_path), on_output=chunks.append)
    assert code == 0 and out.split() == ["1", "2"] and "".join(chunks).split() == ["1", "2"]

    handle = executor.Running()
    threading.Timer(1.0, handle.cancelled.set).start()
    started = time.monotonic()
    body = f'"{sys.executable}" -c "import time; [time.sleep(0.2) for _ in range(300)]"'
    out, code = executor.run(body, timeout=60, workdir=str(tmp_path), on_output=lambda c: None, handle=handle)
    assert code == 130 and "cancelled" in out and time.monotonic() - started < 10

    out, code = executor.run(f'"{sys.executable}" -c "import sys; sys.exit(3)"', timeout=30, workdir=str(tmp_path), on_output=lambda c: None)
    assert code == 3


def test_update_requires_server_signature(tmp_path, monkeypatch):
    target = tmp_path / "proofos-agent.pyz"
    target.write_bytes(b"old")
    payload = b"new build"
    manifest = {"purpose": jobs.RELEASE_PURPOSE, "version": "99.0.0", "sha256": hashlib.sha256(payload).hexdigest(), "size": len(payload)}

    def server(sig_key):
        sig = base64.b64encode(sig_key.sign(jobs.canonical(manifest))).decode()
        return httpx.Client(base_url="http://srv", transport=httpx.MockTransport(lambda r: httpx.Response(200,
            json={**manifest, "signature": sig}) if r.url.path.endswith("/release") else httpx.Response(200, content=payload)))

    assert updater.apply_if_newer(server(Ed25519PrivateKey.generate()), PUB, target) is False
    assert target.read_bytes() == b"old"
    assert updater.apply_if_newer(server(KEY), PUB, target) is True
    assert target.read_bytes() == payload


def test_service_definitions_render():
    pyz, cfg = pathlib.Path("/opt/proofos-agent/proofos-agent.pyz"), pathlib.Path("/etc/proofos-agent/config.json")
    assert "Restart=always" in service.systemd_unit("/usr/bin/python3", pyz, cfg)
    assert "<key>KeepAlive</key><true/>" in service.launchd_plist("/usr/bin/python3", pyz, cfg)
    xml = service.windows_task_xml(r"C:\Python\pythonw.exe", pyz, cfg)
    assert "S-1-5-18" in xml and "<RestartOnFailure>" in xml and "&quot;" not in xml.split("<Arguments>")[0]


def terminal_request(device_id=7, session_id=3, expires=NOW + dt.timedelta(seconds=60), key=KEY, **override):
    env = {"purpose": jobs.TERMINAL_PURPOSE, "device_id": device_id, "session_id": session_id, "requested_by": "ops@example.com",
           "cols": 120, "rows": 32, "issued_at": NOW.isoformat(), "expires_at": expires.isoformat(), "nonce": "cd", **override}
    return {"envelope": env, "signature": base64.b64encode(key.sign(jobs.canonical(env))).decode()}


def test_terminal_request_verification():
    ok = jobs.check_terminal(terminal_request(), public_key_hex=PUB, device_id=7, now=NOW)
    assert ok["session_id"] == 3
    for bad, reason in [
        (terminal_request(key=Ed25519PrivateKey.generate()), "signature"),
        (terminal_request(device_id=9), "another device"),
        (terminal_request(expires=NOW - dt.timedelta(seconds=1)), "expired"),
        (terminal_request(purpose=jobs.JOB_PURPOSE), "not a terminal request"),
    ]:
        with pytest.raises(jobs.Rejected, match=reason):
            jobs.check_terminal(bad, public_key_hex=PUB, device_id=7, now=NOW)


def test_terminal_session_runs_commands_and_reports_exit():
    from proofos_agent.terminal import TerminalSession

    sent = []
    session = TerminalSession(11, sent.append)
    time.sleep(1.5)
    session.write("echo proofos-term-ok\r")
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and "proofos-term-ok" not in "".join(m.get("data", "") for m in sent if m["type"] == "term.output").replace("echo proofos-term-ok", ""):
        time.sleep(0.2)
    output = "".join(m.get("data", "") for m in sent if m["type"] == "term.output")
    assert output.count("proofos-term-ok") >= 2  # echoed command plus its output
    session.close("test done")
    assert sent[-1]["type"] == "term.exit" and sent[-1]["session"] == 11 and session.closed.is_set()
