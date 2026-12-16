"""Reads a script or command without running it and points out what a person should look at before approving it."""
from __future__ import annotations

import re

_RULES = [(level, what, re.compile(p, re.IGNORECASE)) for level, what, p in [
    ("high", "Deletes folders and everything in them", r"\brm\s+-[a-z]*r|remove-item\b.*-recurse|\brd\s+/s|\brmdir\s+/s|\bdel\s+/s"),
    ("high", "Formats or overwrites a disk", r"\bmkfs|format-volume|\bformat\s+[a-z]:|clear-disk|\bdd\s+.*of=/dev/|\bdiskpart"),
    ("high", "Downloads something and runs it", r"(curl|wget)\b[^\n|]*\|\s*(sudo\s+)?(ba|z)?sh|invoke-expression|\biex\b|downloadstring|-encodedcommand"),
    ("high", "Turns off security protection", r"set-mppreference\s+.*-disable|advfirewall\s+set\s+.*state\s+off|set-netfirewallprofile\b.*false|ufw\s+disable|setenforce\s+0"),
    ("high", "Deletes backups or restore points", r"vssadmin\s+delete|wbadmin\s+delete|tmutil\s+delete"),
    ("medium", "Restarts or shuts down the computer", r"\bshutdown\b|restart-computer|stop-computer|\breboot\b"),
    ("medium", "Changes user accounts or passwords", r"\bnet\s+user\b|new-localuser|remove-localuser|\buseradd\b|\buserdel\b|\bpasswd\b"),
    ("medium", "Changes firewall rules", r"netfirewallrule|\biptables\b|advfirewall\s+firewall|\bufw\s+(allow|deny)"),
    ("medium", "Stops or restarts a service", r"stop-service|restart-service|systemctl\s+(stop|restart|disable)|\bsc\s+(stop|delete)"),
    ("medium", "Installs or removes software", r"apt(-get)?\s+(install|remove|purge)|dnf\s+(install|remove)|winget\s+(install|uninstall)|msiexec"),
    ("medium", "Deletes files", r"remove-item|\brm\s|\bdel\s|-delete\b"),
]]


def check(body: str) -> dict:
    findings, seen = [], set()
    for number, line in enumerate((body or "").splitlines(), 1):
        for level, what, pattern in _RULES:
            if what not in seen and pattern.search(line):
                seen.add(what)
                findings.append({"level": level, "what": what, "line": number})
    risk = "high" if any(f["level"] == "high" for f in findings) else "medium" if findings else "none_found"
    return {"risk": risk, "findings": findings,
            "note": "The text was read, not run. A check like this can miss things; read the command before approving it."}
