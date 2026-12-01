# ProofOS go-live checklist

What is in place, what only the business owner can do, and the exact settings for each.
Tick items as they are done. Nothing here should be pasted into chat: secrets go into
`D:/itechsmart-rebuild/secrets/env/proofos.env` (or your production secret store).

Last checked: 1 December 2026.

## Done

- [x] Plans and prices: Community (free, 25 endpoints), Essentials $3, Professional $5, Assured $7.50 per endpoint per month; $99 minimum; volume discounts; annual = 10 months; 5% renewal cap.
- [x] Endpoint counting: usage banner near the limit; on Community, registering past 25 opens the upgrade window.
- [x] **Billing grows with endpoints**: on a paid plan, an endpoint registered beyond the subscription raises the Stripe subscription (same quote rules, prorated, monthly or yearly kept) and is recorded as `plan.endpoints_added`. If Stripe refuses, the upgrade prompt appears instead. Subscriptions are never lowered automatically. The Stripe key has Subscriptions write for this.
- [x] **Production mode** (`ENV=production`): every production check passes (strong JWT secret, full 64-character proof seed with the same signing key, random agent token, 48-character PostgreSQL and ClickHouse passwords in `infra/.env`, HTTPS web, CORS and Google redirect addresses). Existing proof records still verify.
- [x] Upgrade window: price for the customer's endpoint count, monthly or yearly; Stripe hosted checkout (or an upgrade request when payment is off).
- [x] Stripe handling in ProofOS: checkout sessions, signed webhooks (5-minute replay window), plan change on payment, past-due flag on a failed card, back to Community on cancellation. Every step is a signed proof record.
- [x] Stripe products in the live itechsmart.dev account: Essentials `prod_Vj9VLcld6oRdvk`, Professional `prod_Vj9VodPJ1K3W5X`, Assured `prod_Vj9VT36wlhDtGx`, each with monthly and yearly per-endpoint prices.
- [x] **Stripe webhook created in the live account** (`we_1UhicWGLNGlMTrpjqd1YiEcJ`) for `https://proofos.itechsmart.dev/v1/plans/stripe/webhook`, events `checkout.session.completed`, `invoice.paid`, `invoice.payment_failed`, `customer.subscription.deleted`. Its signing secret is in `proofos.env` as `STRIPE_WEBHOOK_SECRET` and loaded by the API.
- [x] **DNS for `proofos.itechsmart.dev` points at the tunnel** (done by the owner). Verified over the internet: a Stripe event signed with the real secret is accepted, a forged one refused.
- [x] **Agents reach this server from anywhere** at `https://proofos.itechsmart.dev`: agent download, check-in, inventory, jobs, results and the live push channel are public; nothing else is. Verified with a real agent through Cloudflare: enrolled, pinned the server key, live connection, ran a signed command. `PROOFOS_AGENT_URL` makes the console's install commands use this address.
- [x] **ProofOS app is public** at `https://proofos.itechsmart.dev` (sign-up, sign-in, console, agents, Stripe webhook). `C:\rebuild\iTechSmart-Suite\nginx\conf.d\proofos.conf` proxies it; `/docs`, `/redoc` and `/openapi.json` return 404. The visitor address Cloudflare verified (`CF-Connecting-IP`) is passed on, and the web container has a fixed address (`PROOFOS_WEB_PROXY_IP`, default 172.31.240.10) that the API trusts, so login rate limits apply per visitor. `WEB_URL` and `CORS_ORIGINS` point at this address.
- [x] **Homepage** at `https://proofos.itechsmart.dev/` (what ProofOS is, features, pricing, FAQ); the console is at `/app`, and reset, SSO and checkout links point there.
- [x] **Value calculator** public at `https://proofos.itechsmart.dev/value.html`, linked from the sign-in page.
- [x] **Stripe API key**: restricted key "ProofOS checkout" (Checkout Sessions write; Customers, Subscriptions, Products, Prices read) in `proofos.env` as `STRIPE_SECRET_KEY`. Verified: reads prices and creates a live Checkout session.
- [x] Licenses: signed by the iTechSmart license server after payment; self-hosted customers paste one under Admin → Plan (verified offline; revocation checked online). Expired licenses drop to Community.
- [x] License server secured: admin token, Ed25519-signed licenses, loopback-only port, persistent store.
- [x] Connectors: ServiceNow, Jira, Slack, Teams, PagerDuty (both ways), Terraform, Ansible (proven with a real playbook), AWS, Azure, Google Cloud.
- [x] 14 release gates (tests, migrations, audits, SBOM, end-to-end).

