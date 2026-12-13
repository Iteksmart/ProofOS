"""Install the agent as an always-on system service (systemd, launchd, Windows Task Scheduler)."""
from __future__ import annotations

import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile
from xml.sax.saxutils import escape

from proofos_agent.updater import RESTART_EXIT, running_archive

LABEL = "dev.proofos.agent"
TASK = "ProofOS Agent"


def persist_proxy_environment(config: pathlib.Path) -> None:
    from proofos_agent.network import PROXY_NAMES, prepare_proxy_environment

    prepare_proxy_environment()
    exported = {k: os.environ[k] for k in PROXY_NAMES if k in os.environ}
    if not exported:
        return  # retain an existing service proxy on a repair without shell exports
    path = config.parent / "proxy.env"
    settings = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            parts = shlex.split(line, comments=True)
            if len(parts) == 1 and "=" in parts[0]:
                key, value = parts[0].split("=", 1)
                if key in PROXY_NAMES:
                    settings[key] = value
    settings.update(exported)
    if any("\n" in value or "\r" in value for value in settings.values()):
        raise SystemExit("Proxy settings must not contain newlines.")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            fd = None
            for name, value in settings.items():
                escaped = value.replace("\\", "\\\\").replace('"', '\\"')
                stream.write(f'{name}="{escaped}"\n')
    finally:
        if fd is not None:
            os.close(fd)


def install_dir() -> pathlib.Path:
    if sys.platform.startswith("win"):
        return pathlib.Path(os.getenv("ProgramFiles", r"C:\Program Files")) / "ProofOS" / "Agent"
    if sys.platform == "darwin":
        return pathlib.Path("/usr/local/proofos-agent")
    return pathlib.Path("/opt/proofos-agent")


def frozen() -> bool:
    """True for the one-file build, which carries its own Python and libraries."""
    return bool(getattr(sys, "frozen", False))


def _install_payload() -> pathlib.Path:
    if frozen():
        if not sys.platform.startswith("win"):
            raise SystemExit("the one-file agent installs as a service on Windows only; use proofos-agent.pyz here")
        target = install_dir() / "proofos-agent.exe"
        target.parent.mkdir(parents=True, exist_ok=True)
        if pathlib.Path(sys.executable).resolve() != target.resolve():
            subprocess.run(["schtasks", "/End", "/TN", TASK], capture_output=True)  # a running copy cannot be overwritten
            shutil.copy2(sys.executable, target)
        return target
    source = running_archive()
    if source is None:
        raise SystemExit("install-service must be run from proofos-agent.pyz (download it from your ProofOS server)")
    target = install_dir() / "proofos-agent.pyz"
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.resolve() != target.resolve():
        shutil.copy2(source, target)
    return target


