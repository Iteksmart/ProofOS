# ProofOS build list

The single list of what is being built, what is done and what is deliberately later. Updated as work lands.
Last updated 2 December 2026. Status: ✅ done · 🔨 in progress · ⏳ next · 🧪 needs a real-world run · 🚫 not in ProofOS (and why)

## 0. 90-day validation program (before claiming the lead)

From the independent review (7.4/10 overall: concept 9.2, production and commercial readiness 6.5, enterprise 5.0).
Lead with verifiable IT operations, not feature counts. Priority over new features.

| Days | Work | Status |
| --- | --- | --- |
| 1–15 | Off the single PC: redundant hosting ⏳, independent uptime monitoring (GitHub workflow written; ⏳ blocked by the account billing lock), automated off-site database backups ✅, tested restore ✅, written uptime and recovery targets ✅ (docs/UPTIME_AND_RECOVERY.md) | 🔨 |
| 16–30 | Real-world validation: Windows/macOS/Linux, a Dell or HPE server via iDRAC/iLO, a Cisco or Aruba switch (LLDP, SSH backups), real phones, a patch cycle, S3/Wasabi backup and restore | ⏳ |
| 31–45 | Independent penetration test, permission review (✅ internal review 2026-12-12: viewer and auditor made read-only everywhere, sign-on and hand-written ledger records locked down; cross-workspace, agent and portal isolation tested with no leak found; optional authenticator-app sign-in added; outside review still ⏳), outside verification of the proof ledger, security and architecture page | ⏳ |
| 46–60 | 3–5 pilot MSPs or businesses, supervised deployments | ⏳ |
| 61–90 | Measured results (deployment, agent reliability, patch success, alert accuracy, recovery, time saved), case studies, pricing from real usage | ⏳ |
| Website | Real screenshots, a 2–3 minute demo (manage, patch, verify the proof), security and architecture page | ⏳ |
| Pricing | State the $99 monthly minimum wherever per-endpoint prices appear; value calculator applies it | calculator ✅ · pricing page, terms, app and headline line ✅ |

## 0b. AI-assisted defence (agent telemetry, Nemotron analysis, containment)

Decided 2026-12-12: automatic containment for high-confidence attacks, full telemetry, all stages built together.

Guardrails (these are requirements, not suggestions):

- Fixed rules detect and alert with no AI. Nemotron explains and ranks; it never decides alone and never writes commands.
- Telemetry is untrusted data: process names, file names and command lines can carry text meant to mislead an AI. Nemotron only sees it as quoted data and can only choose from a fixed list of response actions.
- Automatic containment, only when rules AND Nemotron agree with high confidence: kill a malicious process, block a known-bad address, disable one compromised login. Each is logged to the proof ledger, notified at once, and undoable where possible.
- Always needs a person: isolating an endpoint from the network; anything on a server, the collector or a domain controller.
- Never automatic: during a kill-switch freeze, when Nemotron is unreachable, or when confidence is below the threshold.
- Full command lines and file reads are redacted for secrets before leaving the endpoint; detailed capture is off by default per workspace; an employee-monitoring notice text is provided (lawyer to review).
- Tested against simulated attacks on a lab machine, never the live PC.

| Stage | Work | Status |
| --- | --- | --- |
| 1 | Agent telemetry collector (processes, connections, listening ports, file integrity, logins, admin accounts, tamper) and secure batched channel | ✅ 🧪 |
| 2 | Rule-based detection and alerts | ✅ |
| 3 | Nemotron analysis: correlate events, explain, rank, suggest response | ✅ 🧪 |
| 4 | Containment: auto low-impact; approval-gated isolation | ✅ 🧪 |
| 5 | Simulated-attack tests, Threat defence page, phone alerts, docs | tests, page, docs ✅ · lab-machine attack run ⏳ |

## 1. Network depth (bar set by N-able and Auvik)

