"""Import virtual machines from AWS, Azure and Google Cloud as ProofOS endpoints.

Read-only: ProofOS lists instances and never changes cloud resources. Credentials are the
customer's own read-only keys, vault-encrypted at rest. Every call uses plain HTTPS
(SigV4 for AWS, OAuth client credentials for Azure, a signed service-account JWT for GCP),
so no cloud SDKs are needed.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import hmac
import json
import secrets
import time
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from app.models.models import Device


@dataclass
class Instance:
    cloud_id: str
    name: str
    os: str
    ip: str
    region: str
    running: bool


# ----------------------------------------------------------------------------- AWS (EC2, SigV4)

def _sigv4_headers(method: str, host: str, region: str, service: str, body: str, key_id: str, secret: str,
                   session_token: str = "", now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc)
    amz_date, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    payload_hash = hashlib.sha256(body.encode()).hexdigest()
    headers = {"content-type": "application/x-www-form-urlencoded; charset=utf-8", "host": host, "x-amz-date": amz_date}
    if session_token:
        headers["x-amz-security-token"] = session_token
    signed = ";".join(sorted(headers))
    canonical = "\n".join([method, "/", "", "".join(f"{k}:{headers[k]}\n" for k in sorted(headers)), signed, payload_hash])
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", amz_date, scope, hashlib.sha256(canonical.encode()).hexdigest()])

    def h(key: bytes, msg: str) -> bytes:
        return hmac.new(key, msg.encode(), hashlib.sha256).digest()

    k = h(h(h(h(f"AWS4{secret}".encode(), day), region), service), "aws4_request")
    signature = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    headers["authorization"] = f"AWS4-HMAC-SHA256 Credential={key_id}/{scope}, SignedHeaders={signed}, Signature={signature}"
    return headers


def aws_instances(cfg: dict, secret: dict, transport=None) -> list[Instance]:
    out: list[Instance] = []
    ns = {"e": "http://ec2.amazonaws.com/doc/2016-11-15/"}
    with httpx.Client(timeout=30, transport=transport) as c:
        for region in cfg.get("regions") or ["us-east-1"]:
            host = f"ec2.{region}.amazonaws.com"
            token = ""
            while True:
                params = {"Action": "DescribeInstances", "Version": "2016-11-15", "MaxResults": "500"}
                if token:
                    params["NextToken"] = token
                body = urllib.parse.urlencode(params)
                headers = _sigv4_headers("POST", host, region, "ec2", body, secret["access_key_id"], secret["secret_access_key"],
                                         secret.get("session_token", ""))
                r = c.post(f"https://{host}/", content=body, headers=headers)
                if r.status_code in (401, 403):
                    raise RuntimeError(f"AWS refused the request in {region}: check the key has ec2:DescribeInstances.")
                r.raise_for_status()
                root = ET.fromstring(r.text)
                for inst in root.iterfind(".//e:instancesSet/e:item", ns):
                    tags = {t.findtext("e:key", "", ns): t.findtext("e:value", "", ns) for t in inst.iterfind("e:tagSet/e:item", ns)}
                    platform = inst.findtext("e:platformDetails", "", ns) or inst.findtext("e:platform", "", ns) or "Linux/UNIX"
                    out.append(Instance(cloud_id=inst.findtext("e:instanceId", "", ns), name=tags.get("Name") or inst.findtext("e:instanceId", "", ns),
                                        os=platform, ip=inst.findtext("e:privateIpAddress", "", ns), region=region,
                                        running=inst.findtext("e:instanceState/e:name", "", ns) == "running"))
                token = root.findtext("e:nextToken", "", ns)
                if not token:
                    break
    return out


# ----------------------------------------------------------------------------- Azure (ARM)

def azure_instances(cfg: dict, secret: dict, transport=None) -> list[Instance]:
    with httpx.Client(timeout=30, transport=transport) as c:
        tok = c.post(f"https://login.microsoftonline.com/{cfg['tenant_id']}/oauth2/v2.0/token",
                     data={"grant_type": "client_credentials", "client_id": cfg["client_id"], "client_secret": secret["client_secret"],
                           "scope": "https://management.azure.com/.default"})
        if tok.status_code != 200:
            raise RuntimeError("Azure rejected the app credentials: check tenant, client id and secret.")
        headers = {"Authorization": f"Bearer {tok.json()['access_token']}"}
        url = (f"https://management.azure.com/subscriptions/{cfg['subscription_id']}/providers/Microsoft.Compute/virtualMachines"
               "?api-version=2024-07-01&statusOnly=true")
        out: list[Instance] = []
        while url:
            r = c.get(url, headers=headers)
            if r.status_code == 403:
                raise RuntimeError("The Azure app needs the Reader role on the subscription.")
            r.raise_for_status()
            data = r.json()
            for vm in data.get("value", []):
                props = vm.get("properties", {})
                statuses = [s.get("code", "") for s in (props.get("instanceView") or {}).get("statuses", [])]
                os_type = ((props.get("storageProfile") or {}).get("osDisk") or {}).get("osType", "")
                os_name = (props.get("instanceView") or {}).get("osName") or os_type
                out.append(Instance(cloud_id=vm["id"], name=vm.get("name", ""), os=os_name or "Unknown", ip="",
                                    region=vm.get("location", ""), running="PowerState/running" in statuses))
            url = data.get("nextLink", "")
    return out


# ----------------------------------------------------------------------------- Google Cloud (Compute)

def _gcp_token(key: dict, client: httpx.Client) -> str:
    now = int(time.time())
    enc = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")  # noqa: E731
    header = enc(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claims = enc(json.dumps({"iss": key["client_email"], "scope": "https://www.googleapis.com/auth/compute.readonly",
                             "aud": "https://oauth2.googleapis.com/token", "iat": now, "exp": now + 3600}).encode())
    private = serialization.load_pem_private_key(key["private_key"].encode(), password=None)
    signature = enc(private.sign(f"{header}.{claims}".encode(), padding.PKCS1v15(), hashes.SHA256()))
    r = client.post("https://oauth2.googleapis.com/token",
                    data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer", "assertion": f"{header}.{claims}.{signature}"})
    if r.status_code != 200:
        raise RuntimeError("Google rejected the service account key.")
    return r.json()["access_token"]


def gcp_instances(cfg: dict, secret: dict, transport=None) -> list[Instance]:
    key = json.loads(secret["service_account_json"])
    project = cfg.get("project_id") or key.get("project_id")
    with httpx.Client(timeout=30, transport=transport) as c:
        headers = {"Authorization": f"Bearer {_gcp_token(key, c)}"}
        out: list[Instance] = []
        page = ""
        while True:
            params = {"maxResults": "500", **({"pageToken": page} if page else {})}
            r = c.get(f"https://compute.googleapis.com/compute/v1/projects/{project}/aggregated/instances", headers=headers, params=params)
            if r.status_code == 403:
                raise RuntimeError("The service account needs the Compute Viewer role on the project.")
            r.raise_for_status()
            data = r.json()
            for scope in (data.get("items") or {}).values():
                for vm in scope.get("instances", []):
                    lic = ((vm.get("disks") or [{}])[0].get("licenses") or [""])[0].rsplit("/", 1)[-1]
                    nic = (vm.get("networkInterfaces") or [{}])[0]
                    out.append(Instance(cloud_id=str(vm["id"]), name=vm.get("name", ""), os=lic.replace("-", " ") or "Unknown",
                                        ip=nic.get("networkIP", ""), region=vm.get("zone", "").rsplit("/", 1)[-1],
                                        running=vm.get("status") == "RUNNING"))
            page = data.get("nextPageToken", "")
            if not page:
                break
    return out


LISTERS = {"aws": aws_instances, "azure": azure_instances, "gcp": gcp_instances}


def sync(db, org_id: int, provider: str, instances: list[Instance]) -> dict:
    """Create or update one endpoint per instance. Respects the plan's endpoint limit."""
    from fastapi import HTTPException

    from app.services.plans import require_endpoint_capacity

    existing = {d.cloud_id: d for d in db.query(Device).filter(Device.org_id == org_id, Device.cloud_provider == provider).all()}
    created = updated = skipped = 0
    for inst in instances:
        dev = existing.get(inst.cloud_id)
        status = "online" if inst.running else "offline"
        if dev is None:
            try:
                require_endpoint_capacity(db, org_id)
            except HTTPException:
                skipped += 1
                continue
            dev = Device(org_id=org_id, hostname=inst.name[:255] or inst.cloud_id[:255], os=inst.os[:100], ip=inst.ip[:50],
                         device_type="server", status=status, cloud_provider=provider, cloud_id=inst.cloud_id[:300],
                         cloud_region=inst.region[:80], secret_hash=hashlib.sha256(secrets.token_bytes(32)).hexdigest())
            db.add(dev)
            db.flush()
            created += 1
        else:
            dev.status, dev.cloud_region = status, inst.region[:80]
            dev.ip = inst.ip[:50] or dev.ip
            if not dev.agent_version:  # an installed agent reports a more accurate OS
                dev.os = inst.os[:100] or dev.os
            updated += 1
    seen = {i.cloud_id for i in instances}
    missing = [d.hostname for cid, d in existing.items() if cid not in seen]
    return {"found": len(instances), "created": created, "updated": updated, "skipped_over_limit": skipped,
            "missing_from_cloud": missing[:50], "running": sum(i.running for i in instances)}