def _run(argv: list[str]) -> None:
    result = subprocess.run(argv, capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(f"{' '.join(argv[:3])} failed: {(result.stderr or result.stdout).strip()}")


def systemd_unit(python: str, pyz: pathlib.Path, config: pathlib.Path) -> str:
    return f"""[Unit]
Description=ProofOS endpoint agent
After=network-online.target
Wants=network-online.target

[Service]
ExecStart={python} {pyz} --config {config} run
Restart=always
RestartSec=5
SuccessExitStatus={RESTART_EXIT}
Environment=PYTHONUNBUFFERED=1
EnvironmentFile=-{config.parent / 'proxy.env'}

[Install]
WantedBy=multi-user.target
"""


def launchd_plist(python: str, pyz: pathlib.Path, config: pathlib.Path) -> str:
    args = "".join(f"<string>{escape(str(a))}</string>" for a in (python, pyz, "--config", config, "run"))
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>{LABEL}</string>
<key>ProgramArguments</key><array>{args}</array>
<key>RunAtLoad</key><true/>
<key>KeepAlive</key><true/>
<key>StandardErrorPath</key><string>/var/log/proofos-agent.log</string>
</dict></plist>
"""


def windows_task_xml(python: str, pyz: pathlib.Path | None, config: pathlib.Path) -> str:
    script = f'"{pyz}" ' if pyz else ""  # the one-file build is its own program
    arguments = escape(f'{script}--config "{config}" run')
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.4" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>ProofOS endpoint agent</Description></RegistrationInfo>
  <Triggers><BootTrigger><Enabled>true</Enabled></BootTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>S-1-5-18</UserId><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <RestartOnFailure><Interval>PT1M</Interval><Count>999</Count></RestartOnFailure>
    <StartWhenAvailable>true</StartWhenAvailable>
    <Hidden>true</Hidden>
  </Settings>
  <Actions Context="Author"><Exec><Command>{escape(python)}</Command><Arguments>{arguments}</Arguments></Exec></Actions>
</Task>
"""


REQUIRED = ("httpx", "psutil", "websockets", "cryptography")


def check_system_packages(python: str) -> None:
    """The service runs as SYSTEM/root, which cannot see packages installed in a user's profile. Check the
    imports the way the service will (user site-packages disabled) before installing anything."""
    if sys.version_info.releaselevel != "final":
        raise SystemExit(f"This is a preview Python ({sys.version.split()[0]}); compiled packages such as cryptography often do not load on it. "
                         "Run the agent with a released Python 3.10-3.14 instead, for example:  py -3.13 proofos-agent.pyz install-service  "
                         "(install its packages with  py -3.13 -m pip install " + " ".join(REQUIRED) + "  first).")
    # Import the compiled parts too: a wheel can install fine and still fail to load (missing DLL, wrong ABI).
    probe = subprocess.run([python, "-s", "-c", "import " + ", ".join(REQUIRED) + "; import cryptography.hazmat.bindings._rust"],
                           capture_output=True, text=True)
    if probe.returncode != 0:
        missing = (probe.stderr.strip().splitlines() or ["unknown import error"])[-1]
        if "DLL load failed" in missing:
            raise SystemExit(f"A compiled package will not load with this Python ({missing}). Install the Microsoft Visual C++ "
                             "Redistributable, or use a released Python 3.10-3.14 (for example  py -3.13 ...).")
        fix = ("$env:PYTHONNOUSERSITE = '1'; py -m pip install " if sys.platform.startswith("win") else "sudo python3 -m pip install ") + " ".join(REQUIRED)
        raise SystemExit(f"The agent's Python packages are not installed for the whole machine ({missing}). "
                         f"The service would start and stop at once. As administrator, run:\n  {fix}\nthen run install-service again.")


def install(config: pathlib.Path) -> str:
    if not frozen():
        check_system_packages(sys.executable)
    pyz = _install_payload()
    python = sys.executable
    if sys.platform.startswith("win"):
        if frozen():
            python, pyz = str(pyz), None
        else:
            python = python.replace("python.exe", "pythonw.exe") if os.path.exists(python.replace("python.exe", "pythonw.exe")) else python
        fd, xml = tempfile.mkstemp(suffix=".xml")
        with os.fdopen(fd, "w", encoding="utf-16") as handle:
            handle.write(windows_task_xml(python, pyz, config))
        # Stop a running agent first: the task ignores a new start while one runs, so an upgrade would keep the old version.
        subprocess.run(["schtasks", "/End", "/TN", TASK], capture_output=True)
        try:
            _run(["schtasks", "/Create", "/TN", TASK, "/XML", xml, "/F"])
        finally:
            os.unlink(xml)
        _run(["schtasks", "/Run", "/TN", TASK])
        return f"Installed scheduled task '{TASK}' (runs as SYSTEM at boot, restarts on failure)."
    if sys.platform == "darwin":
        plist = pathlib.Path(f"/Library/LaunchDaemons/{LABEL}.plist")
        plist.write_text(launchd_plist(python, pyz, config), encoding="utf-8")
        os.chmod(plist, 0o644)
        subprocess.run(["launchctl", "bootout", f"system/{LABEL}"], capture_output=True)
        _run(["launchctl", "bootstrap", "system", str(plist)])
        return f"Installed launch daemon {LABEL}."
    persist_proxy_environment(config)
    unit = pathlib.Path("/etc/systemd/system/proofos-agent.service")
    unit.write_text(systemd_unit(python, pyz, config), encoding="utf-8")
    _run(["systemctl", "daemon-reload"])
    _run(["systemctl", "enable", "proofos-agent.service"])
    _run(["systemctl", "restart", "proofos-agent.service"])  # restart, not just start: an upgrade must run the new version
    return "Installed and started systemd service proofos-agent."


def uninstall() -> str:
    if sys.platform.startswith("win"):
        subprocess.run(["schtasks", "/End", "/TN", TASK], capture_output=True)
        _run(["schtasks", "/Delete", "/TN", TASK, "/F"])
        return f"Removed scheduled task '{TASK}'."
    if sys.platform == "darwin":
        subprocess.run(["launchctl", "bootout", f"system/{LABEL}"], capture_output=True)
        pathlib.Path(f"/Library/LaunchDaemons/{LABEL}.plist").unlink(missing_ok=True)
        return f"Removed launch daemon {LABEL}."
    subprocess.run(["systemctl", "disable", "--now", "proofos-agent.service"], capture_output=True)
    pathlib.Path("/etc/systemd/system/proofos-agent.service").unlink(missing_ok=True)
    subprocess.run(["systemctl", "daemon-reload"], capture_output=True)
    return "Removed systemd service proofos-agent."
