"""Read-only endpoint diagnostics: event logs and services, as fixed commands with validated parameters."""
from __future__ import annotations

LOGS = ("System", "Application", "Security")
LEVELS = {"critical": (1, "crit"), "error": (2, "err"), "warning": (3, "warning")}


def command(os_name: str, kind: str, log: str = "System", level: str = "error", count: int = 50) -> str:
    """Build the script. Every interpolated value comes from a closed set or a bounded integer."""
    if log not in LOGS or level not in LEVELS:
        raise ValueError("unsupported log or level")
    count = max(1, min(int(count), 200))
    win_level, journal_level = LEVELS[level]
    windows = (os_name or "").lower().startswith("windows")
    if kind == "events":
        if windows:
            levels = ",".join(str(n) for n in range(1, win_level + 1))
            return (
                "#proofos:shell=powershell\n"
                f"$e = Get-WinEvent -FilterHashtable @{{LogName='{log}'; Level={levels}}} -MaxEvents {count} -ErrorAction SilentlyContinue\n"
                "ConvertTo-Json -Compress -Depth 3 @($e | ForEach-Object { @{ time = $_.TimeCreated.ToUniversalTime().ToString('o'); "
                "id = $_.Id; level = $_.LevelDisplayName; source = $_.ProviderName; "
                'message = (([string]$_.Message) -split "`r?`n")[0] } })'
            )
        return f"#proofos:shell=sh\njournalctl -p {journal_level} -n {count} --no-pager -o short-iso"
    if kind == "gpo":
        if not windows:
            raise ValueError("Group Policy results are only available on Windows")
        return "#proofos:shell=powershell\ngpresult /r /scope computer"
    if kind == "services":
        if windows:
            return (
                "#proofos:shell=powershell\n"
                "ConvertTo-Json -Compress @(Get-Service | ForEach-Object { @{ name = $_.Name; display = $_.DisplayName; "
                "state = [string]$_.Status; start = [string]$_.StartType } })"
            )
        return "#proofos:shell=sh\nsystemctl list-units --type=service --all --no-pager --no-legend --plain"
    raise ValueError("unsupported diagnostic")
