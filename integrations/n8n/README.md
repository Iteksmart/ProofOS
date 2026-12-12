# ProofOS business automation with n8n and Nemotron

**ProofOS is the source of truth. n8n orchestrates. Nemotron reasons. You approve.**

n8n reaches ProofOS only through the automation API (`/v1/automation/*`). Each workflow has its own key,
limited to the scopes it needs; n8n keeps the tokens encrypted and ProofOS stores only their hashes. It reaches Nemotron only through workflow 00. No workflow can change customers,
endpoints, plans or money. Workflows read, analyse, draft, email you, and record what they did as
signed proof records (`automation.run`).

## What is running

| Workflow | When | What it does | Sends to customers? |
| --- | --- | --- | --- |
| **00 Nemotron intelligence engine** | On request (internal webhook) | Validates the task, asks Nemotron with reasoning switched off, enforces one JSON output format, retries once if the answer is unusable | No |
| **01 Sales pipeline** | Every 10 minutes | Scores each new demo request 0-100 against the ideal-customer rubric with a reason per point, drafts the first email, and drafts due follow-ups (days 2, 5, 7, 10, 14) | First email only after you approve its exact text in **Sales**; follow-ups only for leads you switch them on for; every email has your postal address and an unsubscribe link |
| **02 Weekly marketing drafts** | Mondays 9:00 | Two LinkedIn posts, two community posts, a blog outline, a comparison draft, a customer email and a demo script, built only from the live plan catalogue and approved positioning | No: emailed to you as drafts |
| **04 Customer onboarding emails** | Hourly | Fixed, reviewed setup emails to each new workspace's admin: welcome (first 2 days), install help (day 1 with no agent), offer of a screen share (day 3), next steps (after the first agent) | Yes: each template once per workspace, with an opt-out link; only workspaces created from launch on, never placeholder addresses |
| **05 Events, billing and security ops** | Every minute | Reads the ProofOS event feed (new sign-ups, payments, failed payments, cancellations, endpoints added, new security risks, paused rollouts, rollbacks, kill switch); Nemotron classifies; one digest email | No |
| **10 Infrastructure watchdog** | Every 5 minutes | Public site, database, Redis, AI bridge, email, Stripe, security monitor, disk. Emails only when something breaks or recovers (reminder every 2 h while down) | No |
| **11 CEO daily report** | Daily 8:00 | Real metrics (sign-ups, paying customers, MRR/ARR, endpoints, install rate, alerts, tickets), stalled onboarding and health, with Nemotron's summary and top five actions | No |
| **99 Automation error handler** | When any workflow fails | Emails you the workflow, execution and error; logs a `failed` run. Retries nothing | No |

Every run that does something is logged in ProofOS as an `automation.run` proof record: workflow,
execution id, the key that made the call, status (`success`, `failed`, `awaiting_approval`), **stage**, summary
and the action taken.

### Recommendation is not execution

| Stage | Who records it |
| --- | --- |
| `analysis_completed`, `recommended`, `notified` | The automation (n8n), via `/v1/automation/runs` |
| Approved | ProofOS only: an approval record by a named person |
| Executed | ProofOS only: the signed job sent to the agent |
| Verified | ProofOS only: the agent's signed result and recovery checks |

The API refuses `approved`, `executed` and `verified` from an automation, so evidence can never say an
action happened because an AI said so. An `action_id` ties an AI recommendation to the later approval.

### Keys and scopes

| Workflow | Key (n8n credential) | Scopes |
| --- | --- | --- |
| 02 Marketing | `PROOFOS_KEY_02_MARKETING` | notify, runs |
| 04 Onboarding | `PROOFOS_KEY_04_ONBOARDING` | onboarding, notify, runs |
| 05 Events | `PROOFOS_KEY_05_EVENTS` | events, notify, runs |
| 10 Watchdog | `PROOFOS_KEY_10_WATCHDOG` | health, notify, runs |
| 11 CEO report | `PROOFOS_KEY_11_CEO` | metrics, onboarding, health, notify, runs |
| 99 Errors | `PROOFOS_KEY_99_ERRORS` | notify, runs |

