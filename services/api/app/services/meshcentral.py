"""Remote desktop and file transfer through MeshCentral, one short-lived link per session.

Nobody signs in to MeshCentral from a browser. The API asks MeshCentral (over the private Docker network, as a service
account) for a guest link that opens ONE device, for ONE purpose (screen or files), and expires on its own. Ending the
session in ProofOS removes the link.

One MeshCentral serves the whole install, so it is only offered to the organisations listed in MESHCENTRAL_ORG_IDS:
node ids are linked by hand, and without that list an admin of another workspace could link someone else's computer.
"""
from __future__ import annotations

import base64
import json
import os
import ssl
import time
from urllib.parse import parse_qs, quote, urlsplit

PROTOCOLS = {"kvm": 2, "files": 4}
MINUTES = 30


class MeshError(RuntimeError):
    pass


def _env(name: str) -> str:
    return os.getenv(name, "").strip()


def configured() -> bool:
    return all(_env(k) for k in ("MESHCENTRAL_CONTROL_URL", "MESHCENTRAL_SERVICE_USER", "MESHCENTRAL_SERVICE_PASSWORD", "MESHCENTRAL_PUBLIC_URL"))


def allowed(org_id: int) -> bool:
    return str(org_id) in {p.strip() for p in _env("MESHCENTRAL_ORG_IDS").split(",") if p.strip()}


def _call(command: dict, timeout: float = 10.0) -> dict:
    from websockets.sync.client import connect

    url = _env("MESHCENTRAL_CONTROL_URL")
    auth = ",".join(base64.b64encode(_env(k).encode()).decode() for k in ("MESHCENTRAL_SERVICE_USER", "MESHCENTRAL_SERVICE_PASSWORD"))
    tls = None
    if url.startswith("wss:"):  # MeshCentral's own certificate is self-signed; this hop never leaves the Docker network
        tls = ssl.create_default_context()
        tls.check_hostname, tls.verify_mode = False, ssl.CERT_NONE
    rid = f"proofos-{time.monotonic_ns()}"
    try:
        with connect(url, additional_headers={"x-meshauth": auth}, ssl=tls, open_timeout=timeout, close_timeout=2, max_size=4_000_000) as ws:
            ws.send(json.dumps({**command, "responseid": rid}))
            deadline = time.monotonic() + timeout
            while (left := deadline - time.monotonic()) > 0:
                msg = json.loads(ws.recv(timeout=left))
                if msg.get("action") == "close":
                    raise MeshError("MeshCentral refused the service account")
                if msg.get("responseid") == rid:
                    if msg.get("result") not in (None, "OK", "ok"):
                        raise MeshError(str(msg["result"])[:200])
                    return msg
    except MeshError:
        raise
    except Exception as exc:  # noqa: BLE001 - network, TLS and timeout problems all mean the same to the caller
        raise MeshError(f"MeshCentral is not answering ({type(exc).__name__})") from exc
    raise MeshError("MeshCentral did not answer in time")


def create_link(node_id: str, kind: str, guest: str, seconds: int = MINUTES * 60) -> tuple[str, str]:
    """Return (public url, share id) for a link to one device that expires after `seconds`."""
    now = int(time.time())
    reply = _call({"action": "createDeviceShareLink", "nodeid": node_id, "guestname": guest[:120], "p": PROTOCOLS[kind],
                   "consent": 0, "start": now, "end": now + seconds, "viewOnly": False})
    cookie = parse_qs(urlsplit(str(reply.get("url") or "")).query).get("c", [""])[0]
    share_id = str(reply.get("publicid") or "")
    if not cookie or not share_id:
        raise MeshError("MeshCentral did not return a session link")
    return f"{_env('MESHCENTRAL_PUBLIC_URL').rstrip('/')}/sharing?c={quote(cookie, safe='')}", share_id


def revoke_link(node_id: str, share_id: str) -> None:
    _call({"action": "removeDeviceShare", "nodeid": node_id, "publicid": share_id})
