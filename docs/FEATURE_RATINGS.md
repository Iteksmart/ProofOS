# ProofOS feature ratings and improvement notes — 1 December 2026

Every feature in the product, rated 1–10 against what an MSP or internal IT team
would expect from Atera, NinjaOne, ServiceNow or Datadog for the same job.
These are our own judgements from the code, the tests and what was run live on
the development host. They are not a benchmark or a customer survey.

**How to read a score:** 9–10 leads the market · 8 on par with the leaders ·
7 solid, minor gaps · 5–6 works, clear gaps · 3–4 early · 1–2 placeholder.
"Live" means exercised against a real system on this host, not only in tests.

## Summary

| Area | Score | Change today |
| --- | :-: | --- |
| Verifiable evidence (proof ledger, anchoring, receipts) | **10** | — |
| Active monitoring | **9** | — |
| Endpoint management / RMM | **9** | 8.5 → 9 (active subnet sweep) |
| PSA / ITSM | **9** | 8.5 → 9 (ServiceNow and Jira two-way, plans, payments and licenses) |
| Patch management | **9** | 8 → 9 (macOS, app catalogue, staged rollouts) |
| Privileged access | **8** | — |
| Remote access | **8** | 7.5 → 8 (desktop in the console) |
| Logs, metrics and traces | **8** | 7 → 8 (dashboards, ClickHouse, real collector) |
| Device posture / zero trust | **8** | 7 → 8 (Nemotron security review, Active Directory hygiene) |
| AI troubleshooting and remediation | **8** | 7 → 8 (Nemotron security review proven live, rule fallback) |
| Ease of use | **8.5** | 7 → 8.5 (setup guide, shorter sidebar, honest device states, Tickets and Admin redesigned, user guide) |
| Scale, maturity, certifications | **5** | 3 → 5 (multi-process, 10,000-device test, SBOM, locked builds, SOC 2 map) |
| **Average** | **8.3** | 7.5 → 8.3 (twelve areas) |

## Launch readiness — 1 December 2026

Checked on the live public site, `https://proofos.itechsmart.dev`, with `scripts/launch_smoke.py` (25 of 25 passed), plus 194 API tests, 23 browser end-to-end tests and all 13 release gates.

| Area | Score | Evidence and what is left |
| --- | :-: | --- |
| Public website (home, features, pricing, FAQ) | 8 | Shared header and footer on every page, phone menu, no sideways scroll at 375 px, light and dark. For 9: screenshots or a short product video, and customer logos once there are customers. |
| Value calculator | 8 | Was broken on the live site (inline script blocked by the security policy); fixed and verified live. |
| Sign-up, sign-in, workspace isolation | 8 | Live: new workspace on Community, wrong password refused, another tenant gets 404. Password-reset email needs SMTP. |
| Plans, checkout and billing | 8 | Live Stripe key (restricted), real checkout session created, forged webhook refused, signed webhook accepted, paid subscriptions grow with endpoints (prorated). Not yet rehearsed with a real card. |
| Legal pages | 7 | Terms, privacy, refunds and DPA live with company details. Need a lawyer's review and a street address. |
| Production configuration | 8 | `ENV=production` with every production check passing; strong database passwords; proof chain still verifies. |
| AI features through Nemotron | 8 | Security review 5 of 5 live runs answered by Nemotron after the fix (it had been falling back to rules); copilot answers directly. |
| Agents reach the server from anywhere | 8 | Install commands use the public address; a real agent enrolled through Cloudflare earlier. No agents are connected right now. Signed MSI/pkg installers still to do. |

**Still under 7, and why code alone cannot fix them**
- **Load and scale (6):** 10,000 simulated devices passed on this PC. Reaching 7 needs a second server for a PostgreSQL replica and a failover test.
- **Certifications and customers (2):** needs an auditor (SOC 2) and real customers. The readiness map is in `docs/SOC2_READINESS.md`.

**Owner actions before taking money:** SMTP details, Stripe business name ("Insight Warehouse" today), lawyer review of the legal pages, a Backblaze lifecycle rule to delete backups after 30 days, and one rehearsed sale with a real card.

## Endpoint management and RMM

