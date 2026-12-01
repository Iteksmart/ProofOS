# ProofOS production readiness and go-to-market plan

1 December 2026. Readiness is scored from what was tested on the live site today; the plan is our
recommendation, not market data. Pricing reference points come from the value calculator's sources.

---

## Part 1. Production readiness score

**Overall: 7.8 / 10. Ready for a soft launch with early customers (small businesses and MSPs).
Not yet ready for enterprise procurement.** With the five owner tasks from today done, it becomes **8.3**.

| Area | Score | Evidence | To raise it |
| --- | :-: | --- | --- |
| Product features | 8.5 | Every area 7 or higher except scale; 204 API tests, 23 browser tests | Customer feedback |
| Testing and release process | 8.5 | 13 release gates, live smoke test (25 checks) | Run the gates in GitHub CI |
| Security of the platform | 8 | Production mode, signed commands, per-endpoint secrets, encrypted vault and connectors, tenant isolation tested, CSP, hidden API docs | Third-party penetration test |
| AI (Nemotron) | 8 | 24/7 monitoring live: 9 workspaces reviewed, all by Nemotron | Track accuracy over time |
| Agent deployment | 8 | Bulk enrollment proven with a real agent through the public address | Signed Windows MSI and macOS pkg (removes the Python requirement) |
| Billing | 7.5 | Live checkout, webhooks, growth with endpoints | **Your practice sale today** |
| Website and sales material | 8 | Home, pricing, value calculator, legal pages, deployment guide | Screenshots or a 2-minute demo video, first customer story |
| Operations (backups, monitoring of ProofOS itself) | 7 | Daily encrypted off-site backups, restore drill passed | **Backblaze 30-day rule**; uptime monitor and status page |
| Email | 5 | Configured for Gmail | **Your Google app password** (then 8); a domain address later |
| Legal | 6.5 | Terms, privacy, refunds, DPA live | **Lawyer review today** (then 8) |
| Scale and resilience | 6 | 10,000 simulated devices on one PC | Second server, database replica, failover test |
| Certifications and references | 2 | SOC 2 readiness map | Customers first, then a SOC 2 Type I |

**Biggest risk to watch:** everything runs on one PC behind one Cloudflare tunnel. A power cut, Windows
update reboot or disk failure takes the service down for every customer. Before passing roughly 20 paying
customers, move to a cloud server (or two) with an uptime monitor. Budget: about $40–150 a month.

---

## Part 2. Go-to-market strategy

### 2.1 Who to sell to first

| Segment | Why they buy | Where they are |
| --- | --- | --- |
| **1. Small MSPs (1–15 technicians, 200–3,000 endpoints)** | Paying per technician for RMM + PSA hurts; they need proof for clients and cyber insurers | MSP communities (r/msp, MSPGeek, Pax8 and TruMethods groups), local IT associations |
| **2. Internal IT at regulated small and mid-sized businesses (50–1,000 staff)** | Audits (HIPAA, SOC 2, CMMC, PCI) and cyber-insurance questionnaires need evidence | Healthcare practices, accounting and law firms, defence subcontractors, credit unions |
| **3. Veteran-owned and government-adjacent buyers** | iTechSmart is veteran-owned; set-aside programmes and trust | SAM.gov registration, VetBiz, local SBA offices, prime contractors' supplier programmes |

Start with segment 1: MSPs bring many endpoints per sale, decide quickly and talk to each other.

### 2.2 Positioning

**One line:** *Run every endpoint. Prove every action.*

**Against Atera, NinjaOne, N-able, Kaseya:** the same RMM, patching and service desk, priced per endpoint with
no per-technician fees, plus what they do not have: a signed, tamper-evident record of every action, AI that
watches security 24/7 but never changes anything without approval, and staged rollouts that roll back.

**Proof points to use:** free for 25 endpoints; staged rollouts with automatic pause and one-click rollback;
actively exploited vulnerabilities first (CISA list); evidence an auditor can verify independently.

