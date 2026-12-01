#!/usr/bin/env python3
"""ProofOS dynamic inventory for Ansible.

    export PROOFOS_URL=https://app.example.com          # your ProofOS address
    export PROOFOS_CONNECTOR_ID=12                      # Integrations -> Ansible connector id
    export PROOFOS_CONNECTOR_TOKEN=...                  # shown once when the connector was created
    ansible-inventory -i proofos_inventory.py --graph
    ansible-playbook -i proofos_inventory.py site.yml --limit windows

Groups: linux, windows, macos, server/workstation/..., customer_<name>, cloud_<aws|azure|gcp>, status_<online|offline>.
Host variables: ansible_host (IP), proofos_id, proofos_status, proofos_os, proofos_type.
Uses only the Python standard library.
"""
import json
import os
import sys
import urllib.request


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--host":
        print("{}")  # host variables are delivered in _meta
        return 0
    url = os.environ["PROOFOS_URL"].rstrip("/")
    req = urllib.request.Request(f"{url}/v1/connectors/{os.environ['PROOFOS_CONNECTOR_ID']}/ansible/inventory",
                                 headers={"X-Integration-Token": os.environ["PROOFOS_CONNECTOR_TOKEN"]})
    with urllib.request.urlopen(req, timeout=30) as resp:
        print(json.dumps(json.load(resp), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