| Feature | Score | Notes for improvement |
| --- | :-: | --- |
| Agent (signed jobs, push channel, spool, self-update, lockdown) | 8 | Ships as a Python zipapp: build signed MSI (Windows) and pkg (macOS) installers so no Python is needed. Pin the server key in a KMS-backed store. |
| Agents page (fleet health, bulk run, policy) | 8 | Add staged agent updates (canary 5% → all) and an update-failure rollback. |
| Inventory (hardware, disks, network, software, drift) | 8 | Add warranty lookup and licence counts; export to CMDB. |
| Command console (live output, cancel) | 8 | Saved snippets per OS; run-as user selection. |
| Scripts library and runs | 7 | Script versioning with diff, parameters with types, and a shared community library. |
| Event-log and services viewer | 7 | Windows query run live; Linux path untested live. Add start/stop/restart service actions behind approval, and saved filters. |
| Network discovery | 8 | Active sweep of a private subnet (up to /22) for common ports, with hostnames, MACs and a device-type guess, plus the neighbour table. Not yet run on a real LAN. Add SNMP sysDescr and link results into Topology. |
| Thresholds (CPU, memory, disk) | 7 | Per-device overrides and time-of-day profiles. |
| Device list and detail | 8 | Bulk tag editing; custom fields. |

## Remote access

| Feature | Score | Notes for improvement |
| --- | :-: | --- |
| Browser terminal (signed, recorded, dual control) | 8 | Unit- and API-tested; not yet run end to end with a live agent through Docker. Add file upload/download and a typed-command search over recordings. |
| Graphical desktop (KVM) | 7 | Embedded in the device page, behind the same second-person grant as the terminal; devices link to their MeshCentral node; MeshCentral framing and session recording turned on. Not verified with a live desktop: needs a MeshCentral admin account and an enrolled endpoint. Add file transfer. |
| Session recordings and replay | 8 | Add playback speed control and redaction of typed passwords. |

## Monitoring and alerting

| Feature | Score | Notes for improvement |
| --- | :-: | --- |
| Monitors: ping, TCP, HTTP, SNMP v2c | 9 | Add SNMP v3 (auth/priv) and trap reception; certificate-expiry and DNS checks. |
| Agent-run monitors and service checks | 8 | Tested by API; not yet run by a live enrolled agent. Add process and port-listening checks. |
| Alert dedup, auto-resolve, counts | 9 | Add alert correlation across devices (one incident for a site outage). |
| Maintenance windows | 8 | Recurring windows (every Sunday 02:00) and calendar view. |
| Notifications (Slack, email, webhook) | 7 | Add on-call schedules, escalation steps and acknowledgement from the message. |
| SLOs and error budgets | 7 | Multi-window burn-rate alerts; SLOs over the new metrics, not only spans. |

## Logs, metrics and traces

| Feature | Score | Notes for improvement |
| --- | :-: | --- |
| OTLP logs and traces | 8 | Bundled OpenTelemetry Collector accepts gRPC and protobuf/JSON HTTP from stock SDKs and forwards to ProofOS; verified end to end with telemetrygen. Accept protobuf directly in the API to drop the collector hop. |
| OTLP metrics | 7 | Gauges, sums and histogram means, bucketed inside ClickHouse; verified through the collector. Store full histogram buckets for percentiles; add rate() for counters. |
| Search query language (new today) | 7 | `service:` `severity:` `kind:` `trace:` `name:` `attr.<key>:` `duration>` with negation and phrases. Add OR, saved searches and alert-on-query. |
| Storage and retention | 8 | ClickHouse store (Docker default): monthly partitions, TTL expiry (30 days default, up to 400), bloom-filter index on trace ids, parameterized queries only. PostgreSQL remains the fallback for small installs. About 40,000 spans in 20 s with ~50 ms queries on this PC. Next: replication and a separate ClickHouse server. |
| Trace waterfall and service table | 7 | Add a service map coloured by error rate and a span-attribute side panel. |
| Dashboards | 7 | User-built dashboards with fleet counts, search counts, metric charts and monitor status, refreshing every 30 s. Add drag-to-arrange, sharing to a TV link, and alert thresholds per panel. |