### 2.3 Offers

1. **Free Community (25 endpoints):** the hook. No card.
2. **Founding partner programme (first 10 MSPs):** 30% off for the first 12 months in exchange for weekly
   feedback calls, a case study and a reference call. Creates the customer stories the website lacks.
3. **"Prove it" audit pack (fixed fee, about $1,500–3,000):** we deploy ProofOS for a regulated business and hand
   over its first compliance evidence report. Gets paid work in the door while subscriptions build.
4. **Annual billing:** 12 months for the price of 10 (already in the product).

### 2.4 Channels, in order

**Weeks 1–2: launch quietly, get 3 design partners**
- Practice sale; fix whatever breaks. Email working. Lawyer-reviewed terms.
- Personal outreach to 30 MSP owners and IT managers you know or can reach on LinkedIn: a short note, the free link and an offer of a 20-minute screen share.
- Record a 2-minute demo: install the agent, roll out an update, roll it back, show the proof record.

**Weeks 3–6: content and communities**
- Two posts a week on LinkedIn and in MSP communities. Teach, do not pitch: "how to prove patching to a cyber insurer", "why we roll out updates in rings", "the CISA exploited list and why it beats CVSS".
- One comparison page per competitor ("ProofOS vs Atera") with an honest feature and price table.
- List on G2, Capterra and the Microsoft and Google marketplaces where possible; ask design partners for reviews.

**Weeks 7–12: partnerships and paid tests**
- Distributors and marketplaces for MSP tools (for example Pax8) and cyber-insurance brokers, who want clients with evidence.
- Small paid tests: Google Search on "Atera alternative", "NinjaOne pricing", "RMM per endpoint" ($500–1,000 a month cap; measure cost per sign-up and per paying customer).
- Webinars with a compliance consultant: "Evidence your auditor will accept".

### 2.5 Sales process

1. Sign-up (self-serve) → welcome email with the Deployment Guide (send it by hand at first; automate once email is live).
2. Day 2: personal email from you: "Did the agent install? Want 20 minutes to set up patching?"
3. Day 7: value calculator with their numbers → proposal.
4. Pilot: 14 days on their real endpoints; success criteria agreed up front (all endpoints online, one patch cycle, one rollout).
5. Close: annual plan with the founding-partner discount, or monthly.

Use ProofOS itself as the CRM to start (Customers, contacts, contracts). Track: sign-ups, agents installed in 48 hours, pilots, paying customers, endpoints under management, monthly recurring revenue.

### 2.6 Targets for the first 90 days

| Metric | Day 30 | Day 60 | Day 90 |
| --- | :-: | :-: | :-: |
| Free sign-ups | 25 | 75 | 150 |
| Workspaces with agents installed | 10 | 30 | 60 |
| Paying customers | 2 | 6 | 12 |
| Endpoints under paid plans | 300 | 1,200 | 3,000 |
| Monthly recurring revenue | $1,000 | $4,500 | $12,000 |

These assume about 10 hours a week of outreach and content from the founder. MRR at day 90 is roughly 3,000
endpoints at an average of $4.

### 2.7 What to build next, driven by sales

1. Signed Windows MSI and macOS pkg installers (removes "install Python first", the biggest deployment friction).
2. A cloud server and status page (trust and uptime).
3. Self-service billing portal (change card, cancel) through Stripe.
4. Per-tenant single sign-on settings, so each client uses its own Microsoft Entra or Google sign-in.
5. SOC 2 Type I once there are 5–10 paying customers.

---

## Part 3. Today's owner checklist

- [ ] Google app password into `proofos.env` (`SMTP_PASSWORD=`), then tell Claude to send a test email
- [ ] Sign in to Backblaze in the open Chrome tab so the 30-day deletion rule can be added
- [ ] Lawyer review of the four legal pages
- [ ] Practice sale with a real card, then refund it
- [ ] Stripe business name (later)
