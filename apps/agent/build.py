"""Build proofos-agent.pyz reproducibly and publish it to the API's download folder.

  python build.py            # build dist/proofos-agent.pyz and copy it to the API
  python build.py --check    # fail if the published build differs from the source
  python build.py --binary   # also build a standalone executable with PyInstaller

The archive is byte-for-byte reproducible on any system (sorted entries, fixed timestamps, no compression: zlib
versions pack the same input differently), so anyone can rebuild it from source and compare the SHA-256 the server signs.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import io
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
PACKAGE = HERE / "proofos_agent"
DIST = HERE / "dist" / "proofos-agent.pyz"
PUBLISHED = HERE.parent.parent / "services" / "api" / "app" / "agent_dist" / "proofos-agent.pyz"
SHEBANG = b"#!/usr/bin/env python3\n"
EPOCH = (2026, 1, 1, 0, 0, 0)


def build() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_STORED) as zf:
        files = sorted(p for p in PACKAGE.rglob("*.py") if "__pycache__" not in p.parts)
        entries = [("__main__.py", b"from proofos_agent.cli import main\nmain()\n")]
        entries += [(p.relative_to(HERE).as_posix(), p.read_bytes().replace(b"\r\n", b"\n")) for p in files]
        for name, data in entries:
            info = zipfile.ZipInfo(name, date_time=EPOCH)
            info.compress_type = zipfile.ZIP_STORED
            info.create_system = 3  # otherwise Windows and Linux builds differ
            info.external_attr = 0o644 << 16
            zf.writestr(info, data)
    return SHEBANG + buffer.getvalue()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--binary", action="store_true")
    ap.add_argument("--publish-binary", action="store_true", help="build the one-file agent and let this server offer it to one-file agents")
    args = ap.parse_args()
    data = build()
    digest = hashlib.sha256(data).hexdigest()
    if args.check:
        published = PUBLISHED.read_bytes() if PUBLISHED.exists() else b""
        if published != data:
            raise SystemExit(f"published agent is stale; run python apps/agent/build.py (source sha256 {digest})")
        print(f"published agent matches source ({digest})")
        return
    for target in (DIST, PUBLISHED):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    print(f"built {DIST} and {PUBLISHED}\nsha256 {digest}  size {len(data)}")
    if args.binary or args.publish_binary:
        program = build_binary()
        if args.publish_binary:
            shutil.copy2(program, PUBLISHED.with_name("proofos-agent.exe"))
            version = next(ln.split("=")[1].strip().strip("\"'") for ln in (PACKAGE / "__init__.py").read_text().splitlines() if ln.startswith("__version__"))
            PUBLISHED.with_name("proofos-agent.exe.version").write_text(version, encoding="utf-8")
            print(f"published the one-file agent {version}; rebuild the api container to serve it")


def sign_binary(program: pathlib.Path) -> bool:
    """Authenticode-sign the Windows program when a certificate is configured.

    Set PROOFOS_SIGN_THUMBPRINT to the SHA-1 thumbprint of a code-signing certificate in the
    Windows certificate store (hardware tokens and cloud signing services appear there too).
    PROOFOS_SIGN_TIMESTAMP_URL and PROOFOS_SIGNTOOL override the defaults.
    """
    thumbprint = os.environ.get("PROOFOS_SIGN_THUMBPRINT", "").replace(" ", "")
    if not thumbprint:
        print("note: PROOFOS_SIGN_THUMBPRINT is not set, so this build is unsigned")
        return False
    tool = os.environ.get("PROOFOS_SIGNTOOL") or shutil.which("signtool")
    if not tool:
        raise SystemExit("signtool was not found; install the Windows SDK or set PROOFOS_SIGNTOOL")
    stamp = os.environ.get("PROOFOS_SIGN_TIMESTAMP_URL", "http://timestamp.digicert.com")
    subprocess.run([tool, "sign", "/sha1", thumbprint, "/fd", "SHA256", "/tr", stamp, "/td", "SHA256", str(program)], check=True)
    subprocess.run([tool, "verify", "/pa", str(program)], check=True)
    print(f"signed and verified {program.name}")
    return True


def build_binary() -> pathlib.Path:
    """One file that needs no Python on the endpoint. Unsigned, and it does not update itself."""
    missing = [m for m in ("PyInstaller", "httpx", "psutil", "websockets", "cryptography") if importlib.util.find_spec(m) is None]
    if missing:
        raise SystemExit("install first: python -m pip install " + " ".join(missing))
    ssh = ["--hidden-import", "paramiko"] if importlib.util.find_spec("paramiko") else []
    if not ssh:
        print("note: paramiko is not installed here, so this build cannot back up switch configs")
    with tempfile.TemporaryDirectory() as work:
        entry = pathlib.Path(work) / "proofos_agent_exe.py"
        entry.write_text("from proofos_agent.cli import main\nmain()\n", encoding="utf-8")
        subprocess.run([sys.executable, "-m", "PyInstaller", "--onefile", "--noconfirm", "--clean", "--name", "proofos-agent",
                        "--distpath", str(HERE / "dist"), "--workpath", work, "--specpath", work, "--paths", str(HERE),
                        "--collect-submodules", "proofos_agent", *ssh, str(entry)], check=True, cwd=work)
    target = HERE / "dist" / ("proofos-agent.exe" if sys.platform.startswith("win") else "proofos-agent")
    sign_binary(target)
    print(f"built {target}\nsha256 {hashlib.sha256(target.read_bytes()).hexdigest()}")
    return target

if __name__ == "__main__":
    sys.exit(main())
