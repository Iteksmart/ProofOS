"""Ansible callback plugin: records every playbook run in ProofOS.

Enable it in ansible.cfg:

    [defaults]
    callback_plugins = ./callback_plugins
    callbacks_enabled = proofos

and set PROOFOS_URL, PROOFOS_CONNECTOR_ID and PROOFOS_CONNECTOR_TOKEN (see proofos_inventory.py).
When a playbook ends, ProofOS stores a signed record of who ran what, on which hosts, with what
result, and raises an alert for each host that failed or was unreachable. If ProofOS cannot be
reached the playbook still finishes; a warning is printed.
"""
from __future__ import annotations

import datetime as dt
import getpass
import json
import os
import urllib.request

from ansible.plugins.callback import CallbackBase

DOCUMENTATION = """
    name: proofos
    type: notification
    short_description: Record playbook runs in ProofOS
    description: Sends per-host results to ProofOS, which signs them and alerts on failures.
    requirements: [PROOFOS_URL, PROOFOS_CONNECTOR_ID and PROOFOS_CONNECTOR_TOKEN environment variables]
"""


class CallbackModule(CallbackBase):
    CALLBACK_VERSION = 2.0
    CALLBACK_TYPE = "notification"
    CALLBACK_NAME = "proofos"
    CALLBACK_NEEDS_ENABLED = True

    def __init__(self):
        super().__init__()
        self.playbook = ""
        self.started = dt.datetime.now(dt.timezone.utc).isoformat()
        self.check_mode = False

    def v2_playbook_on_start(self, playbook):
        self.playbook = os.path.basename(playbook._file_name)

    def v2_playbook_on_play_start(self, play):
        self.check_mode = bool(getattr(play, "check_mode", False))

    def v2_playbook_on_stats(self, stats):
        url, cid, token = os.environ.get("PROOFOS_URL"), os.environ.get("PROOFOS_CONNECTOR_ID"), os.environ.get("PROOFOS_CONNECTOR_TOKEN")
        if not (url and cid and token):
            self._display.warning("ProofOS callback: PROOFOS_URL, PROOFOS_CONNECTOR_ID or PROOFOS_CONNECTOR_TOKEN is not set; run not recorded.")
            return
        hosts = {}
        for host in sorted(stats.processed):
            s = stats.summarize(host)
            hosts[host] = {k: s.get(k, 0) for k in ("ok", "changed", "failures", "unreachable", "skipped")}
        body = json.dumps({"playbook": self.playbook or "playbook", "user": getpass.getuser(), "check_mode": self.check_mode,
                           "started": self.started, "finished": dt.datetime.now(dt.timezone.utc).isoformat(), "stats": hosts}).encode()
        req = urllib.request.Request(f"{url.rstrip('/')}/v1/connectors/{cid}/ansible/results", data=body, method="POST",
                                     headers={"Content-Type": "application/json", "X-Integration-Token": token})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                result = json.load(resp)
            self._display.display(f"ProofOS: run recorded ({result.get('hosts', 0)} hosts, proof {result.get('proof_id', '?')}).")
        except Exception as exc:  # noqa: BLE001 - never fail a playbook because of reporting
            self._display.warning(f"ProofOS callback could not record the run: {exc}")
