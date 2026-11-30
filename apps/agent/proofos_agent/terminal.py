"""Interactive terminal sessions requested by the server over the push channel.

A session starts only from a server-signed envelope addressed to this device (see jobs.check_terminal).
POSIX systems get a real PTY (job control, line editing, full-screen programs). Windows gets PowerShell
over pipes with local echo, which covers command-line administration without third-party ConPTY bindings.
Sessions end on request, when the shell exits, after IDLE_SECONDS without input, or after MAX_SECONDS.
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from typing import Callable

IDLE_SECONDS = 15 * 60
MAX_SECONDS = 2 * 60 * 60
WINDOWS = sys.platform.startswith("win")


class TerminalSession:
    def __init__(self, session_id: int, send: Callable[[dict], None], cols: int = 120, rows: int = 32) -> None:
        self.session_id = session_id
        self._send = send
        self.started = time.monotonic()
        self.last_input = self.started
        self.closed = threading.Event()
        self._proc: subprocess.Popen | None = None
        self._master: int | None = None
        self._start(cols, rows)
        threading.Thread(target=self._read_loop, name=f"term-{session_id}", daemon=True).start()
        threading.Thread(target=self._watchdog, name=f"term-watch-{session_id}", daemon=True).start()

    # ------------------------------------------------------------------ process
    def _start(self, cols: int, rows: int) -> None:
        if WINDOWS:
            self._proc = subprocess.Popen(
                ["powershell.exe", "-NoLogo", "-NoProfile", "-NoExit", "-Command", "-"],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP)
            self._emit("ProofOS terminal (PowerShell). Type 'exit' to end the session.\r\n")
            return
        import pty

        master, slave = pty.openpty()
        self._master = master
        self._resize(cols, rows)
        shell = os.environ.get("SHELL") or "/bin/sh"
        env = {**os.environ, "TERM": "xterm-256color"}
        self._proc = subprocess.Popen([shell, "-l"], stdin=slave, stdout=slave, stderr=slave, env=env,
                                      start_new_session=True, close_fds=True)
        os.close(slave)

    def _resize(self, cols: int, rows: int) -> None:
        if WINDOWS or self._master is None:
            return
        import fcntl
        import struct
        import termios

        fcntl.ioctl(self._master, termios.TIOCSWINSZ, struct.pack("HHHH", max(rows, 2), max(cols, 10), 0, 0))

    # ------------------------------------------------------------------ io
    def _emit(self, text: str) -> None:
        try:
            self._send({"type": "term.output", "session": self.session_id, "data": text})
        except Exception:  # noqa: BLE001 - the server side may already be gone
            pass

    def _read_loop(self) -> None:
        try:
            while not self.closed.is_set():
                if WINDOWS:
                    assert self._proc and self._proc.stdout
                    chunk = self._proc.stdout.read1(4096) if hasattr(self._proc.stdout, "read1") else self._proc.stdout.read(1)
                else:
                    chunk = os.read(self._master, 4096)  # type: ignore[arg-type]
                if not chunk:
                    break
                text = chunk.decode("utf-8", errors="replace")
                self._emit(text.replace("\n", "\r\n") if WINDOWS else text)
        except OSError:
            pass
        self.close("shell exited")

    def write(self, data: str) -> None:
        if self.closed.is_set() or not data:
            return
        self.last_input = time.monotonic()
        if WINDOWS:
            # Pipes have no terminal echo or line discipline: echo locally, map Enter, handle Backspace.
            assert self._proc and self._proc.stdin
            out = []
            for ch in data:
                if ch == "\r":
                    self._emit("\r\n")
                    out.append("\n")
                elif ch in ("\x7f", "\b"):
                    self._emit("\b \b")
                    out.append("\b")
                elif ch == "\x03":
                    self._emit("^C\r\n")
                else:
                    self._emit(ch)
                    out.append(ch)
            payload = "".join(out).replace("\b", "")
            if payload:
                self._proc.stdin.write(payload.encode("utf-8"))
                self._proc.stdin.flush()
            return
        os.write(self._master, data.encode("utf-8"))  # type: ignore[arg-type]

    def resize(self, cols: int, rows: int) -> None:
        self._resize(cols, rows)

    # ------------------------------------------------------------------ lifecycle
    def _watchdog(self) -> None:
        while not self.closed.wait(5):
            now = time.monotonic()
            if now - self.last_input > IDLE_SECONDS:
                self.close(f"idle for {IDLE_SECONDS // 60} minutes")
            elif now - self.started > MAX_SECONDS:
                self.close(f"maximum session length {MAX_SECONDS // 3600} h reached")

    def close(self, reason: str = "closed") -> None:
        if self.closed.is_set():
            return
        self.closed.set()
        code = None
        if self._proc and self._proc.poll() is None:
            from proofos_agent.executor import kill_tree

            kill_tree(self._proc)
        if self._proc:
            try:
                code = self._proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                code = None
        if self._master is not None:
            try:
                os.close(self._master)
            except OSError:
                pass
        try:
            self._send({"type": "term.exit", "session": self.session_id, "code": code, "reason": reason})
        except Exception:  # noqa: BLE001
            pass
