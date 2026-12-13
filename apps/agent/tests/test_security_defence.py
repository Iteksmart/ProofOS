"""Agent security: change detection, redaction, and containment safety (nothing here touches the real machine)."""
from __future__ import annotations

import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from proofos_agent import defence, security  # noqa: E402


def proc(pid, name, exe, parent=1, cmd=""):
    return {"pid": pid, "ppid": parent, "name": name, "exe": exe, "cmdline": cmd, "user": "u", "started": 1_700_000_000.0 + pid}


def test_baseline_then_new_things_are_reported():
    st = security.State(None)
    base = [proc(1, "explorer.exe", r"C:\Windows\explorer.exe"), proc(2, "chrome.exe", r"C:\Program Files\Chrome\chrome.exe")]
    assert security.analyze(st, base, [], [], ["alice"], {}, [], detail=False, learning=True) == []  # learning: quiet
    cur = base + [proc(3, "winword.exe", r"C:\Program Files\Office\winword.exe"),
                  proc(4, "powershell.exe", r"C:\Users\bob\AppData\Local\Temp\x\powershell.exe", parent=3, cmd="powershell -enc AAAA --password=hunter2")]
    ev = security.analyze(st, cur, [{"port": 4444, "addr": "0.0.0.0", "proc": "nc.exe", "exe": r"C:\Temp\nc.exe", "pid": 9}],
                          [{"rip": "45.33.32.156", "rport": 443, "proc": "powershell.exe", "exe": r"C:\Users\bob\AppData\Local\Temp\x\powershell.exe", "pid": 4},
                           {"rip": "192.168.1.5", "rport": 445, "proc": "explorer.exe", "exe": "", "pid": 1},
                           {"rip": "142.250.80.46", "rport": 443, "proc": "chrome.exe", "exe": r"C:\Program Files\Chrome\chrome.exe", "pid": 2}],
                          ["alice", "mallory"], {}, [], detail=True, learning=False)
    kinds = [e["kind"] for e in ev]
    assert kinds.count("process_start") == 2 and "new_listener" in kinds and "admin_added" in kinds
    dests = [e for e in ev if e["kind"] == "new_destination"]
    assert [e["data"]["rip"] for e in dests] == ["45.33.32.156"]  # not the private address, not a browser's ordinary traffic
    shell = next(e for e in ev if e["kind"] == "process_start" and e["data"]["name"] == "powershell.exe")
    assert shell["data"]["parent"] == "winword.exe" and shell["data"]["risky_location"] and "hunter2" not in shell["data"]["cmdline"]
    assert shell["data"]["pid"] == 4 and isinstance(shell["data"]["started"], int)
    assert security.analyze(st, cur, [], [], ["alice", "mallory"], {}, [], detail=False, learning=False) == []  # nothing new: nothing sent


def test_file_integrity_and_failed_login_burst():
    st = security.State(None)
    security.analyze(st, [], [], [], [], {"/etc/hosts": "aaa", "/etc/passwd": "bbb"}, [], detail=False, learning=True)
    ev = security.analyze(st, [], [], [], [], {"/etc/hosts": "ccc", "/etc/passwd": "bbb"},
                          [{"user": "root", "source": "104.18.32.7"}] * 25, detail=False, learning=False)
    assert [e["data"]["path"] for e in ev if e["kind"] == "file_changed"] == ["/etc/hosts"]
    burst = next(e for e in ev if e["kind"] == "failed_logins")
    assert burst["data"]["count"] == 25 and burst["data"]["sources"] == {"104.18.32.7": 25}
    assert security.analyze(st, [], [], [], [], {}, [{"user": "x", "source": "y"}] * 3, detail=False, learning=False) == []  # a few typos are not an attack


def test_redaction_never_leaks_common_secrets():
    cases = {"curl -u admin:Sup3rSecret https://x": "Sup3rSecret", "x --password=hunter2": "hunter2", "tool token=abc123def": "abc123def",
             "psql postgres://app:S3cret@db/x": "S3cret", "net user bob P@ssw0rd /add": "P@ssw0rd", "aws AKIAABCDEFGHIJKLMNOP": "AKIAABCDEFGHIJKLMNOP",
             "mysql -h db -u root -pSecret99 mydb": "Secret99", "curl -H 'Authorization: Bearer abcdefghijklmnop12345'": "abcdefghijklmnop12345"}
    for text, secret in cases.items():
        assert secret not in security.redact(text), text
    assert security.redact("ls -la /tmp") == "ls -la /tmp"


def test_unclean_restart_and_tampering_are_noticed(tmp_path):
    agent_file = tmp_path / "agent.pyz"
    agent_file.write_text("v1")
    c1 = security.Collector(tmp_path, [str(agent_file)])
    assert c1.boot_events == []
    c1.state.data["clean_stop"] = False  # killed or power lost: never reached stop()
    c1.state.save()
    agent_file.write_text("v2-modified")
    c2 = security.Collector(tmp_path, [str(agent_file)])
    kinds = {e["kind"] for e in c2.boot_events}
    assert kinds == {"agent_unclean_restart", "agent_files_changed"}
    c2.stop()
    assert security.Collector(tmp_path, [str(agent_file)]).boot_events == []