A key used outside its scopes gets 403 and the reason. To rotate one, generate a new token, put it in the
n8n credential and its SHA-256 in `PROOFOS_AUTOMATION_KEYS` (`name|scope+scope|sha256`, comma-separated) in
`proofos.env`, then restart the API.

### Alerts that must arrive when ProofOS is down

The watchdog (10) and the error handler (99) email you **directly through Gmail** from n8n (credential
`OWNER_EMAIL_DIRECT`, three tries), not through ProofOS, and log to ProofOS only if it is reachable. Every other
workflow emails through ProofOS.

## How it was verified (1 December 2026)

- Engine: answers in the output contract in about 8 s; refused without the internal key (403); the marketing task, the hardest, succeeded 3 of 3 after adding the reasoning switch and one retry.
- 11 CEO report: real metrics, Nemotron summary, email delivered, run logged.
- 05 events: first run delivered a classified digest; the cursor then advances so nothing is sent twice. Polled every minute.
- 04 onboarding: drafted help emails for stalled workspaces, logged as awaiting approval.
- 10 watchdog: runs clean and silent while everything is up.
- 99 errors: a deliberate failing workflow was caught, you were emailed, and the run was logged as failed (the test workflow was then switched off).
- Recreating the n8n container keeps everything: workflows, credentials and the encryption key are on the `itechsmart-suite_n8n-data` volume, and the image is pinned to 2.46.6.

## Settings (in `D:\itechsmart-rebuild\secrets\env\proofos.env`, never in workflow files)

| Setting | Purpose |
| --- | --- |
| `PROOFOS_AUTOMATION_KEYS` | Scoped keys: name, scopes and the SHA-256 of each token (the tokens themselves are only in n8n) |
| `PROOFOS_OWNER_EMAIL` | The only address automation email can go to |
| `N8N_INTERNAL_KEY` | Protects the engine webhook (credential `PROOFOS_N8N_INTERNAL`) |

The automation API is blocked on the public site (`/v1/automation/` returns 404 there); n8n uses
`http://host.docker.internal:15290` on this PC.

## Owner automation API

| Endpoint | Returns |
| --- | --- |
| `GET /v1/automation/events?after=<cursor>` | Business and security events, oldest first, with `next_cursor`. Event id = the signed proof record id (use it as the idempotency key). Test workspaces skipped unless `include_test=true` |
| `GET /v1/automation/metrics` | Workspaces, sign-ups (24 h, 7 d), paying customers, past due, MRR/ARR, endpoints, install and conversion rates, alerts, tickets |
| `GET /v1/automation/onboarding` | Each workspace's milestones (workspace, subscription, first agent, five online, inventory, patch assessment, security review), stalled flag and next step |
| `GET /v1/automation/health` | Database, Redis, AI bridge, email, Stripe, security monitor, disk |
| `POST /v1/automation/notify` | Emails the owner only (60 an hour) |
| `POST /v1/automation/runs` | Records an automation run as a signed proof record |

## Failure and recovery tests (1 December 2026)

