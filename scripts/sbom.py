"""Write a CycloneDX 1.5 software bill of materials for ProofOS.

    python scripts/sbom.py              # writes dist/sbom.cdx.json
    python scripts/sbom.py --check      # also fails if any Python dependency is not pinned to an exact version

Python components come from the pinned requirements files; JavaScript components from
package-lock.json (production dependencies only). No network access is needed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import sys
import uuid

ROOT = pathlib.Path(__file__).resolve().parents[1]
REQUIREMENTS = ["services/api/requirements.txt", "services/proof/requirements.txt", "apps/agent/requirements.txt", "packages/mcp/requirements.txt"]
# Deployable services must ship a lock file (every package, exact version). Libraries installed into other
# people's environments (the agent, the MCP package) keep compatible ranges; those are reported, not failed.
LOCKED = {"services/api/requirements.txt": "services/api/requirements.lock", "services/proof/requirements.txt": "services/proof/requirements.lock"}
PIN = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._\-\[\],]*)\s*==\s*([^\s;#]+)")


def python_components() -> tuple[list[dict], list[str]]:
    seen: dict[str, dict] = {}
    unpinned: list[str] = []
    ranges: list[str] = []
    for rel in REQUIREMENTS:
        if rel in LOCKED:
            if not (ROOT / LOCKED[rel]).exists():
                unpinned.append(f"{rel}: no {LOCKED[rel]}")
                continue
            rel = LOCKED[rel]
        path = ROOT / rel
        if not path.exists():
            continue
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.split("#", 1)[0].strip()
            if not line or line.startswith("-"):
                continue
            m = PIN.match(line)
            if not m:
                (unpinned if rel.endswith(".lock") else ranges).append(f"{rel}: {line}")
                continue
            name = re.sub(r"\[.*\]", "", m.group(1)).lower()
            seen.setdefault(name, {"type": "library", "name": name, "version": m.group(2), "purl": f"pkg:pypi/{name}@{m.group(2)}",
                                   "properties": [{"name": "proofos:source", "value": rel}]})
    for line in ranges:
        name = re.split(r"[<>=!~\[;\s]", line.split(": ", 1)[1], maxsplit=1)[0].lower()
        seen.setdefault(name, {"type": "library", "name": name, "version": line.split(": ", 1)[1][len(name):].strip() or "unspecified",
                               "properties": [{"name": "proofos:source", "value": line.split(": ", 1)[0]}, {"name": "proofos:range", "value": "true"}]})
    python_components.ranges = ranges
    return sorted(seen.values(), key=lambda c: c["name"]), unpinned


def npm_components() -> list[dict]:
    lock = ROOT / "package-lock.json"
    if not lock.exists():
        return []
    data = json.loads(lock.read_text(encoding="utf-8"))
    out = {}
    for key, pkg in (data.get("packages") or {}).items():
        if "node_modules/" not in key or pkg.get("dev") or pkg.get("link") or not pkg.get("version"):
            continue
        name = key.rsplit("node_modules/", 1)[1]
        purl_name = name.replace("@", "%40", 1) if name.startswith("@") else name
        out.setdefault((name, pkg["version"]), {"type": "library", "name": name, "version": pkg["version"],
            "purl": f"pkg:npm/{purl_name}@{pkg['version']}",
            **({"licenses": [{"license": {"id": pkg["license"]}}]} if isinstance(pkg.get("license"), str) and re.fullmatch(r"[A-Za-z0-9.\-+]+", pkg["license"]) else {})})
    return sorted(out.values(), key=lambda c: (c["name"], c["version"]))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--out", default=str(ROOT / "dist" / "sbom.cdx.json"))
    args = ap.parse_args()
    py, unpinned = python_components()
    js = npm_components()
    bom = {"bomFormat": "CycloneDX", "specVersion": "1.5", "serialNumber": f"urn:uuid:{uuid.uuid4()}", "version": 1,
           "metadata": {"timestamp": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                        "component": {"type": "application", "name": "ProofOS"}},
           "components": py + js}
    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(bom, indent=2), encoding="utf-8")
    ranges = getattr(python_components, "ranges", [])
    if ranges:
        print(f"note: {len(ranges)} library dependencies use compatible ranges (agent, MCP package)")
    print(f"{len(py)} Python and {len(js)} JavaScript components -> {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}")
    if args.check and unpinned:
        print("not pinned to an exact version:\n  " + "\n  ".join(unpinned))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
