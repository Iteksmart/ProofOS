# Nemotron product review (2026-12-12)

Nemotron was given the ratings, build list and pricing facts and asked six questions. Its answers are condensed here and
checked against what is actually built. Treat it as a second opinion, not a verdict.

## Gaps that most block an MSP switch (agreed)
1. No SOC 2, one server, scale proven only in simulation. Fix: the 90-day validation program, then an audit.
2. Backup lacks image-level/bare-metal and Microsoft 365. Fix: M365 connector first.
3. Network monitoring lacks SNMP traps and NetFlow, and has not run on real switches.
4. Agent needs a private Python runtime; no signed single-binary MSI/pkg.
5. Phone app is a PWA only (no app-store build).
6. Continuum has no automated restore onto standby, failover or replication.
7. Auto-fix playbook list is short (no service restarts).
8. Sales email blocked until a postal address is set; billing not yet rehearsed with a real card.

## Where ProofOS can be clearly better (not just equal)
- **Proof ledger:** one-click Proof Export plus a public verification page so an auditor can check a chain with no login.
- **Vybe:** after a resolved ticket, propose a reusable playbook (script, approval rule, rollback) that proof-signs each run.
- **Continuum:** a failed drill or readiness drop opens a ticket with the signed evidence attached.
- **Auto-fix:** a monthly effectiveness report per playbook (success, failure, rollback) usable as an SLA appendix.
- **Free tier:** include proof, Vybe and drills, and show real usage value in the calculator near the 25-endpoint limit.
- **Threat defence:** rules plus Nemotron second opinion with guarded, undoable containment.

## Missing integrations, by demand
Critical: ConnectWise Manage, Autotask (no connectors). High: Microsoft 365, Entra ID/Intune, IT Glue/Hudu, Huntress,
SentinelOne, CrowdStrike. Medium: QuickBooks/Xero, Teams/Slack, Zapier, Pax8.

## Pilot readiness (14 days)
No importer from NinjaOne/ConnectWise exists yet. Needed: import tool, parallel-run guide, success metrics (deployment
time, agent reliability, patch success, alert accuracy, recovery time).

## Toughest objections and evidence needed
Immaturity (uptime report, pen test), backup completeness, manual DR, AI safety (attack-simulation results, ledger of
automatic actions), Python agent, unproven network gear, telemetry poisoning, unproven billing.

## 90-day roadmap
1. Days 1-30: move off the single PC, outside uptime monitor, off-site DB backups with a tested restore, validate on real
   hardware (iDRAC/iLO, a switch, S3 restore), postal address and a real-card test.
2. Days 31-60: independent pen test and ledger verification, signed MSI/pkg agent, switch validation.
3. Days 61-90: 3-5 supervised pilot MSPs with measured case studies; scope (do not promise) image backup, M365, traps,
   NetFlow, failover, SOC 2.

## Corrections to Nemotron
- It called remote power "not yet shipped"; it is shipped (agent 2.6.2) but not yet run on real iDRAC/iLO hardware.
- Its "smallest build" effort sizes are rough guesses.
