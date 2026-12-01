"""Third-party application catalogue: common business apps mapped to each OS package manager.

Install, update and remove commands are built only from the fixed ids below (never from user
text). Fleet coverage is read from agent inventory: which endpoints have each app, at which
version, and which are behind the newest version seen in the fleet.
"""
from __future__ import annotations

import json
import re

from sqlalchemy.orm import Session

from app.models.models import Device, DeviceInventory

# key, name, vendor, category, winget id, Homebrew (cask unless "formula:"), apt/dnf package, inventory name pattern
_ROWS = [
    ("chrome", "Google Chrome", "Google", "Browser", "Google.Chrome", "google-chrome", "", r"^google chrome"),
    ("firefox", "Mozilla Firefox", "Mozilla", "Browser", "Mozilla.Firefox", "firefox", "firefox", r"^mozilla firefox|^firefox"),
    ("edge", "Microsoft Edge", "Microsoft", "Browser", "Microsoft.Edge", "microsoft-edge", "", r"^microsoft edge$"),
    ("brave", "Brave", "Brave", "Browser", "Brave.Brave", "brave-browser", "", r"^brave"),
    ("zoom", "Zoom Workplace", "Zoom", "Communication", "Zoom.Zoom", "zoom", "", r"^zoom"),
    ("teams", "Microsoft Teams", "Microsoft", "Communication", "Microsoft.Teams", "microsoft-teams", "", r"^microsoft teams"),
    ("slack", "Slack", "Slack", "Communication", "SlackTechnologies.Slack", "slack", "", r"^slack"),
    ("webex", "Webex", "Cisco", "Communication", "Cisco.Webex", "webex", "", r"^(cisco )?webex"),
    ("acrobat", "Adobe Acrobat Reader", "Adobe", "Documents", "Adobe.Acrobat.Reader.64-bit", "adobe-acrobat-reader", "", r"^adobe acrobat"),
    ("libreoffice", "LibreOffice", "The Document Foundation", "Documents", "TheDocumentFoundation.LibreOffice", "libreoffice", "libreoffice", r"^libreoffice"),
    ("notepadpp", "Notepad++", "Notepad++", "Documents", "Notepad++.Notepad++", "", "", r"^notepad\+\+"),
    ("7zip", "7-Zip", "Igor Pavlov", "Utilities", "7zip.7zip", "formula:sevenzip", "p7zip-full", r"^7-zip"),
    ("vlc", "VLC media player", "VideoLAN", "Utilities", "VideoLAN.VLC", "vlc", "vlc", r"^vlc"),
    ("keepassxc", "KeePassXC", "KeePassXC", "Security", "KeePassXCTeam.KeePassXC", "keepassxc", "keepassxc", r"^keepassxc"),
    ("bitwarden", "Bitwarden", "Bitwarden", "Security", "Bitwarden.Bitwarden", "bitwarden", "", r"^bitwarden"),
    ("1password", "1Password", "AgileBits", "Security", "AgileBits.1Password", "1password", "", r"^1password"),
    ("putty", "PuTTY", "Simon Tatham", "IT tools", "PuTTY.PuTTY", "formula:putty", "putty", r"^putty"),
    ("winscp", "WinSCP", "Martin Prikryl", "IT tools", "WinSCP.WinSCP", "", "", r"^winscp"),
    ("wireshark", "Wireshark", "Wireshark Foundation", "IT tools", "WiresharkFoundation.Wireshark", "wireshark", "wireshark", r"^wireshark"),
    ("powershell", "PowerShell 7", "Microsoft", "IT tools", "Microsoft.PowerShell", "powershell", "", r"^powershell 7|^powershell$"),
    ("vscode", "Visual Studio Code", "Microsoft", "Development", "Microsoft.VisualStudioCode", "visual-studio-code", "", r"^microsoft visual studio code|^visual studio code"),
    ("git", "Git", "Git", "Development", "Git.Git", "formula:git", "git", r"^git( version|$| for windows)"),
    ("python", "Python 3.12", "Python Software Foundation", "Development", "Python.Python.3.12", "formula:python@3.12", "python3", r"^python 3\.12"),
    ("nodejs", "Node.js LTS", "OpenJS Foundation", "Development", "OpenJS.NodeJS.LTS", "formula:node", "nodejs", r"^node\.?js"),
    ("docker", "Docker Desktop", "Docker", "Development", "Docker.DockerDesktop", "docker", "", r"^docker desktop"),
    ("dotnet8", ".NET 8 Desktop Runtime", "Microsoft", "Runtimes", "Microsoft.DotNet.DesktopRuntime.8", "", "", r"^microsoft \.net .*desktop runtime.* 8\."),
    ("vcredist", "Visual C++ Redistributable 2015-2022", "Microsoft", "Runtimes", "Microsoft.VCRedist.2015+.x64", "", "", r"^microsoft visual c\+\+ 2015-20\d\d redistributable"),
    ("java17", "Eclipse Temurin JRE 17", "Eclipse Adoptium", "Runtimes", "EclipseAdoptium.Temurin.17.JRE", "temurin@17", "", r"^eclipse temurin.* 17"),
    ("anydesk", "AnyDesk", "AnyDesk", "Remote access", "AnyDesk.AnyDesk", "anydesk", "", r"^anydesk"),
    ("rustdesk", "RustDesk", "RustDesk", "Remote access", "RustDesk.RustDesk", "rustdesk", "", r"^rustdesk"),
    ("onedrive", "Microsoft OneDrive", "Microsoft", "Storage", "Microsoft.OneDrive", "onedrive", "", r"^microsoft onedrive"),
    ("dropbox", "Dropbox", "Dropbox", "Storage", "Dropbox.Dropbox", "dropbox", "", r"^dropbox"),
    ("gdrive", "Google Drive", "Google", "Storage", "Google.GoogleDrive", "google-drive", "", r"^google drive"),
    ("greenshot", "Greenshot", "Greenshot", "Utilities", "Greenshot.Greenshot", "", "", r"^greenshot"),
    ("powertoys", "PowerToys", "Microsoft", "Utilities", "Microsoft.PowerToys", "", "", r"^powertoys"),
    ("htop", "htop", "htop", "IT tools", "", "formula:htop", "htop", r"^htop"),
    ("curl", "curl", "curl", "IT tools", "cURL.cURL", "formula:curl", "curl", r"^curl"),
    ("osquery", "osquery", "osquery", "Security", "osquery.osquery", "osquery", "", r"^osquery"),
]