## Patch management

| Feature | Score | Notes for improvement |
| --- | :-: | --- |
| Windows and Linux patch scan, approve, deploy | 8.5 | Staged rollouts: rings (e.g. 10% → 50% → all), failure threshold that auto-pauses, soak time, promote/pause/resume/cancel, every step signed. Validate on real endpoints. |
| Policies, auto-approval, maintenance windows, reboots | 8 | Add user deferral prompts for workstations. |
| macOS patching | 7 | `softwareupdate` scan, install of exact approved labels only, reboot policy. Tested with sample output, not on a real Mac. Add Homebrew and App Store apps. |
| Third-party application catalogue | 7.5 | 38 common business apps mapped to winget, Homebrew and apt; fleet coverage and out-of-date installs from inventory; install, update and remove. For 9: a larger catalogue with vendor latest-version feeds, and self-service installs for end users. |

## PSA and ITSM

| Feature | Score | Notes for improvement |
| --- | :-: | --- |
| Tickets (SLA, priority, comments, customer-visible replies) | 8 | Ticket merge/split and parent-child; canned responses. |
| Email to ticket | 8 | Add outbound threading so replies by email append to the ticket. |
| Customers, contacts, contracts | 8 | Contract renewal reminders. |
| Time tracking and billing (signed invoices) | 8 | Add tax rates and multiple currencies. |
| QuickBooks / Xero export (CSV) | 7 | Direct API sync instead of CSV upload. |
| Customer portal with emailed sign-in | 8 | Emailed links need SMTP configured. Add customer satisfaction ratings on closed tickets. |
| Change workflow, conflicts, calendar | 8 | Add CAB voting with quorum and post-implementation review. |
| Knowledge base and suggestions | 7 | Term overlap only. Use embeddings for suggestions; let the portal show public articles. |
| Automations | 7 | Visual rule builder; dry-run on past events. |
| Approvals | 8 | Mobile approval via push notification. |

## Security, posture and access

| Feature | Score | Notes for improvement |
| --- | :-: | --- |
| Device posture (encryption, firewall, antivirus) | 7 | OS-update status on Linux/macOS; compliance hand-off to Entra ID or Okta (needs a tenant). |
| Secure workspaces (enclaves) with auto suspend/resume | 7 | Show the user why access was suspended and what to fix. |
| Just-in-time access grants (command, vault, terminal) | 8 | Credential injection so engineers never see secrets; scheduled grants. |
| Vault | 7 | Automatic secret rotation for common systems (AD, local admin). |
| Vulnerability matching (OSV + CISA KEV) | 7.5 | Advisories on CISA's Known Exploited Vulnerabilities list are flagged, counted and listed first, with the federal fix-by date and ransomware use; filter to exploited only; the AI security review ranks them first. Catalogue fetched daily with an offline fallback (live: catalogue 2026.11.30). Pending patches shown beside findings. For 9: Windows and macOS coverage (Linux distributions only today) and one-click fix through a staged rollout. |
| Kill switch | 8 | Scope by customer or device group, not only global. |
| SSO (SAML, Google), SCIM provisioning | 8 | Run SCIM against live Entra ID and Okta tenants; add OIDC and one SAML provider per workspace. |

## Evidence and compliance

| Feature | Score | Notes for improvement |
| --- | :-: | --- |
| Signed, hash-chained proof ledger | 10 | Keep: this is the differentiator. Add a public verification page per receipt. |
| RFC 3161 anchoring | 10 | Add a second independent timestamp authority. |
| Proof center and compliance reports | 8 | Map evidence to SOC 2 and ISO 27001 controls automatically. |
| Audits | 7 | Scheduled audits with trend over time. |

## AI

| Feature | Score | Notes for improvement |
| --- | :-: | --- |
| Copilot and ticket assist | 7.5 | Nemotron now answers directly ("detailed thinking off"): its visible reasoning had been leaking into answers and using up the length limit. Cite the telemetry and proof records used in each answer. |
| Investigations and probable cause | 7 | Every investigation now lists what was changed on the endpoint in the last 72 hours (patches, scripts, commands, rollouts, changes, remote sessions) straight from the signed record, and puts changes made in the 6 hours before the first alert first, with their proof IDs. For 9: publish a fault benchmark (top-1 and top-3 accuracy) and correlate across dependent services. |
| Remediation with approval and recovery checks | 7 | Typed runbooks with mandatory verification and automatic rollback. |
| Recovery probes | 8 | Link probe results to SLOs. |

