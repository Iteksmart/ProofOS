"""Vendor support information; unknown operating systems remain unassessed."""
import re


def support_for(os_name):
    if re.search(r"windows\s+server\s+2022\b", os_name or "", re.I):
        return {"product": "Windows Server 2022", "security_updates_through": "October 2031",
            "note": "Extended support includes security updates; the end of mainstream support is not end of security support.",
            "source": "https://learn.microsoft.com/en-us/windows-server/get-started/windows-server-release-info"}
    return None
