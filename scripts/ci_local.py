"""Run ProofOS's CI gates locally (used while GitHub Actions is unavailable).

  python scripts/ci_local.py            # all gates except end-to-end
  python scripts/ci_local.py --e2e      # include Playwright end-to-end tests
  python scripts/ci_local.py --only api,agent

Writes a JSON report to scripts/ci-reports/<timestamp>.json so each run is evidence.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

ROOT = pathlib.Path(__file__).resolve().parent.parent
PY = sys.executable
NPM = shutil.which("npm") or "npm"
NPX = shutil.which("npx") or "npx"

SECRET_PATTERNS = [
    ("private key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("aws access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("github token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("slack token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}\b")),
    ("openai/anthropic key", re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_-]{32,}\b")),
    ("assigned secret", re.compile(r"""(?i)[a-z0-9_]*(password|passwd|secret|token|api[_-]?key)["']?\s*[:=]\s*["'][^"'\s$]{12,}["']""")),
]
SECRET_ALLOW = re.compile(r"ci-only-|e2e-secret-|0123456789abcdef0123456789abcdef|DemoPassword123|example|placeholder|changeme-in-dev|your-|<[^>]+>", re.I)
SECRET_SKIP = re.compile(r"(^|/)(tests?|e2e)/|\.md$|\.lock$|package-lock\.json$|\.pyz$|\.png$|\.jpg$|\.pdf$|\.gitleaks\.toml$")


def secret_scan() -> tuple[bool, str]:
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    hits = []
    for name in files:
        if SECRET_SKIP.search(name):
            continue
        path = ROOT / name
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for label, pattern in SECRET_PATTERNS:
                if pattern.search(line) and not SECRET_ALLOW.search(line):
                    hits.append(f"{name}:{lineno}: {label}")
    return not hits, "\n".join(hits) or f"{len(files)} tracked files scanned, no secrets found"


def run(argv, cwd, env=None, timeout=1800) -> tuple[bool, str]:
    result = subprocess.run(argv, cwd=cwd, env={**os.environ, **(env or {})}, capture_output=True, text=True,
                            timeout=timeout, shell=sys.platform.startswith("win") and argv[0] in (NPM, NPX))
    tail = (result.stdout + result.stderr).strip().splitlines()[-6:]
    return result.returncode == 0, "\n".join(tail)


def migration_check() -> tuple[bool, str]:
    with tempfile.TemporaryDirectory() as tmp:
        env = {"DATABASE_URL": f"sqlite:///{pathlib.Path(tmp, 'm.db').as_posix()}"}
        api = ROOT / "services" / "api"
        for argv in ([PY, "-m", "alembic", "upgrade", "head"], [PY, "-m", "alembic", "check"],
                     [PY, "-m", "alembic", "downgrade", "-1"], [PY, "-m", "alembic", "upgrade", "head"]):
            ok, out = run(argv, api, env)
            if not ok:
                return False, out
    return True, "upgrade, check, downgrade and re-upgrade passed"


API_PARTS = 4
PG_PARTS = 6


def _split(count: int) -> list[list[str]]:
    """Every API test file in exactly one part. Largest first, dealt back and forth, so the parts take about as long."""
    api = ROOT / "services" / "api"
    parts: list[list[str]] = [[] for _ in range(count)]
    for i, f in enumerate(sorted((api / "tests").rglob("test_*.py"), key=lambda f: -f.stat().st_size)):
        lap, pos = divmod(i, count)
        parts[pos if lap % 2 == 0 else count - 1 - pos].append(f.relative_to(api).as_posix())
    return parts


def postgres_tests() -> tuple[bool, str]:
    """The same API tests on PostgreSQL, the production database, where the row rules between workspaces apply.
    Needs Docker; the database lives in memory and is thrown away."""
    api, name, parts = ROOT / "services" / "api", f"proofos-ci-pg-{os.getpid()}", _split(PG_PARTS)

    def docker(*argv: str) -> str:
        return subprocess.run(["docker", *argv], capture_output=True, text=True, check=True).stdout.strip()

    docker("run", "-d", "--rm", "--name", name, "--tmpfs", "/var/lib/postgresql/data", "-e", "POSTGRES_HOST_AUTH_METHOD=trust", "-p", "127.0.0.1::5432",
           "postgres:15-alpine", "-c", "fsync=off", "-c", "synchronous_commit=off", "-c", "full_page_writes=off", "-c", "max_connections=300")
    try:
        port = docker("port", name, "5432/tcp").splitlines()[0].rsplit(":", 1)[1]
        for _ in range(60):  # over TCP: the image first starts on its socket only
            if subprocess.run(["docker", "exec", name, "pg_isready", "-h", "127.0.0.1", "-q"], capture_output=True).returncode == 0:
                break
            time.sleep(1)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            def one(n: int) -> tuple[bool, str]:
                docker("exec", name, "createdb", "-U", "postgres", f"part{n}")
                here = pathlib.Path(tmp, str(n))
                here.mkdir()
                env = {"DATABASE_URL": f"postgresql+psycopg://postgres@127.0.0.1:{port}/part{n}", "PYTEST_DEBUG_TEMPROOT": str(here)}
                return run([PY, "-m", "pytest", "-q", "-p", "no:warnings", "-p", "no:cacheprovider", "--tb=short", *parts[n]], api, env)

            with ThreadPoolExecutor(PG_PARTS) as pool:
                results = list(pool.map(one, range(PG_PARTS)))
    finally:
        subprocess.run(["docker", "stop", "-t", "1", name], capture_output=True)
    bad = [out for ok, out in results if not ok]
    if bad:
        return False, "\n".join(bad)
    return True, f"{sum(int(m[1]) for _, o in results if (m := re.search(r'(\d+) passed', o)))} passed on PostgreSQL"