## Platform, scale and operations

| Feature | Score | Notes for improvement |
| --- | :-: | --- |
| Backups, PITR, offsite B2 with retention lock | 8 | Automate a monthly restore drill with a published result. |
| Load and scale | 6 | Four API processes share agent connections, live events, rate limits and one scheduler leader through Redis. 10,000-device test passed with zero errors on this PC. Next: a server-class run, PostgreSQL replica and failover, ClickHouse for telemetry. |
| CI gates (14 local gates) | 8 | Adds lock-file audits and SBOM generation. GitHub Actions still blocked by billing; run the same gates in CI once unblocked. |
| Integrations and MCP registry | 8.5 | ServiceNow and Jira two-way, Slack, Teams and PagerDuty alerting (trigger and resolve), Terraform run tasks, Ansible (proven with a real playbook run), AWS/Azure/GCP instance import, webhooks, OTLP and email. ServiceNow, Jira, chat, PagerDuty and cloud are tested against simulated services only. Next: a native Terraform provider, PagerDuty acknowledgements back into ProofOS. |
| Search and command menu | 7 | Search across telemetry and proof records too. |
| Ease of use | 8 | First-run setup guide (6 steps, progress, hideable); sidebar cut from 35 to 18 everyday tools with "All tools" one click away; endpoints show "awaiting agent" instead of a false "online"; install-the-agent prompt replaces tools that cannot work yet; readable dates and relative SLA times. Tickets (metrics, filters, search, threaded conversation, clear reply-vs-note) and Admin (role descriptions, guarded kill switch) now use the shared design; a step-by-step User Guide (Markdown and PDF) covers every task. For 9: watch five real users set up a workspace and fix where they stall; every page now uses the shared components (Scripts, Automations, Monitor, Audit rebuilt; Vault, Time, CMDB, Knowledge, VMs, AI Copilot, Onboarding labelled and restyled; empty tables explain themselves). |
| Certifications and customers | 2 | Security policy with private vulnerability reporting (`SECURITY.md`), CycloneDX SBOM, exact-version lock files for every deployed service, SOC 2 readiness map (`docs/SOC2_READINESS.md`). Still no audit or customers: needs an auditor, named owners and design partners. |

## Load test — 30 November 2026

`scripts/load_test.py` against the Docker stack on the development PC
(one API process, PostgreSQL 15, both on the same machine):

| Phase | Volume | Errors | Throughput | p50 | p95 | p99 |
| --- | --- | :-: | --- | --- | --- | --- |
| Enroll | 2,000 devices | 0 | 88/s | 547 ms | 708 ms | 762 ms |
| Heartbeat | 6,000 | 0 | 117/s | 416 ms | 599 ms | 717 ms |
| Push connect storm | 1,000 sockets at once | 0 | 145/s | 1.9 s | 5.9 s | 5.9 s |
| Command fan-out | 1,000 agents | 0 | 114/s | 5.4 s | 8.3 s | 8.7 s |

**Bugs the test found and fixed today:**
1. The device-status sweep ran on the web server's event loop and walked every
   device, freezing all requests and websockets for seconds each minute
   (6,000 heartbeats → 100 timeouts). It now runs on a worker thread, and its
   per-device query became one query. The patch-policy loop had the same flaw.
2. The database pool held 15 connections for 40 request threads. It is now 30
   plus 20 overflow, configurable with `PROOFOS_DB_POOL_SIZE` and
   `PROOFOS_DB_MAX_OVERFLOW`.

**What the numbers mean:** a single API process handles about 117 heartbeats a
second. At one heartbeat a minute per agent, that is roughly 7,000 agents per
process before queuing, on a desktop PC. Command fan-out is the weak spot: each
endpoint's job is signed and written to the proof ledger one at a time, so
1,000 endpoints take about 9 seconds to be notified.