| Item | Status | Notes |
| --- | --- | --- |
| LLDP neighbours read from switches over SNMP (LLDP-MIB) by the collector agent | ✅ 🧪 | Which port connects to which device |
| Network topology map built from LLDP links | ✅ 🧪 | On the Network devices page |
| Device config backups (Cisco IOS/NX-OS/ASA, Arista, Juniper, Aruba/HP, FortiGate, Palo Alto, MikroTik, pfSense/OPNsense, VyOS) over SSH from the collector | ✅ 🧪 | Read-only commands; one SSH key per workspace (no passwords), configs encrypted at rest |
| Config history with diffs and "changed since" alerts | ✅ | Every backup is a proof record |
| SNMP traps receiver | later | |

## 2. Mobile

| Item | Status | Notes |
| --- | --- | --- |
| Installable app (PWA): home-screen icon, offline notice, phone layout | ✅ | iOS and Android, no app store needed |
| Alerts inbox, acknowledge | ✅ | |
| Approvals: approve or deny from the phone | ✅ | Same rules as the console |
| Vybe on the phone | ✅ | |
| Push notifications for critical alerts and approvals | ✅ 🧪 | Web Push (RFC 8291, VAPID), no third-party service |
| App-store builds (Capacitor) | later | After the PWA is proven |

## 3. Continuum: autonomous infrastructure continuity (iTechSmart Continuum vision)

Built inside ProofOS on what already exists (agent, inventory, backups, monitoring, proof ledger).
Recovery steps that change production always go through policy and approval; deterministic rules work without AI.

| Engine | Item | Status | Notes |
| --- | --- | --- | --- |
| Discovery | Nodes, services, ports, packages, disks, network (agent inventory) | ✅ | Existing agent |
| Infrastructure DNA | Versioned blueprint per endpoint (manifest + SHA-256), captured from inventory | ✅ | `continuum.itechsmart.dev/v1alpha1` |
| Infrastructure DNA | Drift detection between captures, alert on important change | ✅ | |
| Topology | Service dependencies (recovery plans) and network links (LLDP) | ✅ | |
| Recovery plans | Per service: tier (cold / warm / hot), RTO and RPO targets, recovery order | ✅ | |
| Readiness | Score per service: backup age vs RPO, restore test passed, standby defined, runbook present | ✅ | |
| Digital twin | "What if X fails?": blast radius from dependencies, RTO/RPO at risk | ✅ | |
| Recovery | Runbooks per service; automated restore onto a standby endpoint (approval-gated) | runbooks ✅ · automated restore ⏳ | |
| Verification | Drill results with measured RTO and RPO, sealed as proof records | ✅ 🧪 | |
| Replication | Continuous replication (DB streaming, block, container state) | 🚫 for now | Needs per-workload engineering (Patroni, DRBD, Velero…) and a lab |
| Routing | Automatic traffic failover between sites/clouds (DNS / load balancer) | 🚫 for now | Needs the customer's load balancer or Cloudflare account and proven fencing |
| Control plane | 3–5 controller quorum, fencing, Temporal workflows | 🚫 for now | A separate service; ProofOS is one server today |
| Cloud adapters | AWS, Azure, GCP, VMware, Proxmox, Kubernetes | later | After the drills prove the plans |

## 3b. Remote power (bring servers back after a power cut)

| Item | Status | Notes |
| --- | --- | --- |
| Redfish power control from the collector (iDRAC, iLO, Supermicro, Lenovo XCC): status, on, off, restart, cycle | ✅ 🧪 | Credentials encrypted, sent only to the collector |
| "Turn on after a power cut" policy (Redfish PowerRestorePolicy AlwaysOn) | ✅ 🧪 | |
| Wake-on-LAN from the collector, MACs suggested from inventory | ✅ 🧪 | |
| PoE port off / on / cycle (POWER-ETHERNET-MIB, SNMP SET) | ✅ 🧪 | Needs SNMP write access on the switch |
| Keep-on: status every 5 min, switched back on if found off, alert | ✅ | |
| Off / restart / cycle only after approval | ✅ | |
| Manual commands (PowerShell, ipmitool, racadm, Redfish curl, wakeonlan, pmset) in the command vault | ✅ | |
| IPMI over LAN without Redfish (older servers) | later | Needs ipmitool on the collector |
| Smart PDU outlets (APC, Raritan) | later | |

## 4. Earlier gaps still open