## Only you can do (in this order)

1. ~~DNS for `proofos.itechsmart.dev`~~ Done.
2. ~~Stripe API key~~ Done (restricted key "ProofOS checkout").
3. ~~Publish the ProofOS app~~ Done (`https://proofos.itechsmart.dev`, `WEB_URL` set).
4. ~~Hosted defaults~~ Done (`PROOFOS_DEFAULT_PLAN=community`, platform admin set).
5. ~~**Email.**~~ Done: Gmail (`smtp.gmail.com`, port 587, iteksmart@gmail.com, app password in `proofos.env`). Test email and a real password-reset email sent on 1 December 2026. Gmail allows about 500 emails a day; move to a domain address and a sending service as volume grows.
6. **Stripe account details.** The legal entity reads as a sole proprietorship, "Insight Warehouse". Make sure it matches the company selling ProofOS. Consider turning on Stripe Tax (prices are set tax-exclusive) and the Customer Portal so customers can change cards and cancel themselves.
7. **Passwords.** ProofOS done (PostgreSQL, ClickHouse, JWT). Still to do: the suite's `LICENSE_SERVER_SECRET_KEY` and Postgres fallback password. If Google sign-in is used, add `https://proofos.itechsmart.dev/v1/sso/google/callback` as a redirect URI in Google Cloud.
8. **Back up the license signing key** `D:/itechsmart-rebuild/license-server/license-signing.key` to offline storage.
9. **Legal pages.** Live: /terms.html, /privacy.html, /refunds.html, /dpa.html (generated by `scripts/legal_pages.py`; edit there and rerun). Details filled: iTechSmart Inc., Delaware corporation headquartered in Georgia; Delaware law; iteksmart@gmail.com; 706-250-1690; servers in the US; Backblaze listed for encrypted backups. Still to do: add a street address if wanted, name the email provider once chosen, add a B2 lifecycle rule so off-site backups are deleted after 30 days (the policy says so), and have a lawyer review all four pages before taking payments.
10. **Rehearse a sale.** With a real card for one endpoint: sign up, add 26 endpoints, pay, confirm the plan changes and a license appears under Admin → Plan, add one more endpoint and confirm Stripe shows the prorated increase, then cancel in Stripe and confirm the workspace returns to Community. Refund the charge.

## Sales and onboarding automation

- [x] Book a demo form on the homepage; leads scored by Nemotron; first email approved by you in **Sales**; follow-ups optional per lead; unsubscribe and onboarding opt-out links work.
- [x] Onboarding emails to new workspaces (from `PROOFOS_ONBOARDING_EMAILS_SINCE`), each template once.
- [ ] **Postal address for sales email.** Set `PROOFOS_POSTAL_ADDRESS` in `proofos.env` (a street address or PO box) and restart the API. Until then sales email stays paused (US CAN-SPAM).

## Connector secrets you add when you connect each service

| Connector | What you paste into ProofOS (Integrations → Connectors) |
| --- | --- |
| ServiceNow | Instance address, integration user and password (or OAuth token); store the ProofOS inbound token in a ServiceNow system property |
| Jira | Site, project key, account email and API token; the inbound token goes in the Jira webhook URL |
| Slack / Teams | The incoming or Workflows webhook URL |
| PagerDuty | Events API v2 integration key; after creating the v3 webhook, **Add signing secret** with the secret PagerDuty shows |
| Terraform | Use the connector's inbound token as the run task's HMAC key |
| Ansible | Set `PROOFOS_URL`, `PROOFOS_CONNECTOR_ID`, `PROOFOS_CONNECTOR_TOKEN` where Ansible runs |
| AWS / Azure / GCP | A read-only key (see `integrations/README.md` for least privilege) |

Connectors that call ProofOS (ServiceNow, Jira, PagerDuty, Terraform) use `https://proofos.itechsmart.dev`.

## Before the first enterprise deal

- SOC 2 readiness steps in `docs/SOC2_READINESS.md` (security owner, policies, auditor).
- Load test on server hardware (`scripts/load_test.py`).
- Run the iTechSmart suite with its ports on loopback only (the firewall lockdown script); many suite services still listen on all interfaces.