**Next steps for scale:**
- Batch the fan-out: sign all jobs and write one proof record per bulk action
  (target: 1,000 endpoints notified in under 1 second).
- Move the push hub and rate limits to Redis so several API processes can run.
- Repeat at 10,000 agents on server hardware, not a desktop.
- Partition `device_metrics` and `telemetry_events` by month.

## Load test — 30 November 2026, multi-process

Four API processes in one container (`PROOFOS_API_WORKERS=4`), sharing agent
connections, live events, rate limits and a single scheduler leader through
Redis. Same development PC; load generator on the same machine.

| Phase | Volume | Errors | Throughput | p50 | p95 | p99 |
| --- | --- | :-: | --- | --- | --- | --- |
| Enroll | 10,000 devices | 0 | 182/s | 516 ms | 764 ms | 891 ms |
| Heartbeat | 20,000 | 0 | 136/s | 453 ms | 2.3 s | 3.9 s |
| Push connect storm | 5,000 sockets at once | 0 | 218/s | 13.8 s | 16.9 s | 17.3 s |
| Command fan-out | 5,000 agents | 0 | 529/s | 8.3 s | 9.3 s | 9.4 s |
| Cleanup | 10,000 devices deleted | 0 | | | | |

At 2,000 devices / 1,000 sockets, command fan-out went from p95 8.3 s to
1.8 s after batching (one transaction and one proof record per bulk action
instead of one per device) and running four processes.

**Bugs found and fixed in this round:**
1. 4 processes x 50 pooled connections exceeded PostgreSQL's 100-connection
   limit at 10,000 devices (3,889 failed enrolments). Pools are now sized per
   process (20 + 10) and PostgreSQL allows 200.
2. The Redis subscriber reconnected every few seconds because an idle
   subscription hit the socket timeout; it now has its own connection.
3. Keep-alive race between client and server (3 heartbeats); keep-alive is now
   30 seconds.

**Limits stated plainly:** every component ran on one Windows desktop. The
5,000-socket connect storm is limited mostly by the single test client. A
server-class run, PostgreSQL failover and a separate telemetry store
(ClickHouse) are still to do.

## Telemetry pipeline test — 30 November 2026

telemetrygen v0.110.0 → OpenTelemetry Collector Contrib 0.110.0 (OTLP gRPC in, OTLP/JSON out)
→ ProofOS API (4 processes) → ClickHouse 24.8, all on this PC.

| Check | Result |
| --- | --- |
| Traces, logs and metrics through the collector | 202 spans, 200 logs, 200 metric points received; 0 collector errors |
| Stored in ClickHouse, not PostgreSQL | 202 events in ClickHouse, 0 in PostgreSQL for the test tenant |
| Volume | 39,740 spans in 20 s (about 2,000 per second) with no collector errors |
| Query speed at that volume | search queries ~50 ms; service summary ~60 ms |
| Search language on ClickHouse | same tests as PostgreSQL, plus tenant isolation and SQL-injection attempts, pass |

**Found:** Docker does not publish ports for containers that are only on an internal
network. ClickHouse now has its own private network for its loopback port. PostgreSQL and
Redis have the same issue: their `127.0.0.1` port lines have no effect today.

## Re-rating and gap audit — 30 November 2026 (late)

**Average 8.1** across the twelve areas (evidence 10; monitoring, RMM, PSA, patching 9; ease of use 8.5;
privileged access, remote access, telemetry 8; posture, AI 7; scale and maturity 5).
Verification: all 14 gates pass (188 API tests, 23 browser tests). One intermittent browser test
(two status messages on the Access page at once) was found by running the suite repeatedly and fixed.

### Proven against real systems
- Ansible 2.17: dynamic inventory, a real playbook, the callback plugin, the failed-host alert.
- iTechSmart license server: issue, offline verify, revoke, refused after revoke.
- Stripe (live account): ProofOS products, prices and the webhook endpoint exist; a Stripe-format
  event signed with the real webhook secret passes through the public route on this PC, a forged one is refused.
- OpenTelemetry Collector and ClickHouse with real telemetry; 10,000-device load test.

