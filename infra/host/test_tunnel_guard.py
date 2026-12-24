"""Runs tunnel-guard.ps1 against a stand-in cloudflared (a copy of node.exe), so the real tunnel is never touched.

    python -m pytest infra/host/test_tunnel_guard.py      # Windows only
"""
import json
import pathlib
import shutil
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(sys.platform != "win32" or not NODE, reason="needs Windows and node")
GUARD = pathlib.Path(__file__).with_name("tunnel-guard.ps1")
# "hang": the port accepts and never answers, as on 24 Dec 2026. "down": /ready says 503. "ok": /ready says 200.
FAKE = """const fs=require('fs');
require('http').createServer((q,r)=>{const m=fs.readFileSync(%s,'utf8').trim();
 if(m==='hang')return; r.statusCode=m==='ok'?200:503; r.end('{}')}).listen(%d,'127.0.0.1');"""


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Bench:
    def __init__(self, tmp: pathlib.Path):
        self.tmp, self.port, self.public = tmp, free_port(), 200
        self.exe = tmp / f"fake-cloudflared-{self.port}.exe"
        shutil.copy(NODE, self.exe)
        self.mode, self.config, self.logs = tmp / "mode", tmp / "config.yml", tmp / "logs"
        self.config.write_text("")
        (tmp / "tunnel").write_text(FAKE % (json.dumps(str(self.mode)), self.port))
        self.mode.write_text("ok")
        bench = self

        class Public(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(bench.public)
                self.end_headers()

            def log_message(self, *a):
                pass

        self.web = ThreadingHTTPServer(("127.0.0.1", 0), Public)
        threading.Thread(target=self.web.serve_forever, daemon=True).start()
        self.edge = f"127.0.0.1:{self.web.server_port}"

    def run(self, **kw) -> str:
        opts = {"Exe": self.exe, "Config": self.config, "LogDir": self.logs, "PublicUrl": f"http://127.0.0.1:{self.web.server_port}/",
                "Edge": self.edge, "Ports": self.port, "FailSeconds": 0, "CooldownSeconds": 0, "GraceSeconds": 0, **kw}
        argv = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(GUARD)]
        for k, v in opts.items():
            argv += [f"-{k}", str(v)]
        out = self.tmp / "out.txt"  # a file, not a pipe: the tunnel it starts would keep a pipe open
        with out.open("w") as f:
            r = subprocess.run(argv, cwd=self.tmp, stdout=f, stderr=subprocess.STDOUT, timeout=90)
        assert r.returncode == 0, out.read_text()
        return out.read_text()

    def pids(self) -> list[int]:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", f"(Get-Process '{self.exe.stem}' -ErrorAction SilentlyContinue).Id; exit 0"],
                           capture_output=True, text=True)
        return [int(x) for x in r.stdout.split()]

    def close(self):
        self.web.shutdown()
        subprocess.run(["taskkill", "/F", "/IM", self.exe.name], capture_output=True)
        time.sleep(0.5)


@pytest.fixture()
def bench(tmp_path):
    b = Bench(tmp_path)
    yield b
    b.close()


def test_missing_tunnel_is_started_once_and_a_connected_one_is_left_alone(bench):
    assert "connected (pid" in bench.run()
    first = bench.pids()
    assert len(first) == 1
    assert "connected" in bench.run()
    assert bench.pids() == first


def test_hung_tunnel_is_restarted_on_the_third_failed_check(bench):
    bench.run()
    first = bench.pids()
    bench.mode.write_text("hang")
    assert "failed check 1" in bench.run()
    assert "failed check 2" in bench.run()
    assert bench.pids() == first
    bench.mode.write_text("down")
    threading.Timer(4, lambda: bench.mode.write_text("ok")).start()
    out = bench.run()
    assert "restarting after 3 failed checks" in out and "connected (pid" in out
    assert len(bench.pids()) == 1 and bench.pids() != first


def test_a_short_blip_resets_the_count(bench):
    bench.run()
    first = bench.pids()
    for mode in ("down", "down", "ok", "down", "down"):
        bench.mode.write_text(mode)
        out = bench.run()
    assert "failed check 2" in out and bench.pids() == first


def test_no_restart_while_the_internet_is_down_or_just_after_a_restart(bench):
    bench.run()
    first = bench.pids()
    bench.mode.write_text("down")
    bench.run(), bench.run()
    assert "can't be reached" in bench.run(Edge=f"127.0.0.1:{free_port()}")
    assert "waiting" in bench.run(CooldownSeconds=600)
    assert "failed check 5" in bench.run(FailSeconds=600)
    assert bench.pids() == first


def test_public_530_counts_but_a_broken_service_does_not(bench):
    bench.run()
    bench.public = 502
    assert "failed" not in bench.run()
    bench.public = 530
    assert "public address returns 530" in bench.run()


def test_two_guards_at_once_start_one_tunnel(bench):
    threads = [threading.Thread(target=lambda: subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(GUARD), "-Exe", str(bench.exe), "-Config", str(bench.config),
         "-LogDir", str(bench.logs), "-Ports", str(bench.port), "-PublicUrl", f"http://{bench.edge}/"], cwd=bench.tmp, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90))
        for _ in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(bench.pids()) == 1
