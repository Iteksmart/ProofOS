"""Network discovery from an agent's ARP/neighbour table, and package install commands."""
from __future__ import annotations

import ipaddress
import re

DISCOVERY_SCRIPT = "network-discovery"
DISCOVERY_CMD = {
    "windows": "arp -a",
    "linux": "ip neigh show 2>/dev/null || arp -an",
    "macos": "arp -an",
}
_PACKAGE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+\-]{0,127}$")
_MAC = r"(?P<mac>(?:[0-9a-fA-F]{1,2}[:-]){5}[0-9a-fA-F]{1,2})"
_PATTERNS = [
    re.compile(r"^\s*(?P<ip>\d{1,3}(?:\.\d{1,3}){3})\s+" + _MAC + r"\s+(?P<kind>dynamic|static)", re.I),  # Windows arp -a
    re.compile(r"^(?P<ip>\d{1,3}(?:\.\d{1,3}){3})\s+dev\s+(?P<iface>\S+)\s+lladdr\s+" + _MAC + r"(?:\s+\S+)*\s+(?P<state>[A-Z]+)\s*$"),  # ip neigh
    re.compile(r"^\S+\s+\((?P<ip>\d{1,3}(?:\.\d{1,3}){3})\)\s+at\s+" + _MAC + r"\b"),  # arp -an
]


def os_key(os_name: str) -> str:
    os_name = (os_name or "").lower()
    return "windows" if os_name.startswith("windows") else "macos" if "mac" in os_name or "darwin" in os_name else "linux"


def parse_neighbours(text: str) -> list[dict]:
    found: dict[str, dict] = {}
    for line in text.splitlines():
        for pattern in _PATTERNS:
            m = pattern.match(line)
            if not m:
                continue
            state = (m.groupdict().get("state") or "").upper()
            if state in {"FAILED", "INCOMPLETE"}:
                break
            try:
                ip = ipaddress.ip_address(m.group("ip"))
            except ValueError:
                break
            mac = m.group("mac").lower().replace("-", ":")
            if ip.is_multicast or ip.is_unspecified or ip.is_loopback or str(ip).endswith(".255") or mac in {"ff:ff:ff:ff:ff:ff", "00:00:00:00:00:00"}:
                break
            found[str(ip)] = {"ip": str(ip), "mac": ":".join(part.zfill(2) for part in mac.split(":"))}
            break
    return sorted(found.values(), key=lambda r: tuple(int(x) for x in r["ip"].split(".")))


SWEEP_SCRIPT = "network-sweep"
SWEEP_PORTS = (22, 80, 135, 443, 445, 3389, 5900, 8080, 9100)
MAX_SWEEP_HOSTS = 1024
_SWEEP_TEMPLATE = """#proofos:shell=python
import concurrent.futures, ipaddress, platform, socket, subprocess
NET = ipaddress.ip_network(__CIDR__)
PORTS = __PORTS__

def probe(ip):
    ip = str(ip)
    found = []
    for port in PORTS:
        try:
            with socket.create_connection((ip, port), timeout=0.4):
                found.append(port)
        except OSError:
            pass
    if not found:
        return None
    try:
        name = socket.gethostbyaddr(ip)[0]
    except OSError:
        name = ""
    return ip, found, name

with concurrent.futures.ThreadPoolExecutor(64) as pool:
    for row in pool.map(probe, NET.hosts()):
        if row:
            print("HOST|%s|%s|%s" % (row[0], ",".join(map(str, row[1])), row[2]))
arp = ["arp", "-a"] if platform.system() == "Windows" else ["arp", "-an"]
try:
    print(subprocess.run(arp, capture_output=True, text=True, timeout=20).stdout)
except Exception:
    pass
"""


def sweep_command(cidr: str) -> str:
    """A fixed Python sweep; only a validated private network of at most 1,024 hosts is substituted."""
    try:
        net = ipaddress.ip_network(cidr, strict=False)
    except ValueError as exc:
        raise ValueError("enter a network such as 192.168.1.0/24") from exc
    if net.version != 4 or not net.is_private or net.is_loopback or net.is_link_local:
        raise ValueError("only private IPv4 networks (10.x, 172.16-31.x, 192.168.x) can be swept")
    if net.num_addresses > MAX_SWEEP_HOSTS:
        raise ValueError(f"at most {MAX_SWEEP_HOSTS} addresses (a /22) per sweep")
    return _SWEEP_TEMPLATE.replace("__CIDR__", repr(str(net))).replace("__PORTS__", repr(SWEEP_PORTS))


_SERVICES = {22: "ssh", 80: "http", 135: "windows-rpc", 443: "https", 445: "smb", 3389: "rdp", 5900: "vnc", 8080: "http-alt", 9100: "printer"}


def guess_kind(ports: list[int]) -> str:
    if 9100 in ports:
        return "printer"
    if 3389 in ports or 135 in ports or 445 in ports:
        return "windows"
    if 22 in ports and not (80 in ports or 443 in ports):
        return "linux/unix"
    if 80 in ports or 443 in ports or 8080 in ports:
        return "web device"
    return "unknown"


def parse_sweep(text: str) -> list[dict]:
    """HOST lines from the sweep, merged with MAC addresses from the ARP table printed after it."""
    macs = {row["ip"]: row["mac"] for row in parse_neighbours(text)}
    out: dict[str, dict] = {}
    for line in text.splitlines():
        parts = line.strip().split("|", 3)
        if len(parts) != 4 or parts[0] != "HOST":
            continue
        try:
            ip = str(ipaddress.ip_address(parts[1]))
            ports = sorted({int(p) for p in parts[2].split(",") if p.isdigit()})
        except ValueError:
            continue
        out[ip] = {"ip": ip, "mac": macs.get(ip, ""), "hostname": parts[3][:255], "open_ports": ports,
                   "services": [_SERVICES.get(p, str(p)) for p in ports], "kind": guess_kind(ports)}
    for ip, mac in macs.items():
        out.setdefault(ip, {"ip": ip, "mac": mac, "hostname": "", "open_ports": [], "services": [], "kind": "unknown"})
    return sorted(out.values(), key=lambda r: tuple(int(x) for x in r["ip"].split(".")))


def valid_package(name: str) -> bool:
    return bool(_PACKAGE.match(name or ""))


def package_command(os_name: str, package: str, operation: str) -> str:
    """The package name is validated against a strict pattern before it reaches a shell."""
    if not valid_package(package):
        raise ValueError("invalid package name")
    key = os_key(os_name)
    if key == "windows":
        verb = "install" if operation == "install" else "uninstall"
        extra = " --accept-package-agreements" if operation == "install" else ""
        return f"winget {verb} --id {package} --exact --silent --accept-source-agreements{extra}"
    if key == "macos":
        return f"brew {'install' if operation == 'install' else 'uninstall'} {package}"
    if operation == "install":
        return f"sudo apt-get install -y {package} 2>/dev/null || sudo dnf install -y {package}"
    return f"sudo apt-get remove -y {package} 2>/dev/null || sudo dnf remove -y {package}"