### Built but not yet run against the real service
ServiceNow, Jira, Slack, Teams, PagerDuty, HCP Terraform, AWS, Azure, Google Cloud, Stripe Checkout
(needs the API key), MeshCentral desktop, macOS patching on a real Mac.

### Gaps and easily forgotten items
| Item | Owner | Why it matters |
| --- | --- | --- |
| DNS record for `proofos.itechsmart.dev` (one `cloudflared tunnel route dns` command) | You | Until it exists Stripe cannot deliver payment events |
| Stripe restricted API key in `proofos.env` | You | Without it there is no "Pay and upgrade" |
| Publish the ProofOS app on a public address and set `WEB_URL` | You, then me | Customers need somewhere to sign up and to return to after paying; the inbound connectors need it too |
| SMTP settings | You | Password resets and portal sign-in links cannot be emailed |
| PagerDuty v3 webhook signing secret (per subscription) | You | Acknowledgements are refused until it is added |
| ServiceNow inbound token as a system property; Jira webhook URL with token | You | Needed for updates to flow back |
| Stripe Customer Portal and Stripe Tax | You (Stripe settings), me (portal link in ProofOS) | Customers change cards and cancel without emailing you; sales tax |
| Subscription quantity does not follow endpoint growth | Me | A customer who adds endpoints after paying hits their licensed limit; they must buy again. Next: update the Stripe quantity on upgrade |
| Two older disabled Stripe webhooks and the "quoti.live" endpoint | You | Unrelated to ProofOS; tidy if no longer used |
| Stripe legal entity reads "Insight Warehouse" (sole proprietorship) | You | Invoices and tax follow the legal entity |
| Development passwords (Postgres, ClickHouse, JWT, suite fallbacks) | You | Must change before real customer data |
| License signing key backup | You | Losing it means reissuing every license |
| MeshCentral `newAccounts: true` | You | Anyone who can reach it can register |
| Many iTechSmart suite services listen on all interfaces | You | Run the firewall lockdown script |
| Terms, privacy policy, DPA, refund policy | You | Stripe and customers require them |
| GitHub Actions blocked by billing | You | CI only runs locally |
| SOC 2, design partners | You | The biggest remaining rating gap (maturity 5) |

## Update — 1 December 2026

Proven over the internet: Stripe webhook (signed accepted, forged refused) and a real ProofOS agent through
Cloudflare (enroll, live push channel, signed command). Nemotron (`nvidia/nemotron-3.5-super-vl-120b-a12b`)
answers ProofOS's copilot and the new AI security review (three of three live reviews, 12–14 s each).
New: Active Directory and Group Policy through the agent on a domain controller (tested with a recorded
collection; not yet run on a real domain controller). Average 8.3.

Remaining gaps added: the agent install still needs Python on the endpoint (no signed MSI/pkg yet); the full
ProofOS web app is not public yet (only agent routes and the Stripe webhook are); no real domain controller tested.

## Re-rating — 1 December 2026 (evening)

Everything built since the morning rating is included, plus two areas that were not rated before because they
did not exist: backups for tenants' machines, and storage management. Scores use the same scale (8 = on par with
the leaders, 7 = solid with minor gaps, 5-6 = works with clear gaps, 1-2 = placeholder).

