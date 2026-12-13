"""Microsoft 365 backup source: copies each user's OneDrive files, and optionally mail and SharePoint libraries, into a local staging folder.

The agent then backs that folder up with restic like any other folder, so encryption, retention, restore tests and
alerts all work the same. Data goes from Microsoft to this machine to the customer's own repository; it never passes
through the ProofOS server. Only read permission is used and nothing is changed in Microsoft 365. Mail is saved as
one .eml file per message, in folders that mirror the mailbox.
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import re
import time

import httpx

LOGIN = "https://login.microsoftonline.com"
GRAPH = "https://graph.microsoft.com/v1.0"
MAX_FILE = 5 * 1024 ** 3
MAX_TOTAL = 200 * 1024 ** 3
FIELDS = "id,name,size,file,folder,eTag,@microsoft.graph.downloadUrl"
UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class M365Error(Exception):
    pass


def safe_name(name: str) -> str:
    """One path segment that cannot climb out of the staging folder or use a reserved name."""
    s = UNSAFE.sub("_", name or "").strip(" .")[:150]
    return s if s and s not in (".", "..") else "_"


def _request(client: httpx.Client, method: str, url: str, **kw) -> httpx.Response:
    for attempt in range(4):
        r = client.request(method, url, **kw)
        if r.status_code in (429, 503) and attempt < 3:
            time.sleep(min(float(r.headers.get("Retry-After", "2") or 2), 30))
            continue
        return r
    return r


def token(client: httpx.Client, tenant: str, cid: str, secret: str) -> str:
    r = client.post(f"{LOGIN}/{tenant}/oauth2/v2.0/token", data={
        "client_id": cid, "client_secret": secret, "scope": "https://graph.microsoft.com/.default", "grant_type": "client_credentials"})
    if r.status_code != 200:
        try:
            msg = r.json().get("error_description", "")
        except ValueError:
            msg = ""
        raise M365Error(f"Microsoft sign-in failed: {msg.splitlines()[0][:200] if msg else r.status_code}")
    return r.json()["access_token"]


def _pages(client: httpx.Client, url: str, headers: dict):
    while url:
        r = _request(client, "GET", url, headers=headers)
        if r.status_code == 404:
            return
        if r.status_code != 200:
            raise M365Error(f"Microsoft Graph returned {r.status_code}")
        data = r.json()
        yield from data.get("value", [])
        url = data.get("@odata.nextLink")


def _keep(new: dict, old: dict, seg: str) -> None:
    """A failed copy must not erase the last good copy: keep the old file and its record, or drop the entry."""
    if seg in old:
        new[seg] = old[seg]
    else:
        new.pop(seg, None)


def _mail(client: httpx.Client, auth: dict, user: dict, base: str, staging: pathlib.Path, old: dict, new: dict, stats: dict, total: list[int]) -> None:
    """One mailbox. A message never changes its content, so one that is already saved is not fetched again."""
    hdr = {**auth, "Prefer": 'IdType="ImmutableId"'}  # ids stay the same when a message is moved
    root = f"{GRAPH}/users/{user['id']}"
    stack = [(f"{root}/mailFolders?includeHiddenFolders=false&$top=100", base)]
    while stack:
        url, rel = stack.pop()
        for folder in _pages(client, url, hdr):
            path = f"{rel}/{safe_name(folder.get('displayName', ''))}"
            if folder.get("childFolderCount"):
                stack.append((f"{root}/mailFolders/{folder['id']}/childFolders?$top=100", path))
            for msg in _pages(client, f"{root}/mailFolders/{folder['id']}/messages?$select=id,receivedDateTime&$top=200", hdr):
                stamp = safe_name((msg.get("receivedDateTime") or "undated")[:19].replace(":", ""))
                seg = f"{path}/{stamp}-{hashlib.sha256(msg['id'].encode()).hexdigest()[:20]}.eml"
                dest = staging / seg
                stats["messages"] += 1
                new[seg] = "mail"
                if old.get(seg) == "mail" and dest.exists():
                    continue
                if total[0] > MAX_TOTAL:
                    stats["errors"].append(f"{seg}: skipped (size limit)")
                    _keep(new, old, seg)
                    continue
                try:
                    r = _request(client, "GET", f"{root}/messages/{msg['id']}/$value", headers=hdr)
                    if r.status_code != 200:
                        raise M365Error(f"download returned {r.status_code}")
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    part = dest.with_name(dest.name + ".part")
                    part.write_bytes(r.content)
                    part.replace(dest)
                    total[0] += len(r.content)
                    stats["messages_downloaded"] += 1
                    stats["bytes_downloaded"] += len(r.content)
                except (OSError, httpx.HTTPError, M365Error) as exc:
                    stats["errors"].append(f"{seg}: {str(exc)[:120]}")
                    _keep(new, old, seg)


def _drive(client: httpx.Client, auth: dict, drive: str, base: str, staging: pathlib.Path, old: dict, new: dict, stats: dict, total: list[int]) -> bool:
    """Copy one drive (a user's OneDrive or a SharePoint library). Returns False when it has nothing to list."""
    stack = [(f"{drive}/root/children?$select={FIELDS}&$top=200", base)]
    seen_any = False
    while stack:
        url, rel = stack.pop()
        for it in _pages(client, url, auth):
            seen_any = True
            seg = f"{rel}/{safe_name(it.get('name', ''))}"
            if "folder" in it:
                stack.append((f"{drive}/items/{it['id']}/children?$select={FIELDS}&$top=200", seg))
                continue
            if "file" not in it:
                continue
            size = int(it.get("size") or 0)
            stats["files"] += 1
            sig = f"{it.get('eTag', '')}|{size}"
            dest = staging / seg
            new[seg] = sig
            if old.get(seg) == sig and dest.exists():
                continue
            if size > MAX_FILE or total[0] + size > MAX_TOTAL:
                stats["errors"].append(f"{seg}: skipped (size limit)")
                _keep(new, old, seg)
                continue
            link = it.get("@microsoft.graph.downloadUrl")
            if not link or not link.startswith("https://"):
                stats["errors"].append(f"{seg}: no download link")
                _keep(new, old, seg)
                continue
            try:
                dest.parent.mkdir(parents=True, exist_ok=True)
                part = dest.with_name(dest.name + ".part")
                with client.stream("GET", link) as resp:  # pre-signed link: no bearer token sent
                    if resp.status_code != 200:
                        raise M365Error(f"download returned {resp.status_code}")
                    with open(part, "wb") as f:
                        for chunk in resp.iter_bytes(1 << 20):
                            f.write(chunk)
                part.replace(dest)
                stats["downloaded"] += 1
                stats["bytes_downloaded"] += size
                total[0] += size
            except (OSError, httpx.HTTPError, M365Error) as exc:
                stats["errors"].append(f"{seg}: {str(exc)[:120]}")
                _keep(new, old, seg)
    return seen_any


def _sharepoint(client: httpx.Client, auth: dict, staging: pathlib.Path, old: dict, new: dict, stats: dict, total: list[int]) -> None:
    """Every site's document libraries, under _sharepoint/<site>/<library>. Lists and pages are not files and are not copied."""
    for site in _pages(client, f"{GRAPH}/sites?search=*&$top=200", auth):
        if "-my.sharepoint.com" in (site.get("webUrl") or ""):
            continue  # personal OneDrive sites are already copied per user
        stats["sites"] += 1
        name = safe_name(f"{site.get('displayName') or site.get('name') or 'site'}-{hashlib.sha256(site['id'].encode()).hexdigest()[:8]}")
        for lib in _pages(client, f"{GRAPH}/sites/{site['id']}/drives?$select=id,name", auth):
            _drive(client, auth, f"{GRAPH}/drives/{lib['id']}", f"_sharepoint/{name}/{safe_name(lib.get('name', ''))}", staging, old, new, stats, total)


def sync(m: dict, staging: pathlib.Path, manifest_path: pathlib.Path, transport: httpx.BaseTransport | None = None) -> dict:
    """Bring `staging` in line with the users' OneDrive files. Unchanged files are not downloaded again."""
    staging.mkdir(parents=True, exist_ok=True)
    try:
        old = json.loads(manifest_path.read_text("utf-8"))
    except (OSError, ValueError):
        old = {}
    new: dict[str, str] = {}
    stats = {"users": 0, "no_onedrive": 0, "files": 0, "downloaded": 0, "messages": 0, "messages_downloaded": 0, "sites": 0, "bytes_downloaded": 0, "errors": []}
    total = [0]
    with httpx.Client(transport=transport, timeout=httpx.Timeout(60.0, read=300.0), follow_redirects=False) as client:
        tok = token(client, m["tenant_id"], m["client_id"], m["client_secret"])
        auth = {"Authorization": f"Bearer {tok}"}
        wanted = {u.lower() for u in m.get("users") or []}
        users = [u for u in _pages(client, f"{GRAPH}/users?$select=id,userPrincipalName&$top=500", auth)
                 if not wanted or (u.get("userPrincipalName") or "").lower() in wanted]
        for u in users:
            upn = u.get("userPrincipalName") or u["id"]
            stats["users"] += 1
            base = safe_name(upn)
            drive = f"{GRAPH}/users/{u['id']}/drive"
            seen_any = _drive(client, auth, drive, base, staging, old, new, stats, total)
            if not seen_any:
                stats["no_onedrive"] += 1
            if m.get("include_mail"):
                root = f"_mailboxes/{base}"
                try:
                    _mail(client, auth, u, root, staging, old, new, stats, total)
                except (M365Error, httpx.HTTPError) as exc:  # no permission or a broken mailbox: keep what we had
                    stats["errors"].append(f"{upn} mail: {str(exc)[:120]} (needs the Mail.Read application permission)")
                    for seg, sig in old.items():
                        if seg.startswith(root + "/"):
                            new.setdefault(seg, sig)
        if m.get("include_sharepoint"):
            try:
                _sharepoint(client, auth, staging, old, new, stats, total)
            except (M365Error, httpx.HTTPError) as exc:  # keep what we had rather than treating it as deleted
                stats["errors"].insert(0, f"SharePoint: {str(exc)[:120]} (needs the Sites.Read.All application permission)")
                for seg, sig in old.items():
                    if seg.startswith("_sharepoint/"):
                        new.setdefault(seg, sig)
    # Remove files that were deleted in Microsoft 365 so the next snapshot matches what exists now.
    for gone in set(old) - set(new):
        try:
            (staging / gone).unlink()
        except OSError:
            pass
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(new), "utf-8")
    stats["errors"] = stats["errors"][:20]
    return stats