| Item | Status |
| --- | --- |
| Backups: live run to S3/Wasabi, image-level backup, Microsoft 365 | 🧪 / later |
| Auto-fix: a live "fixed and closed" run, service-restart fix | 🧪 |
| Nemotron streaming through the AI bridge | later (bridge is outside ProofOS) |
| Second alert channel when Gmail is unreachable | later |
| Scale and trust: second server, design partners, SOC 2 | owner |
| Legal review; Wyoming vs Delaware in the legal pages; real-card test sale; rotate the Gmail app password | owner |

## 0c. 90-day roadmap (from the Nemotron review, 2026-12-12)

Details and reasoning: `docs/NEMOTRON_PRODUCT_REVIEW.md`. "Owner" means it needs you, not code.

**Days 1-30: pilot infrastructure and real-world proof**
| Item | Status |
|---|---|
| Public receipt check for auditors (`GET /v1/proof/public/{id}`, verdict only) | ✅ |
| Move off the single PC to the own server (redundant hosting) | Owner: server on order |
| Outside uptime monitor (UptimeRobot or similar) | Owner |
| Off-site database backups with a tested restore | ✅ nightly encrypted dump + base backup + 15-min log shipping (existing) · restore drill passed 2026-12-12 (24 s, ledger verified) and now repeats every Sunday · ✅ a missed nightly backup now starts itself (checked every 15 min) · ✅ restore from the Backblaze copy itself passed 2026-12-12 (checksum, ledger and rows verified, 28 s) · ⏳ standby server |
| Validate on real gear: iDRAC/iLO server, Cisco/Aruba switch, S3 restore, one patch cycle | Owner: needs hardware |
| Postal address in the sales email footer; real-card test sale | Owner |

**Days 31-60: security credibility and agent parity**
| Item | Status |
|---|---|
| Independent penetration test; outside check of the proof ledger | Owner |
| Signed single-binary agent with MSI/pkg (no Python) | ⏳ · unsigned one-file Windows build works (enrolled, ran a job and updated itself in a local test; service install not tried) · signing needs a certificate |
| Importer from NinjaOne (CSV: clients and devices) | ✅ API and screen · ticket history CSV ✅ 🧪 (sample files only, not a real export); ConnectWise configuration columns ✅ 🧪 (not tried on a real export) |
| Auto-fix effectiveness report; drill failure opens a ticket | ✅ |
| Playbook builder: resolved ticket to approved, proof-signed, reusable steps | ✅ 🧪 Nemotron drafting tested with a stand-in; no automatic execution |

**Days 61-90: pilots and buyer-asked gaps**
| Item | Status |
|---|---|
| 3-5 supervised pilot MSPs with measured results | Owner |
| Microsoft 365 backup (OneDrive files via collector) | ✅ 🧪 built and tested with simulated Microsoft; not yet run on a real tenant |
| SharePoint document libraries backup (optional) | ✅ 🧪 simulated Microsoft; not yet a real tenant; lists and pages not covered |
| Microsoft 365 mailbox backup (optional; one .eml per message) | ✅ 🧪 simulated Microsoft; not yet a real tenant; restore is as files, not back into the mailbox |
| SNMP traps (v1/v2c; port down/up, restart, failed login) | ✅ 🧪 simulated packets; not yet a real switch · v3 traps ✅ 🧪 (agent 2.11.0; v3 informs not supported) |
| NetFlow v5/v9 and IPFIX on collectors: top conversations per network device | ✅ 🧪 hand-built packets; not yet a real router |
| ConnectWise Manage and Autotask connectors (tickets, notes, close, status back) | ✅ 🧪 simulated servers only; not yet a live instance of either |

| Approval-gated recovery of a service onto its standby (restore to a new folder; runbook starts it) | ✅ 🧪 simulated · not yet tried with a real standby |

Per-client readiness report (from the second Nemotron review): ✅ 🧪 printable from Reports; not yet used with a real client.
Restart a stopped service (auto-fix, opt-in) and a ticket when recovery readiness drops: ✅ 🧪 tested with simulated endpoints. Test list: docs/TEST_CHECKLIST.md.