| Area | Score | Change | Evidence and what is missing |
| --- | :-: | --- | --- |
| Verifiable evidence (proof ledger) | **10** | — | Every action signed and chained; automation runs and sales emails recorded too; AI can never record "approved/executed/verified" |
| Active monitoring | **9** | — | Ping, port, web, SNMP, service checks, agent-run checks, dedup and auto-clear |
| Endpoint management / RMM | **9** | — | Inventory, commands, scripts, terminal, desktop, bulk actions |
| Agent deployment | **8.5** | new | One-line installers (Windows, Linux, macOS) with a private Python, verified on Windows 11 and 5 Linux distributions; bulk enrollment key; self-update with restart. For 9: a single Go binary with signed MSI/pkg (no Python at all) |
| Network devices (agentless) | **8.5** | 7.5 → 8.5 | SNMP v2c/v3, ports, alerts; LLDP neighbours and a network map; daily SSH config backups (13 platforms) with diffs, change alerts and host-key pinning, key-based (no passwords). Not yet run against real switches. Missing: SNMP traps, NetFlow |
| Patch management | **9** | rollback added | Staged rollouts, auto-pause, one-click rollback (Windows KB uninstall, version downgrade) |
| PSA / ITSM | **9** | — | Tickets, SLAs, billing, portal, ServiceNow and Jira two-way |
| Privileged access and governance | **8.5** | 8 → 8.5 | Just-in-time grants, vault with rotation, two-person approvals, Access map (people → access → resources) |
| Remote access | **8** | — | Recorded terminal and desktop with approval |
| Logs, metrics and traces | **8** | — | OpenTelemetry into ClickHouse, dashboards |
| Security posture and vulnerabilities | **8.5** | 8 → 8.5 | 24/7 Nemotron monitoring with fact-based alerts, CISA KEV first, AD and GPO review |
| AI | **8.5** | 8 → 8.5 | Reliable Nemotron answers (reasoning off, retries), change-aware investigations, security, sales and report automation |
| Nemotron auto-fix | **7.5** | new | Fixes chosen by Nemotron from a fixed list, ticket opened and closed by itself, result measured, firewall changes behind approval, rate limits and kill switch. Verified live on Windows 11 (correctly escalated when the cleanup freed nothing). Next: service restarts, more playbooks |
| Vybe IT assistant | **8.5** | new | Answers from live workspace facts with citations; Ask Vybe on every page with page, endpoint and ticket context (Ctrl+J); streamed answers with Stop (leaked reasoning never shown); roles for sysadmins, systems and network engineers, DevOps and developers; 100 reviewed commands; script write/explain/convert/review with risk flags; subnet tools; knowledge from tickets with proof. Nemotron's bridge returns whole answers, so streaming shows only with providers that stream |
| Phone app | **8** | new | Installable (PWA) on iPhone and Android: alerts with acknowledge, approvals, Vybe; Web Push for critical alerts and approvals. Not an app-store app yet |
| Continuum (resilience) | **7.5** | new | Infrastructure DNA with drift alerts, recovery plans with RTO/RPO, readiness from deterministic checks, what-if with recovery order, real restore drills sealed as proof. Missing: automated restore onto standby, cross-site failover, replication |
| Choice of AI model | **8** | new | Per workspace: Nemotron, Claude, ChatGPT, Gemini, DeepSeek, Mistral, Groq, OpenRouter or any HTTPS OpenAI-compatible endpoint; key tested, encrypted, shown only as its last 4 characters; private addresses refused |
| Business automation (n8n) | **8** | new | 8 workflows, scoped keys, event feed with cursor, direct-email alerts when ProofOS is down, 12 failure scenarios tested |
| Sales and onboarding | **7.5** | new | Demo form, AI lead scoring, owner-approved outreach with CAN-SPAM footer, onboarding emails once each with opt-out. Blocked on: postal address for sales email |
| Plans, billing and licences | **8** | — | Stripe checkout and webhooks, growth with endpoints, licences. Not yet rehearsed with a real card |
| Ease of use | **8.5** | — | Installers removed the worst friction; guides and setup guide |
| **Backup and disaster recovery for tenants** | **7.5** | 1 → 7.5 | restic on the agent (checksum-pinned), S3 / B2 / Azure / NAS, encrypted keys, password shown once, schedules and retention, VSS when SYSTEM, automatic restore tests, restore to a new folder, alerts for failed, missed and failed restore test. Verified locally. Missing: bare-metal / image backup, Microsoft 365, live S3 run at a customer |
| **Storage management** | **8** | 4 → 8 | Every volume with history, growth forecast and alerts (85/95%, full within 14 days), disk health, largest folders, fixed cleanups. Cleanup verified on Windows 11 (132 MB freed). Missing: per-folder quotas, file-type reports |
| Scale, maturity, certifications | **5** | — | One server; 10,000-device simulation; no SOC 2 yet |

**Average: 8.2** across 19 areas, after backups and storage were built (they were 1 and 4). Backup is no longer
missing; image-level backup and Microsoft 365 are the next gaps a buyer may ask about.