def api_tests() -> tuple[bool, str]:
    """The API tests in parts that run side by side, each with its own database, temp folder and coverage file.
    Coverage is judged on all parts together."""
    api, parts = ROOT / "services" / "api", _split(API_PARTS)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        def one(n: int) -> tuple[bool, str]:
            here = pathlib.Path(tmp, str(n))
            here.mkdir()
            env = {"DATABASE_URL": f"sqlite:///{(here / 'test.db').as_posix()}", "COVERAGE_FILE": str(pathlib.Path(tmp, f".coverage.{n}")),
                   "PYTEST_DEBUG_TEMPROOT": str(here)}
            return run([PY, "-m", "pytest", "-q", "-p", "no:warnings", "-p", "no:cacheprovider", "--tb=short", "--cov=app", "--cov-report=", *parts[n]], api, env)

        with ThreadPoolExecutor(API_PARTS) as pool:
            results = list(pool.map(one, range(API_PARTS)))
        bad = [out for ok, out in results if not ok]
        if bad:
            return False, "\n".join(bad)
        env = {"COVERAGE_FILE": str(pathlib.Path(tmp, ".coverage"))}
        ok, out = run([PY, "-m", "coverage", "combine", tmp], api, env)
        if ok:
            ok, out = run([PY, "-m", "coverage", "report", "--fail-under=70", "--format=total"], api, env)
        passed = sum(int(m[1]) for _, o in results if (m := re.search(r"(\d+) passed", o)))
        skipped = sum(int(m[1]) for _, o in results if (m := re.search(r"(\d+) skipped", o)))
        return ok, f"{passed} passed, {skipped} skipped in {sum(map(len, parts))} files; coverage {out.splitlines()[-1] if out else '?'}%"


def _all(results) -> tuple[bool, str]:
    """Run several checks; pass only if every one passes."""
    results = list(results)
    return all(ok for ok, _ in results), " | ".join(detail.splitlines()[-1] if detail else "" for _, detail in results)


# Known flaws accepted for now, each with the reason. Remove an entry as soon as a fixed version exists.
# CVE-2026-137940 (pillow 13.0.0, newest, no fix on 24 Dec 2026): a crash in ImageMath on a crafted TIFF. Pillow is only
# here because reportlab needs it; ProofOS opens no images and never calls ImageMath.
ACCEPTED = ["--ignore-vuln", "CVE-2026-137940"]

GATES = {
    "secrets": secret_scan,
    "migrations": migration_check,
    "api": api_tests,
    "postgres": postgres_tests,  # needs Docker
    "proof": lambda: run([PY, "-m", "pytest", "-q", "-p", "no:warnings"], ROOT / "services" / "proof"),
    "mcp": lambda: run([PY, "-m", "pytest", "packages/mcp/tests", "-q", "-p", "no:warnings"], ROOT),
    "agent": lambda: run([PY, "-m", "pytest", "apps/agent/tests", "-q", "-p", "no:warnings", "-p", "no:cacheprovider"], ROOT),
    "agent-build": lambda: run([PY, "apps/agent/build.py", "--check"], ROOT),
    "web-build": lambda: run([NPM, "run", "build", "--workspace", "@proofos/web"], ROOT),
    "web-unit": lambda: run([NPM, "test", "--workspace", "@proofos/web"], ROOT),
    # Lock files are exact pins (Linux container builds), so they are checked as listed, without installing.
    "pip-audit-locks": lambda: _all(run([PY, "-m", "pip_audit", "--no-deps", "--disable-pip", *ACCEPTED, "-r", lock], ROOT)
                                    for lock in ("services/api/requirements.lock", "services/proof/requirements.lock")),
    "pip-audit": lambda: run([PY, "-m", "pip_audit", *ACCEPTED, "-r", "services/api/requirements.txt", "-r", "apps/agent/requirements.txt",
                              "-r", "services/proof/requirements.txt", "-r", "packages/mcp/requirements.txt"], ROOT),
    "npm-audit": lambda: run([NPM, "audit", "--omit=dev"], ROOT),
    "sbom": lambda: run([PY, "scripts/sbom.py", "--check"], ROOT),
    "web-routes": lambda: run([PY, "scripts/web_routes_check.py"], ROOT),  # needs Docker
    "e2e": lambda: run([NPX, "playwright", "test"], ROOT / "apps" / "web", timeout=3600),
}
DEFAULT = [g for g in GATES if g != "e2e"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--e2e", action="store_true")
    ap.add_argument("--only", default="")
    args = ap.parse_args()
    gates = args.only.split(",") if args.only else DEFAULT + (["e2e"] if args.e2e else [])
    commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    dirty = bool(subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout.strip())
    report = {"commit": commit, "dirty_tree": dirty, "started": dt.datetime.now(dt.timezone.utc).isoformat(), "gates": {}}
    failed = []
    for name in gates:
        start = time.monotonic()
        try:
            ok, detail = GATES[name]()
        except Exception as exc:  # noqa: BLE001 - a crashed gate is a failed gate
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        seconds = round(time.monotonic() - start, 1)
        report["gates"][name] = {"passed": ok, "seconds": seconds, "detail": detail[-2000:]}
        print(f"{'PASS' if ok else 'FAIL'}  {name:12} {seconds:7.1f}s  {detail.splitlines()[-1] if detail else ''}"[:160])
        if not ok:
            failed.append(name)
    report["passed"] = not failed
    out = ROOT / "scripts" / "ci-reports" / f"{dt.datetime.now().strftime('%Y%m%d-%H%M%S')}-{commit}{'-' + gates[0] if args.only else ''}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\n{'ALL GATES PASSED' if not failed else 'FAILED: ' + ', '.join(failed)}  ->  {out.relative_to(ROOT)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
