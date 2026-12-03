"""Proxy settings shared by enrollment and the background agent."""
import ipaddress
import os

PROXY_NAMES = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "all_proxy", "no_proxy")


def prepare_proxy_environment():
    # HTTPX brackets bare IPv6 addresses itself. A curl-style [::1] entry
    # otherwise becomes an invalid URL pattern and prevents client startup.
    for name in ("NO_PROXY", "no_proxy"):
        if name not in os.environ:
            continue
        hosts = []
        for entry in os.environ[name].split(","):
            host = entry.strip()
            if host.startswith("[") and host.endswith("]"):
                try:
                    ipaddress.IPv6Address(host[1:-1])
                    host = host[1:-1]
                except ValueError:
                    pass
            hosts.append(host)
        os.environ[name] = ",".join(hosts)