CATALOG = {key: {"key": key, "name": name, "vendor": vendor, "category": category, "winget": winget, "brew": brew, "apt": apt, "match": match}
           for key, name, vendor, category, winget, brew, apt, match in _ROWS}
_SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+@:\-]{0,127}$")
ACTIONS = ("install", "update", "uninstall")


def os_family(os_name: str) -> str:
    name = (os_name or "").lower()
    return "windows" if name.startswith("windows") else "macos" if "mac" in name or "darwin" in name else "linux"


def supported(entry: dict, os_name: str) -> bool:
    return bool({"windows": entry["winget"], "macos": entry["brew"], "linux": entry["apt"]}[os_family(os_name)])


def command(entry: dict, os_name: str, action: str) -> str:
    """The exact package-manager command for one app on one OS. Raises ValueError when unsupported."""
    if action not in ACTIONS:
        raise ValueError("action must be install, update or uninstall")
    family = os_family(os_name)
    if family == "windows":
        pkg = entry["winget"]
        if not pkg:
            raise ValueError(f"{entry['name']} is not available for Windows in the catalogue")
        assert _SAFE_ID.match(pkg)
        verb = {"install": "install", "update": "upgrade", "uninstall": "uninstall"}[action]
        agree = " --accept-package-agreements" if action != "uninstall" else ""
        return f"winget {verb} --id {pkg} --exact --silent --accept-source-agreements{agree} --disable-interactivity"
    if family == "macos":
        pkg = entry["brew"]
        if not pkg:
            raise ValueError(f"{entry['name']} is not available for macOS in the catalogue")
        formula = pkg.startswith("formula:")
        pkg = pkg.removeprefix("formula:")
        assert _SAFE_ID.match(pkg)
        verb = {"install": "install", "update": "upgrade", "uninstall": "uninstall"}[action]
        return f"brew {verb} {'' if formula else '--cask '}{pkg}"
    pkg = entry["apt"]
    if not pkg:
        raise ValueError(f"{entry['name']} is not available for Linux in the catalogue")
    assert _SAFE_ID.match(pkg)
    if action == "install":
        return f"sudo apt-get install -y {pkg} 2>/dev/null || sudo dnf install -y {pkg}"
    if action == "update":
        return f"sudo apt-get install -y --only-upgrade {pkg} 2>/dev/null || sudo dnf upgrade -y {pkg}"
    return f"sudo apt-get remove -y {pkg} 2>/dev/null || sudo dnf remove -y {pkg}"


def _version_key(version: str) -> tuple:
    return tuple(int(p) if p.isdigit() else 0 for p in re.split(r"[.\-+ ]", version or "")[:6])


def coverage(db: Session, org_id: int) -> list[dict]:
    """For each catalogue app: endpoints that have it, their versions, and which are behind the fleet's newest."""
    devices = {d.id: d for d in db.query(Device).filter(Device.org_id == org_id).all()}
    software: dict[int, list[dict]] = {}
    for snap in db.query(DeviceInventory).filter(DeviceInventory.org_id == org_id).all():
        try:
            software[snap.device_id] = json.loads(snap.payload or "{}").get("software", [])
        except ValueError:
            continue
    out = []
    for entry in CATALOG.values():
        pattern = re.compile(entry["match"], re.IGNORECASE)
        installed = []
        for device_id, packages in software.items():
            hit = next((p for p in packages if pattern.search(p.get("name", ""))), None)
            if hit and device_id in devices:
                installed.append({"device_id": device_id, "hostname": devices[device_id].hostname, "version": hit.get("version", "")})
        newest = max((i["version"] for i in installed), key=_version_key, default="")
        behind = [i for i in installed if i["version"] and _version_key(i["version"]) < _version_key(newest)]
        out.append({**{k: v for k, v in entry.items() if k != "match"},
                    "platforms": [p for p, k in (("Windows", "winget"), ("macOS", "brew"), ("Linux", "apt")) if entry[k]],
                    "installed": installed, "installed_count": len(installed), "newest_version": newest,
                    "behind": behind, "behind_count": len(behind),
                    "missing_count": sum(1 for d in devices.values() if d.id in software and d.id not in {i["device_id"] for i in installed})})
    return sorted(out, key=lambda r: (-r["installed_count"], r["category"], r["name"]))