| Scenario | What happened | Result |
| --- | --- | --- |
| A workflow fails | Error handler emailed you directly through Gmail and logged the failure with its own key | Passed |
| ProofOS API stopped | Watchdog detected it and Gmail accepted the alert (250 OK); ProofOS restarted cleanly | Passed |
| Nemotron unavailable (engine offline) | CEO report still sent with every number and said "Nemotron was unavailable" | Passed |
| Nemotron returns unusable text | Engine retries once; the hardest task then succeeded 3 of 3 | Passed |
| n8n restarted | Event cursor survived and continued, so nothing is lost or repeated | Passed |
| n8n container recreated | Workflows, keys and encryption key survived on the volume | Passed |
| Duplicate or replayed events | Feed is cursor-based with the proof id as event id; the cursor is saved only after the digest is sent | Passed (API tests) |
| Malformed request / unknown task / wrong key | 422 / 400 with the reason (no alert: rejecting bad input is correct behaviour) / 403 | Passed |
| Wrong or missing API token, key outside its scope | 401 / 403 | Passed |
| ProofOS down while events are pending | Events workflow fails, error handler alerts you, cursor is not advanced; events are delivered after recovery | Passed by design (cursor verified) |
| Gmail itself down | Alerts retry three times, then cannot be delivered | **Gap:** add a second channel (SMS, Telegram or ntfy) |
| Workflow interrupted mid-run | Next scheduled run repeats it; the events cursor moves only at the end, so at worst a digest is sent twice, never lost | By design |

## Changing or adding workflows

Workflows are generated from `build_workflows.py`, so they stay consistent (shared credentials,
engine, error handler, run logging). After editing:

```
python integrations/n8n/build_workflows.py
docker cp integrations/n8n/workflows/. suite-n8n:/tmp/pfwf/
docker exec -u root suite-n8n chown -R node /tmp/pfwf
docker exec suite-n8n n8n import:workflow --separate --input=/tmp/pfwf
docker exec suite-n8n n8n publish:workflow --id=<workflow id>     # importing unpublishes; publish each again
docker restart suite-n8n
```
From Git Bash, set `MSYS_NO_PATHCONV=1` first. Run one by hand:
`docker exec -e N8N_RUNNERS_BROKER_PORT=5691 -e N8N_PORT=5699 suite-n8n n8n execute --id=<id>`.
Edits made in the n8n editor are overwritten by the next import; make lasting changes in the script.

## Backups

A workflow export alone is not a backup; the credentials need the encryption key in `config`.
Back up the whole volume:
```
docker run --rm -v itechsmart-suite_n8n-data:/d -v D:/itechsmart-rebuild/backups/n8n:/b alpine tar czf /b/n8n-$(date +%Y%m%d).tgz -C /d .
```
Snapshots from today are in `D:\itechsmart-rebuild\backups\n8n\`.

## Deliberately not automated (and why)

| Blueprint item | Status | Why |
| --- | --- | --- |
| 01 Lead generation by scraping directories and LinkedIn | Not built | Scraping LinkedIn breaks its terms; scraped contact lists create legal risk. Add leads you collect yourself or from opt-in forms as ProofOS **Customers**, and the CEO report can track them |
| 03 Automatic sales emails | Not built | Cold email must meet CAN-SPAM (postal address, working unsubscribe, prompt opt-out) and sends in your name. Next step: an approval queue where you click to send each drafted email |
| 07 Billing automation in n8n | Covered in ProofOS | ProofOS already verifies Stripe signatures, uses event ids and fetches the subscription before changing access; n8n only reports billing events (05) |
| 08 AI support replies to customers | Not built yet | Needs a support inbox connection and strict per-tenant context; drafts for approval first |
| 09 Monthly compliance evidence reports | Not built yet | ProofOS already generates reports; next step is scheduling and emailing them per customer, after you approve the format |
| 12 Owner command centre (chat) | Not built yet | Next step: a webhook you call from your phone that runs the CEO report on demand |
| Any AI-triggered change to endpoints, money or customers | Never automatic | Approvals stay in ProofOS (staged rollouts, rollback, privileged access, kill switch) |

## Known limits

- n8n, Nemotron and ProofOS all run on this PC. If it goes down, the watchdog goes down with it. Add an external uptime monitor (for example a free UptimeRobot check on `https://proofos.itechsmart.dev/health`) that emails or texts you.
- Workflow 04 drafts emails using the workspace name and admin email; nothing reaches customers until you send it.
- Nemotron's classifications and summaries are suggestions. The numbers in the reports come from the database.
