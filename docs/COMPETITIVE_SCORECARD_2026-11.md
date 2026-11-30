# ProofOS competitive scorecard — November 2026

Scores are 1–10 judgments for each capability area. Sources: vendor
documentation and press listed in `COMPETITIVE_RESEARCH_2026-11-17.md`, the
Atera trial workspace (device list, device detail, dashboard) reviewed on
17 November 2026, and the ProofOS code and test suite at the time of writing.
Competitor scores reflect publicly documented capability, not hands-on
benchmarks. ProofOS scores reflect what is implemented and tested.

These products target different jobs: Atera is an RMM/PSA for IT teams and
MSPs, ServiceNow is an ITSM/ITOM workflow platform, and Dynatrace and Datadog
are observability platforms. A single blended score would hide that, so read
the rows that match the job you need done.

| Capability | ProofOS (before → now) | Atera | ServiceNow | Dynatrace | Datadog |
| --- | :-: | :-: | :-: | :-: | :-: |
| Endpoint management (agent, inventory, alerts, scripts, software, discovery, remote) | 7 → **8** | 9 | 5 | 3 | 4 |
| Patch management | 5 → **8** | 9 | 5 | 2 | 2 |
| Ticketing, ITSM and PSA (customers, contracts, billing, email, portal) | 7 → **8** | 8 | 10 | 2 | 4 |
| Logs, metrics, traces and SLOs | 5 → **6** | 3 | 6 | 10 | 10 |
| Service topology, impact and probable cause | 5 → **6** | 2 | 9 | 10 | 8 |
| AI troubleshooting | 6 → **7** | 7 | 8 | 9 | 9 |
| AI remediation with approval and recovery checks | 7 | 6 | 8 | 7 | 7 |
| Verifiable evidence of actions (signatures, hash chain, independent timestamps) | 9 → **10** | 3 | 5 | 4 | 4 |
| Known-vulnerability matching of installed software | new: **6** | not assessed | not assessed | not assessed | not assessed |
| Privileged access (just-in-time, dual control, vault) | 6 | 5 | 5 | 2 | 3 |
| Usability of the console | 7 | 8 | 6 | 7 | 8 |
| Scale, maturity, certifications, ecosystem | 2 | 8 | 10 | 10 | 10 |

### What changed against Atera in the 17 November round

- **Patch management (5 → 8).** Scans now produce patch records: Windows
  Update KBs (with Microsoft severity) and winget apps on Windows, apt and
  dnf/yum on Linux. Policies auto-approve by severity and category, deploy
  inside UTC maintenance windows, defer new patches, and reboot never, always
  or only when the OS requires it. A scheduler runs open windows once each.
  Deployments install exactly the approved KBs and package ids, so rejected
  patches are never installed by a blanket upgrade. Compliance shows the share
  of fully patched endpoints, critical backlog, approvals pending and reboots
  pending. Every approval, run and result is signed.
- **Endpoint management (7 → 8).** Threshold alerts on CPU, memory and disk
  open after N consecutive samples and resolve themselves; agents report pending
  reboots; one-line install commands for Windows, Linux and macOS; bulk software
  install and uninstall through winget, apt/dnf and brew with strict package-id
  validation; passive network discovery from an agent's neighbour table that
  flags unmanaged devices.