class Recorder:
    def __init__(self, code=0):
        self.cmds, self.code = [], code

    def __call__(self, cmd, timeout=30):
        self.cmds.append(cmd)
        return self.code, ""


def make_defence(tmp_path, monkeypatch, code=0):
    rec, ps = Recorder(code), Recorder(code)
    d = defence.Defence(tmp_path, "https://proofos.example.test", run=rec, ps=ps)
    monkeypatch.setattr(d, "_api_ips", lambda: {"34.120.10.20"})
    return d, rec, ps


def test_block_ip_refuses_private_and_the_proofos_server(tmp_path, monkeypatch):
    d, rec, ps = make_defence(tmp_path, monkeypatch)
    for bad in ("10.0.0.5", "127.0.0.1", "192.168.1.1", "not-an-ip", "34.120.10.20"):
        assert d.block_ip({"ip": bad})["status"] == "failed"
    assert rec.cmds == [] and ps.cmds == []  # nothing ran
    ok = d.block_ip({"ip": "104.18.32.7"})
    assert ok["status"] == "success" and (rec.cmds or ps.cmds)


def test_disable_account_protects_admin_root_and_current_user(tmp_path, monkeypatch):
    d, rec, ps = make_defence(tmp_path, monkeypatch)
    monkeypatch.setattr(defence.getpass, "getuser", lambda: "alice")
    for bad in ("Administrator", "root", "SYSTEM", "alice", "a;rm -rf /", "DOMAIN\\bob", ""):
        assert d.disable_account({"user": bad})["status"] == "failed", bad
    assert rec.cmds == []
    assert d.disable_account({"user": "mallory"})["status"] == "success"
    assert d.disable_account({"user": "mallory"}, undo=True)["status"] == "success"


def test_kill_process_only_the_flagged_process(tmp_path, monkeypatch):
    import psutil

    d, *_ = make_defence(tmp_path, monkeypatch)
    me = psutil.Process()
    assert d.kill_process({"pid": me.pid, "exe": me.exe(), "started": int(me.create_time())})["status"] == "failed"  # never the agent itself
    assert d.kill_process({"pid": 4242424, "exe": "x", "started": 1})["status"] == "success"  # already gone
    victim = psutil.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        wrong_start = d.kill_process({"pid": victim.pid, "exe": victim.exe(), "started": int(victim.create_time()) - 500})
        assert wrong_start["status"] == "failed" and victim.is_running()  # a reused pid is not killed
        right = d.kill_process({"pid": victim.pid, "exe": victim.exe(), "started": int(victim.create_time())})
        assert right["status"] == "success"
        victim.wait(5)
    finally:
        if victim.poll() is None:
            victim.kill()


def test_isolation_keeps_proofos_reachable_rolls_back_and_expires(tmp_path, monkeypatch):
    d, rec, ps = make_defence(tmp_path, monkeypatch)
    monkeypatch.setattr(defence, "IS_WIN", False)
    r = d.isolate({"ttl_s": 600})
    assert r["status"] == "success" and ["iptables", "-A", "PROOFOS_ISOLATE", "-d", "34.120.10.20", "-p", "tcp", "--dport", "443", "-j", "ACCEPT"] in rec.cmds
    assert d.state["isolation"] and d.isolate({})["detail"] == "already isolated"
    d.state["isolation"]["until"] = time.time() - 1  # nobody confirmed: it ends by itself
    d.tick()
    assert d.state["isolation"] is None and ["iptables", "-X", "PROOFOS_ISOLATE"] in rec.cmds
    # If the server's address cannot be worked out, isolating would cut the machine off for good: refuse.
    monkeypatch.setattr(d, "_api_ips", lambda: set())
    assert d.isolate({})["status"] == "failed" and d.state["isolation"] is None
    # A failing step rolls everything back.
    d2, rec2, _ = make_defence(tmp_path / "x" if (tmp_path / "x").mkdir() is None else tmp_path, monkeypatch, code=1)
    monkeypatch.setattr(d2, "_api_ips", lambda: {"34.120.10.20"})
    assert d2.isolate({})["status"] == "failed" and d2.state["isolation"] is None


def test_unknown_action_is_refused(tmp_path, monkeypatch):
    d, *_ = make_defence(tmp_path, monkeypatch)
    assert d.run_task({"action": "format_disk", "params": {}})["status"] == "failed"


def test_windows_failed_login_command_can_be_built(monkeypatch):
    """A literal % in the PowerShell once crashed every telemetry pass on Windows."""
    from proofos_agent import security

    seen = []
    monkeypatch.setattr(security, "IS_WIN", True)
    monkeypatch.setattr(security, "_run", lambda argv, timeout: seen.append(argv[-1]) or "eve|203.0.113.9\n")
    assert security.snapshot_failed_logins(300) == [{"user": "eve", "source": "203.0.113.9"}]
    assert "AddSeconds(-300)" in seen[0] and "| % {" in seen[0]
