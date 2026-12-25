# SOC 2 readiness map — 30 November 2026

**Status: preparing. No SOC 2 report has been issued, and no audit is under way.**
Do not describe ProofOS as "SOC 2 compliant" or "SOC 2 in progress" until an
auditor has been engaged. This page maps the Trust Services Criteria to what the
product already does, where the evidence comes from, and what the company still
has to put in place.

Legend: ✅ product control with evidence · 🟡 partly in place · ⬜ company action needed

## Common criteria (Security)

| Criteria | What an auditor looks for | ProofOS today | Evidence source | Gap and owner |
| --- | --- | --- | --- | --- |
| CC1 Control environment | Named security owner, code of conduct, background checks, training | ⬜ | — | Name a security owner; adopt policies; train staff (company) |
| CC2 Communication | Security policies published to staff and customers; a way to report issues | 🟡 | `SECURITY.md` (disclosure), `docs/SECURITY.md` (threat model) | Written information-security policy set (company) |
| CC3 Risk assessment | Annual risk assessment, fraud risk, change in risks | 🟡 | `docs/EXECUTION_TRACKER.md` gap assessment | Formal yearly risk register with owners (company) |
| CC4 Monitoring of controls | Controls reviewed and tested; deficiencies tracked | 🟡 | 13 release gates, `scripts/ci-reports/*.json`; proof chain verification | Quarterly control review on a calendar (company) |
| CC5 Control activities | Policies turned into procedures | 🟡 | Runbooks in `docs/PRODUCTION.md`, `docs/SETUP.md` | Procedures for access review, onboarding/offboarding (company) |
| CC6.1 Logical access | Unique accounts, least privilege, MFA | 🟡 | Roles (admin, manager, engineer, auditor, viewer); SSO (SAML per workspace, Google); authenticator codes that an administrator can require; passkeys | Turn the requirement on for your own workspace |
| CC6.2–6.3 Provisioning and removal | Joiners/leavers handled; periodic access review | 🟡 | Users and roles API; every change is a proof record | Quarterly access review export (product) and procedure (company) |
| CC6.6 Boundary protection | Network controls, encryption in transit | ✅ | Internal Docker networks; loopback-only ports; HSTS and CSP in production; firewall lockdown script | — |
| CC6.7 Data in transit and at rest | TLS; encrypted backups | ✅ | TLS proxy in production; encrypted base backups and WAL to B2 with retention lock | Encrypt the PostgreSQL and ClickHouse volumes on the production host (company) |
| CC6.8 Malicious software | Endpoint protection, signed code | ✅ | Agent verifies a server signature on every job; signed agent releases; posture checks for antivirus | Code-signing certificate for installers (company) |
| CC7.1 Vulnerability management | Scanning, patching, dependency audits | ✅ | `pip-audit` (requirements and lock files), `npm audit`, SBOM (`scripts/sbom.py`), secret scan | Third-party penetration test once a year (company) |
| CC7.2–7.3 Monitoring and detection | Logs, alerts, anomaly detection | ✅ | Monitors, alert dedup, notifications; telemetry in ClickHouse | Ship ProofOS's own logs to the telemetry store (product) |
| CC7.4–7.5 Incident response | Plan, tested, lessons learned | 🟡 | Kill switch; signed evidence of every action | Written incident response plan and a yearly tabletop exercise (company) |
| CC8.1 Change management | Changes reviewed, tested, approved | ✅ | Change workflow with separation of duties; 13 release gates; signed proof of each change | GitHub branch protection with required review once CI billing is fixed (company) |
| CC9.1 Business disruption | Backups, recovery tested | ✅ | Point-in-time recovery; offsite B2; replay drill passed 18 Nov 2026 | Monthly restore drill on a schedule with results kept (company) |
| CC9.2 Vendor management | Vendors assessed | ⬜ | — | Vendor list (Backblaze, Cloudflare, hosting) with reviews (company) |

## Availability (A1)

| Criteria | ProofOS today | Gap |
| --- | --- | --- |
| A1.1 Capacity | ✅ Load test: 10,000 devices, 5,000 concurrent agents, 0 errors (`docs/FEATURE_RATINGS.md`) | Repeat on production hardware |
| A1.2 Environmental protections, backups | ✅ Backups, PITR, offsite copy | Second region or provider |
| A1.3 Recovery testing | 🟡 Drill passed once | Scheduled drills with recorded results |

## Confidentiality (C1)

| Criteria | ProofOS today | Gap |
| --- | --- | --- |
| C1.1 Identify and protect confidential data | ✅ Tenant isolation tested on every API surface, with PostgreSQL row-level security as a second barrier; credential redaction in telemetry; vault | Data classification policy (company) |
| C1.2 Disposal | 🟡 Telemetry TTL; device deletion | Customer data deletion procedure on contract end (company) |

## The path to a report

1. **Now (product):** MFA enforcement option, access-review export, ProofOS's own logs into telemetry.
2. **Month 1 (company):** name a security owner, adopt a policy set, start a risk register, list vendors.
3. **Month 2:** pick an auditor and a compliance platform; run a readiness assessment.
4. **Month 3:** SOC 2 **Type I** fieldwork (controls designed correctly at a point in time).
5. **Months 4–9:** operate the controls; SOC 2 **Type II** covers a 3–6 month observation window.

ProofOS's proof ledger is a real advantage here: most evidence an auditor asks
for (who changed what, who approved it, when) is already signed and exportable.
