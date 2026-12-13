# Nemotron competitive review, second pass (13 December 2026)

Model: nvidia/nemotron-3.5-super-vl-120b-a12b, served by NVIDIA through the local bridge. It was given a factual brief of
what is built and not built. Its claims about competitors are **not verified**; check them before using them in sales.

## Gaps it says competitors cover, checked against our code

| Nemotron's gap | Actual position | What closes it |
| --- | --- | --- |
| Signed, auto-updating MSI/pkg agent | Python agent updates itself; one-file build does not, and nothing is code-signed | Code-signing certificate |
| SOC 2 | Missing | Auditor and money |
| EDR integrations (Huntress, SentinelOne, CrowdStrike) | Missing | Vendor accounts |
| Image / bare-metal backup | Missing | Large build, test hardware |
| QuickBooks / Xero | **Partly exists:** invoice CSV export for both; no live sync | Sandbox accounts |
| Teams / Slack notifications | **Already built** (alerts and urgent tickets) | Nothing; show it on the website |
| IT Glue / Hudu | Missing | Vendor account |
| App-store apps | Phone web app only | Developer accounts |
| Validated network gear | Built, never run on real gear | Switches and routers |
| Uptime SLA, more than one region | One server | Infrastructure spend |

## Where it says we can win
1. Proof of work a client can check: the signed ledger, public receipts and outside timestamps.
2. Free up to 25 endpoints as the way in.
3. One price covering RMM, help desk, network monitoring, backup and recovery drills, with no per-technician fee.
4. Playbooks and approval-gated fixes with a record of every run.
5. A "ransomware readiness" service: containment, readiness scores and approved restore to a standby.

## Its build-next list, checked
| Item | Verdict |
| --- | --- |
| Self-update for the one-file Windows agent | Real gap, buildable |
| MSI installer | Real gap; needs a packaging tool download, unsigned until there is a certificate |
| Internal signing certificate | Skip: Windows would not trust it |
| Ticket import dry run, knowledge search, offline-endpoint alerts, playbooks, role tests | **Already built** |

## It says to stop
SOC 2 preparation, image backup, app-store apps, Entra/Intune, live accounting sync and multi-region work until there are
customers, money and test accounts. It also advises against more chat connectors, but Teams and Slack already exist.

## Recommendation (Claude, not Nemotron)
1. **Build a per-client readiness report**: one page per customer with patch state, backup and restore-test results,
   recovery readiness, threats handled and the signed receipts behind each. It turns items 1 and 5 above into something an
   MSP can hand a client, and needs no outside account. Competitors have client reports; signed evidence is our difference.
2. Add self-update to the one-file agent.
3. Before more features, run one feature against a real system. Telemetry was broken on Windows while every test passed.
