# ProofOS go-live checklist

What is in place, what only the business owner can do, and the exact settings for each.
Tick items as they are done. Nothing here should be pasted into chat: secrets go into
`D:/itechsmart-rebuild/secrets/env/proofos.env` (or your production secret store).

## Done in the product

- [x] Plans and prices: Community (free, 25 endpoints), Essentials $3, Professional $5, Assured $7.50 per endpoint per month; $99 minimum; volume discounts; annual = 10 months; 5% renewal cap.
- [x] Endpoint counting: usage banner near the limit; registering past the limit opens the upgrade window.
- [x] Upgrade window: shows the price for the customer's endpoint count, monthly or yearly, and sends them to Stripe's hosted checkout (or files an upgrade request when payment is off).
- [x] Stripe: checkout sessions, signed webhooks (5-minute replay window), plan change on payment, past-due flag on a failed card, back to Community on cancellation. Every step is a signed proof record.
- [x] Licenses: after payment ProofOS asks the iTechSmart license server for a signed license; self-hosted customers paste a license under Admin → Plan and it is verified offline. Expired licenses drop to Community; revoked ones are refused when the server is reachable.
- [x] License server secured: admin token for issuing and revoking, Ed25519-signed licenses, loopback-only port, licenses and signing key on a persistent folder (`D:/itechsmart-rebuild/license-server`).
- [x] 14 release gates (tests, migrations, audits, SBOM, end-to-end).

- [x] Stripe products in the live itechsmart.dev account (30 Nov 2026): ProofOS Essentials `prod_Vj9VLcld6oRdvk`, Professional `prod_Vj9VodPJ1K3W5X`, Assured `prod_Vj9VT36wlhDtGx`, each with per-endpoint monthly and yearly prices (lookup keys `proofos_<plan>_monthly` / `_yearly`). Checkout charges the ProofOS quote against these products.

## Only you can do (in this order)

1. **Stripe account.** Done: itechsmart.dev is verified with charges and payouts on. Check the legal entity under Settings → Business (it currently reads as a sole proprietorship, "Insight Warehouse") matches the company that sells ProofOS.
2. **Stripe key.** In Stripe → Developers → API keys, create a *restricted* key (write: Checkout Sessions; read: Customers, Subscriptions, Products, Prices) and put it in `proofos.env` yourself:
   `STRIPE_SECRET_KEY=rk_live_...`. Rehearse first in a Stripe sandbox if you can.
3. **Stripe webhook.** Stripe → Developers → Webhooks → Add endpoint:
   `https://<your ProofOS domain>/v1/plans/stripe/webhook`, events `checkout.session.completed`,
   `invoice.paid`, `invoice.payment_failed`, `customer.subscription.deleted`. Copy its signing secret into
   `STRIPE_WEBHOOK_SECRET=whsec_...`.
4. **Domain and TLS.** Point a domain (for example `app.itechsmart.dev`) at the server through your TLS proxy, and set `WEB_URL=https://app.itechsmart.dev` so Stripe sends customers back to the right place.
5. **Hosted defaults.** For the hosted service set `PROOFOS_DEFAULT_PLAN=community` (new sign-ups start free) and `PROOFOS_PLATFORM_ADMINS=<your operator email>`.
6. **Passwords.** Replace the development defaults: `POSTGRES_PASSWORD`, `CLICKHOUSE_PASSWORD`, `JWT_SECRET`, and the suite's `LICENSE_SERVER_SECRET_KEY` and Postgres fallback password in `C:\rebuild\iTechSmart-Suite\docker-compose.yml`.
7. **Back up the license signing key.** `D:/itechsmart-rebuild/license-server/license-signing.key` signs every license. Copy it to your password manager or offline storage. Losing it means every customer needs a new license; leaking it means anyone can make licenses.
8. **Legal pages.** Terms of service, privacy policy and a data processing agreement, linked from sign-up and checkout. Stripe requires a refund policy on file.
9. **Rehearse a sale** with Stripe test mode: sign up a new workspace, add 26 endpoints, pay with card `4242 4242 4242 4242`, confirm the plan changes and a license appears under Admin → Plan, then cancel the subscription in Stripe and confirm the workspace returns to Community.
10. **Switch to live keys** and repeat step 9 with a real card for one endpoint, then refund it.

## Before the first enterprise deal

- SOC 2 readiness steps in `docs/SOC2_READINESS.md` (security owner, policies, auditor).
- Load test on server hardware (`scripts/load_test.py`).
- Run the iTechSmart suite with its ports on loopback only (the firewall lockdown script) — many suite services still listen on all interfaces.

## Settings reference

| Setting | Where | Purpose |
| --- | --- | --- |
| `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` | proofos.env | Turns on "Pay and upgrade" |
| `PROOFOS_DEFAULT_PLAN` | proofos.env | Plan for new workspaces (`community` for hosted) |
| `PROOFOS_PLATFORM_ADMINS` | proofos.env | Who may change any workspace's plan by hand |
| `PROOFOS_LICENSE_SERVER_URL`, `PROOFOS_LICENSE_ADMIN_TOKEN` | proofos.env (already set) | Issue licenses after payment |
| `PROOFOS_LICENSE_PUBLIC_KEY` | optional | Pin a different license-server key |
| `LICENSE_ADMIN_TOKEN` | license-server.env (already set) | Protects issuing and revoking |
