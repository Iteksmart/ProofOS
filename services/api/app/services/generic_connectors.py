"""Connect any other tool: a remote MCP server, or any REST API that takes a key.

Credentials are stored vault-encrypted per workspace like every other connector and are never
returned to the browser. Because ProofOS's server makes these calls, addresses must be HTTPS and
may not point at private, loopback or link-local networks (so a tenant cannot use ProofOS to reach
machines inside the hosting network). Self-hosted installs that need internal tools set
PROOFOS_ALLOW_PRIVATE_CONNECTORS=1.
"""
from __future__ import annotations

import ipaddress
import json
import os
import socket
from urllib.parse import urlsplit

import httpx

HEADER_OK = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-")


def check_url(url: str) -> str:
    """Return the URL if it is an allowed target, else raise ValueError with a plain reason."""
    parts = urlsplit((url or "").strip())
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError("the address must start with https://")
    if os.getenv("PROOFOS_ALLOW_PRIVATE_CONNECTORS", "").lower() in {"1", "true", "yes"}:
        return url.strip()
    try:
        infos = socket.getaddrinfo(parts.hostname, parts.port or 443, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise ValueError(f"cannot resolve {parts.hostname}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            raise ValueError(f"{parts.hostname} points to a private or internal address, which is not allowed")
    return url.strip()


def check_header(name: str) -> str:
    name = (name or "Authorization").strip()
    if not name or len(name) > 60 or set(name) - HEADER_OK:
        raise ValueError("the header name may contain only letters, digits and dashes")
    return name


def _headers(config: dict, secret: dict) -> dict:
    token = str(secret.get("token") or secret.get("api_key") or "")
    if not token:
        return {}
    scheme = str(config.get("auth_scheme", "Bearer")).strip()
    scheme = "" if scheme.lower() == "none" else scheme  # "none": send the key as-is (X-Api-Key style)
    return {check_header(config.get("auth_header", "Authorization")): f"{scheme} {token}".strip() if scheme else token}


def _rpc_body(response: httpx.Response) -> dict:
    """MCP Streamable HTTP answers with JSON or with a server-sent event stream."""
    if "text/event-stream" in response.headers.get("content-type", ""):
        for line in response.text.splitlines():
            if line.startswith("data:"):
                return json.loads(line[5:].strip())
        raise ValueError("the MCP server sent an empty event stream")
    return response.json()


def test_mcp(config: dict, secret: dict, transport: httpx.BaseTransport | None = None) -> str:
    url = check_url(config["url"])
    headers = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json", **_headers(config, secret)}
    with httpx.Client(timeout=20, transport=transport, follow_redirects=False) as client:
        init = client.post(url, headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "ProofOS", "version": "1.0"}}})
        if init.status_code in (401, 403):
            raise RuntimeError("the MCP server refused the credentials")
        init.raise_for_status()
        info = _rpc_body(init).get("result", {}).get("serverInfo", {})
        session = init.headers.get("mcp-session-id")
        if session:
            headers["Mcp-Session-Id"] = session
        client.post(url, headers=headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
        tools = client.post(url, headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tools.raise_for_status()
        names = [t.get("name", "") for t in _rpc_body(tools).get("result", {}).get("tools", [])]
    server = f"{info.get('name', 'MCP server')} {info.get('version', '')}".strip()
    shown = ", ".join(names[:8]) + (f" and {len(names) - 8} more" if len(names) > 8 else "")
    return f"Connected to {server}: {len(names)} tool{'s' if len(names) != 1 else ''}" + (f" ({shown})." if names else ".")


def test_http(config: dict, secret: dict, transport: httpx.BaseTransport | None = None) -> str:
    base = check_url(config["base_url"]).rstrip("/")
    path = str(config.get("test_path") or "/")
    if not path.startswith("/") or "://" in path:
        raise ValueError("the test path must start with /")
    with httpx.Client(timeout=20, transport=transport, follow_redirects=False) as client:
        r = client.get(base + path, headers={"Accept": "application/json", **_headers(config, secret)})
    if r.status_code in (401, 403):
        raise RuntimeError(f"the API refused the key (HTTP {r.status_code})")
    if r.status_code >= 400:
        raise RuntimeError(f"the API answered HTTP {r.status_code}")
    return f"Connected: {base}{path} answered HTTP {r.status_code}."
