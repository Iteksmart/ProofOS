"""Check which addresses the web server answers, using the real image and a stand-in for the API. Needs Docker.

  python scripts/web_routes_check.py
"""
from __future__ import annotations

import http.client
import pathlib
import subprocess
import sys
import time
import uuid

ROOT = pathlib.Path(__file__).resolve().parent.parent
API_CONF = 'server { listen 8000; location / { default_type application/json; return 200 \'{"from":"api"}\'; } }'
API, APP, PAGE404, JSON404 = '{"from":"api"}', '<div id="root">', "Page not found", '{"detail":"Not Found"}'

# address, status, text in the body (or the redirect's target)
EXPECTED = [
    ("/health", 200, API), ("/ready", 200, API), ("/v1/tickets", 200, API), ("/v1/vybe/chat", 200, API), ("/v1/agent/ws", 200, API),
    ("/v1/portal/help", 200, API),
    ("/app", 200, APP), ("/app?m=alerts", 200, APP), ("/app/alerts", 200, APP), ("/verify/abc123", 200, APP), ("/help", 200, APP),
    ("/report", 200, APP), ("/portal", 200, APP),
    ("/", 200, "ProofOS"), ("/family", 200, "ProofOS Home"), ("/value.html", 200, "<html"), ("/vybe-check", 200, "<html"),
    ("/manifest.webmanifest", 200, "start_url"), ("/sw.js", 200, "ProofOS"), ("/install.ps1", 200, "Server"), ("/install.sh", 200, "SERVER"),
    ("/.well-known/security.txt", 200, "Contact: mailto:"),
    ("/security.txt", 301, "/.well-known/security.txt"), ("/privacy", 301, "/privacy.html"), ("/home", 301, "/family"), ("/family/", 301, "/family"),
    ("/metrics", 404, JSON404), ("/api/v1/auth/me", 404, JSON404), ("/api", 404, JSON404), ("/v2/tickets", 404, JSON404), ("/v1", 404, JSON404),
    ("/openapi.json", 404, JSON404), ("/graphql", 404, JSON404),
    ("/no-such-page", 404, PAGE404), ("/apple", 404, PAGE404), ("/wp-login.php", 404, PAGE404), ("/assets/old-build.js", 404, PAGE404),
    ("/.env", 404, PAGE404),
]
TYPES = {"/.well-known/security.txt": "text/plain; charset=utf-8", "/metrics": "application/json", "/no-such-page": "text/html"}


def docker(*args: str) -> str:
    done = subprocess.run(["docker", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode:
        raise SystemExit(f"docker {args[0]} failed:\n{(done.stdout + done.stderr)[-2000:]}")
    return done.stdout.strip()


def ask(port: int, path: str, method: str = "GET") -> tuple[int, dict, str]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request(method, path)
    answer = connection.getresponse()
    return answer.status, {k.lower(): v for k, v in answer.getheaders()}, answer.read().decode("utf-8", "replace")


def main() -> int:
    tag = f"proofos-web-routes-{uuid.uuid4().hex[:8]}"
    docker("build", "-q", "-f", "apps/web/Dockerfile", "-t", tag, ".")
    problems = []
    try:
        docker("network", "create", tag)
        docker("run", "-d", "--name", f"{tag}-api", "--network", tag, "--network-alias", "api", "--entrypoint", "sh", tag, "-c",
               f"printf '%s' '{API_CONF.replace(chr(39), chr(39) + chr(92) + chr(39) + chr(39))}' > /tmp/api.conf; "
               "printf 'pid /tmp/n.pid; events {} http { include /tmp/api.conf; }' > /tmp/n.conf; exec nginx -c /tmp/n.conf -g 'daemon off;'")
        docker("run", "-d", "--name", f"{tag}-web", "--network", tag, "-p", "127.0.0.1::80", tag)
        port = int(docker("port", f"{tag}-web", "80").splitlines()[0].rpartition(":")[2])
        for _ in range(40):
            try:
                if ask(port, "/health")[0] == 200:
                    break
            except OSError:
                pass
            time.sleep(0.5)
        for path, status, text in EXPECTED:
            got, headers, body = ask(port, path)
            where = headers.get("location", "") if status == 301 else body
            if got != status or text not in where:
                problems.append(f"{path}: expected {status} with {text!r}, got {got} {headers.get('location') or body[:80]!r}")
            if not headers.get("content-type", "").startswith(TYPES.get(path, "")):
                problems.append(f"{path}: content type is {headers.get('content-type')}")
            if got != 301 and text != API and "x-frame-options" not in headers:
                problems.append(f"{path}: security headers are missing")
        if ask(port, "/api/v1/login", "POST")[0] != 404:
            problems.append("POST to an unknown API address should be 404")
    finally:
        subprocess.run(["docker", "rm", "-f", f"{tag}-web", f"{tag}-api"], capture_output=True)
        subprocess.run(["docker", "network", "rm", tag], capture_output=True)
        subprocess.run(["docker", "rmi", tag], capture_output=True)
    print("\n".join(problems) or f"{len(EXPECTED)} addresses answered as expected")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