- **PSA (6 → 7).** Customers with contacts, assigned endpoints and tickets
  (tickets inherit the endpoint's customer); hourly, retainer and fixed
  contracts with per-endpoint fees; a monthly billing preview from billable
  ticket time; issued invoices that are frozen, signed, exported to CSV, and
  flagged if altered later.
- **AI troubleshooting (6 → 7).** A ticket assistant summarises the ticket,
  conversation, linked device, open alerts, pending patches and matching
  knowledge articles, suggests next steps and drafts a reply that can be posted
  as a comment. It runs on the configured AI provider (verified against the
  iTechSmart Nemotron bridge) and falls back to a rule-based answer that is
  labelled as such.

### What changed in the second 17 November round

- **Verifiable evidence (9 → 10).** The head of the proof chain is now
  timestamped every hour by an outside RFC 3161 authority (FreeTSA by default,
  configurable, with pinned root fingerprints). Each anchor is checked for the
  imprint, the authority's CMS signature, its TimeStamping certificate at
  signing time, a trusted root, and that the anchored record is still in the
  ledger unchanged. This means a rewrite of history is detectable even by
  someone holding ProofOS's own signing key. The raw `.tsr` token can be
  downloaded and checked with OpenSSL. Verified live against FreeTSA.
- **PSA (7 → 8).** Inbound email becomes tickets (Postmark JSON, Mailgun and
  SendGrid form posts, or a generic shape), matched to a customer by contact
  address or domain. Replies with `[#id]` in the subject thread onto the
  ticket with quoted history stripped, but only from the requester or the same
  customer. Provider retries are deduplicated. Customers get a portal through
  an expiring, revocable private link: they see their tickets, invoices and
  public replies, open tickets, and reply. Technicians choose per comment
  whether it is an internal note or a customer-visible reply; existing comments
  default to internal.
- **Telemetry (5 → 6).** Service level objectives for error rate and p95
  latency, evaluated every minute on spans. They use the multi-window burn rule:
  an alert opens only when both the short window and a 4× longer window exceed
  the error budget. It opens once and closes itself on recovery.
- **Topology (5 → 6).** Probable-cause ranking walks the dependency graph from
  a failing service. It ranks unhealthy services, with the deepest one that has
  no failing dependency marked as the likely origin. It is shown in the
  topology view and passed to the AI investigation context.
- **Vulnerabilities (new, 6).** The agent reports Debian/Ubuntu source packages
  and `/etc/os-release`. Installed packages are matched daily against OSV for
  Ubuntu, Debian, Alpine, Rocky Linux and AlmaLinux. Severity comes from the
  distribution's own rating, or from a CVSS 3.x base score computed from the
  vector. Findings show the fixed version and whether a patch is already
  pending, and are marked resolved, not deleted, once the package is upgraded.
  Not yet covered: Windows and macOS software, and severity for advisories
  with neither a rating nor a vector (about 20% in a live Ubuntu sample).
  Competitor columns are not assessed because the research notes do not cover
  their vulnerability features.

### Still behind Atera, and what closes each gap

| Area | Gap | Next step |
| --- | --- | --- |
| Endpoint management | The agent needs Python; Atera ships signed MSI and pkg installers | Package the agent as a signed Windows service and macOS pkg |
| Endpoint management | Discovery is passive (neighbour table only); no SNMP or port scanning | Agent-side subnet sweep with SNMP sysDescr, then topology linking |
| Endpoint management | No Windows service or event-log monitoring | Add service-state and event-ID checks to thresholds |
| Patch management | macOS patching not supported; not yet run against a live Windows or Linux endpoint | `softwareupdate -l` scanning; validate on real endpoints before claiming parity |
| PSA | No accounting integration; the portal has no single sign-on for customer contacts | QuickBooks/Xero export; optional magic-link login for contacts |
| Usability | Tickets, Monitor and several older views still use the earlier layout | Move them onto the shared page, table and form components |
| Scale and maturity | No fleet-scale validation, certifications, or customer base | Load testing, SOC 2 programme, CI unblocked |

## Where ProofOS leads

- **Verifiable evidence.** Every write produces an Ed25519-signed,
  hash-chained record. Command, output and exit code are bound to the approval
  that authorised them, and altered records are detected. Recovery probes are
  signed separately, so "the command ran" and "the service recovered" are
  different, independently checkable claims. None of the public material
  reviewed for the four competitors describes signed, hash-chained action
  receipts.
- **Honest status.** Topology health and recovery report "unknown" or
  "pending" when there is no evidence, rather than defaulting to healthy.
- **Transparent fleet queries.** Describing endpoints in plain English shows the
  exact filters applied and lists any words that were not understood. Atera's
  equivalent AI filter does not show its interpretation in the list view.
- **Least-privilege access.** Engineers can be granted one exact command on one
  endpoint for minutes, approved by a second person, checked at use time.

## Where ProofOS trails, by priority

1. **Scale and maturity.** No fleet-scale validation, no compliance
   certifications, no packaged agent installers or update channel, and CI
   cannot currently run on GitHub (account billing lock).
2. **Patch management** (Atera 9). Policies, auto-approval, maintenance
   windows and reboot handling are in place; still missing a vendor patch
   catalogue, deployment rings, macOS patching, and validation on live
   Windows and Linux endpoints.
3. **Observability depth** (Dynatrace, Datadog 10). Missing auto-instrumenting
   APM agents, real-user and synthetic monitoring, long retention and a query
   language. Telemetry is stored in PostgreSQL with seven-day retention.
4. **Discovery and topology** (Dynatrace 10, ServiceNow 9). Dependencies come
   from traces or manual entry; there is no network or process discovery.
5. **PSA** (Atera 8, now level). Customers, contracts, signed invoices,
   email-to-ticket and a customer portal are in place; accounting export is
   still missing.
6. **Privileged sessions** (CyberArk). No session isolation or recording.
7. **AI** (Datadog Bits AI SRE, Dynatrace Intelligence). No causal model over
   telemetry and no autonomous multi-step investigation across data sources.

## Added in this round

- Plain-English fleet query (`GET /v1/fleet/query`) with visible
  interpretation, tenant scoping, and no results for an unparsed query.
- Bulk actions (`POST /v1/fleet/bulk`): queue a script or create a ticket on up
  to 200 selected endpoints. Admin/manager required for scripts, read-only
  roles blocked, the kill switch is honoured, per-endpoint results are returned
  and the whole action is recorded as one signed proof record.
- Device list and detail show open alerts and pending patches, with status and
  patch filters (parity with Atera's device list).

## 30 November round: lifting the lowest-rated areas

The previous review rated four areas below 7. This round targets each of them.
Evidence: `scripts/ci_local.py --e2e` passes all 12 gates (152 API tests, 16
agent tests, full Playwright suite), report `scripts/ci-reports/20261130-165907-69953a2.json`.

| Area | Before | Now | What changed | Still missing for 9–10 |
| --- | :-: | :-: | --- | --- |
| Remote terminal / KVM / VM | 4.8 | **7** | Interactive terminal in the browser (xterm.js) over a signed, 60-second, device-bound `term.open` envelope; agent 2.2.0 runs a PTY (POSIX) or PowerShell (Windows) with idle (15 min) and hard (2 h) limits; honours the agent lockdown and allow-list; admin/manager only; every session recorded with byte counts and a SHA-256 transcript hash, closed with a signed proof record; auditors can replay the recording | Graphical desktop (KVM) still goes through MeshCentral; no file transfer in the terminal; not yet exercised against a live endpoint through the Docker stack |
| Active monitoring | 6.6 | **8** | Saved monitor definitions (ICMP ping, TCP port, HTTP status/latency, SNMP v2c GET) run every 15 s by the API; alerts deduplicated by fingerprint with an occurrence count, auto-resolved on recovery; maintenance windows mute and count suppressed alerts; SSRF guard blocks link-local and cloud metadata targets | Agent-side probes for networks the API cannot reach; Windows service and event-log checks; SNMP traps and v3 |
| PSA (change and knowledge) | 6.2 | **7.5** | ITIL change workflow: draft → submitted → approved/rejected → implemented/failed → rolled back; high-risk changes need a rollback plan; the requester cannot approve their own change; implementation only inside the change window; overlapping windows reported as conflicts; notes posted to the linked ticket. Knowledge base suggests articles for a ticket and links them | Accounting export (QuickBooks/Xero); CAB calendar view; magic-link sign-in for portal contacts |
| BYOD enclaves / device trust | 5.5 | **7** | Agent reports disk encryption, firewall and antivirus (Security Center aware, so third-party AV such as AVG counts); posture page shows compliant/non-compliant per endpoint with the failing checks; a non-compliant device has its active enclaves suspended automatically and resumed when it becomes compliant again; enclave access endpoint for conditional access | OS update status on Linux/macOS; MDM-style remediation; identity-provider conditional-access hand-off (Entra ID, Okta) |

### Open-source projects checked for missing features (GitHub, November 2026)

- **Fleet (osquery)** — posture policies and conditional access: adopted the
  pass/fail policy model and enclave enforcement.
- **Keep (AIOps alert manager)** — alert deduplication, fingerprints and
  maintenance windows: adopted.
- **MeshCentral / Tactical RMM** — browser terminal with session recording:
  adopted, with signed envelopes and a proof record as the difference.
- **NetLock RMM** — remote event-log viewer: not built yet; next candidate.

## 30 November, second round: toward 9

Evidence: all 12 local gates pass (157 API tests, 16 agent tests, Playwright
suite), report `scripts/ci-reports/20261130-172551-6cdd517.json`. Scores are our
own judgement, not a benchmark.

| Area | Before | Now | What changed | Needed for 9 |
| --- | :-: | :-: | --- | --- |
| Active monitoring | 8 | **9** | Monitors can run from an endpoint's agent (signed monitor list, agent 2.3.0), reaching networks the server cannot; new service-running check (verified with `sc query` on Windows 11) | Next: SNMP v3 and traps. Agent-run monitors are covered by tests, not yet by a live enrolled agent |
| Privileged access | 6 | **8** | Terminals need a time-limited grant approved by a second person; revoking or expiring it ends the live session. An organization with no second admin/manager is allowed and recorded as `single_operator` | Credential injection and automatic secret rotation |
| Endpoint management | 8 | **8.5** | Event-log and service viewer through signed jobs with fixed, validated commands (event query run on Windows 11; Linux path not run live) | Signed MSI/pkg installers, subnet discovery |
| PSA / ITSM | 8 | **8.5** | Emailed 24-hour portal sign-in links without account enumeration (needs SMTP); change calendar. QuickBooks/Xero CSV export already existed and was missed in the earlier rating | API sync with accounting systems |
| Remote access | 7 | **7.5** | Dual control on terminals; request access from the device page | Graphical desktop inside the console with recording and file transfer (needs a running MeshCentral) |
| Device posture | 7 | 7 | No change | Entra ID / Okta compliance hand-off (needs an identity tenant) |
| Patch management | 8 | 8 | No change | Vendor catalogue, rings, macOS, live validation |
| Logs, metrics and traces | 6 | 6 | No change | OTLP metrics, long retention, query language |
| AI troubleshooting and remediation | 7 | 7 | No change | Published fault benchmark |
| Ease of use | 7 | 7 | No change | Shared layout on older views, setup wizard, user testing |
| Verifiable evidence | 10 | 10 | | |
| Scale, maturity, certifications | 2 | 2 | No change | Cannot reach 9 through code: needs load tests, HA, SOC 2, customers and time |

Average: 7.0 to **7.4**.
