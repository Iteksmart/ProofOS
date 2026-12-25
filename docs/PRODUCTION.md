# Production runbook

ProofOS is designed to run multi-tenant in production. This doc is the checklist
for a hardened deployment. The API **fails closed** at startup if a required
production secret is missing or weak.

## 1. Secrets (fail-closed)

Create a `.env` with these values (all REQUIRED in production):

```ini
ENV=production

# Random >=32 chars, not a placeholder
JWT_SECRET=<openssl rand -hex 32>

# 64 hex chars (32 bytes) — the Ed25519 proof-signing key seed.
# Generate with: python -c "import secrets; print(secrets.token_hex(32))"
PROOF_SIGNING_SEED_HEX=<64 hex chars>

# Shared secret agents present as X-Agent-Token / Authorization: Bearer

# Disable unauthenticated first-run bootstrap after you have an admin
ALLOW_BOOTSTRAP=false

DATABASE_URL=postgresql+psycopg://proofos:<64-hex-character-password>@postgres:5432/proofos
POSTGRES_USER=proofos
POSTGRES_PASSWORD=<64-hex-character-password>
POSTGRES_DB=proofos
REDIS_URL=redis://redis:6379/0
CORS_ORIGINS=https://proofos.example.com
WEB_URL=https://proofos.example.com
# Leave empty for the same-origin web/API proxy in the production Compose stack.
VITE_API_URL=
# If Google SSO is enabled, register this exact URL in Google Cloud.
GOOGLE_REDIRECT_URI=https://proofos.example.com/v1/sso/google/callback
# Pin to a reviewed MeshCentral release tag or image digest before production.
MESHCENTRAL_IMAGE=<reviewed-image-tag-or-digest>
```

On startup the API runs `Settings.validate_production()` and refuses to serve if
`JWT_SECRET` is weak or `PROOF_SIGNING_SEED_HEX` is unset/short. Production also rejects SQLite, weak PostgreSQL
passwords, wildcard or non-HTTPS browser origins, non-HTTPS `WEB_URL`, unsupported
JWT algorithms, incomplete Google OAuth credentials, and non-HTTPS Google callbacks.
The API docs and OpenAPI schemas for both API services are disabled in production.
This is intentional — no silent weak-secret deployment.
The standalone proof service also validates the signing seed and JWT secret and
requires a valid control-plane JWT on every proof data endpoint. Both services must
share the same JWT settings.
Use `infra/docker-compose.production.yml` with the base Compose file. It forces
production mode, requires the core secrets, and keeps bootstrap disabled by
default. The API will fail closed if the supplied secrets or URLs are weak.

## 2. First-run bootstrap

For the one-time first workspace only, temporarily set `PROOFOS_ALLOW_BOOTSTRAP=true`
in the shell running Compose. The production overlay otherwise forces bootstrap off:

```powershell
$env:PROOFOS_ALLOW_BOOTSTRAP = "true"
docker compose -f infra/docker-compose.yml -f infra/docker-compose.production.yml up -d --build
Remove-Item Env:PROOFOS_ALLOW_BOOTSTRAP
curl.exe -X POST https://proofos.example.com/v1/auth/bootstrap `
  -H "Content-Type: application/json" -d '{"name":"Your Org"}'
```

This creates a brand-new org plus `admin-<id>@proofos.dev` and returns a **random one-time
`initial_password`**. Existing workspace names are rejected and never return an admin token.
Sign in with the bootstrap token, set a private password in **Admin → My sign-in password**,
save the credentials securely, and keep `PROOFOS_ALLOW_BOOTSTRAP` unset before restarting. Subsequent
orgs/users are created through the authenticated `POST /v1/auth/orgs` and
`POST /v1/auth/users` (admin/manager).

## 3. Deploy

```powershell
docker compose -f infra/docker-compose.yml -f infra/docker-compose.production.yml config --quiet
docker compose -f infra/docker-compose.yml -f infra/docker-compose.production.yml up -d --build
# api :8000 · proof :8113 (internal only) · web :5280 (nginx, PROOFOS_WEB_PORT) · postgres :5432 · redis :6379
```

- The production overlay fails at configuration time if required secrets or the
  MeshCentral image pin are missing; the API/proof startup checks reject weak values.
- `postgres`/`redis` have healthchecks and live on a data-only network; the browser
  network contains only the web proxy and API. Core services restart automatically.
- The API, proof service, database, Redis, and MeshCentral ports bind to loopback
  by default. Put a TLS terminator on the host or explicitly bind only to a
  protected private interface.
- The API applies Alembic migrations before it serves traffic. The standalone
  proof service uses the ledger table managed by the API migrations and will fail
  startup if it is missing.
- The web image is a multi-stage build. Nginx serves static assets and proxies
  `/v1/*`, `/v1/ws/*`, `/health`, and `/ready` to the API. Keep `VITE_API_URL` empty so
  browser requests and WebSockets stay same-origin; this avoids baking a
  developer's `localhost` address into a public build.
- Configure the outer TLS proxy to route the full host to web port 5280 (PROOFOS_WEB_PORT), permit
  WebSocket upgrades, replace any client-supplied `X-Forwarded-For`, and set
  `X-Forwarded-For` / `X-Forwarded-Proto` itself. The API trusts only the web
  proxy's configured private IP (`PROOFOS_WEB_PROXY_IP`). Change the default
  Compose subnet/IP together if it conflicts with your network.
- Containers run as a non-root user with `HEALTHCHECK`s.

The web proxy exposes the database-aware API health at `https://proofos.example.com/health`, and
`https://proofos.example.com/ready`, which also fails when the schema version is wrong or Redis is away.
Addresses the site does not have return 404: plain JSON under `/api`, `/v2` and similar, a short page elsewhere.
A new page that the app itself serves must be added to the list in `apps/web/nginx.conf`
(`python scripts/web_routes_check.py` checks every address against the real image).

### Metrics

`GET /metrics` on the API port gives request counts and times by route, dependency state, computers by status, unfinished
script runs, unacknowledged alerts, and when each background job last ran. Totals cover all API processes. The web proxy
answers 404 for it on purpose, so scrape the API directly. It needs an automation key with the `health` scope: put
`prometheus|health|<SHA-256 of a long random token>` in `PROOFOS_AUTOMATION_KEYS`, and the token itself in Prometheus:

```yaml
scrape_configs:
  - job_name: proofos
    authorization: { credentials_file: /etc/prometheus/proofos.token }
    static_configs: [{ targets: ["127.0.0.1:8000"] }]
```

Worth an alert: `proofos_dependency_up == 0`; `rate(proofos_http_requests_total{status=~"5.."}[5m]) > 0`; and
`time() - proofos_background_job_last_run_timestamp_seconds{job="monitors"} > 300`.
The API sets `Strict-Transport-Security` only when `ENV=production`. MeshCentral's
web and agent ports are loopback-bound by default; publish the agent port only on
the protected interface required by your fleet and firewall it to expected agent traffic.

## 4. Operational notes

- **Multi-worker chain coordination** — the proof chain is serialized with a
  PostgreSQL transaction-level advisory lock (`pg_advisory_xact_lock`), so multiple
  API workers coordinate on the chain head safely. SQLite (dev) uses an in-process lock.
- **Proof records are org-scoped** — `GET /v1/proof`, `/chain`, and `/verify/{id}`
  are filtered to the caller's org.
- **Schema migrations** — API control-plane and standalone proof-ledger tables
  are versioned with Alembic. Local development and tests still use `create_all`;
  production refuses to start if the database revision is not at the app head.
  Before deploying an existing database that predates migration tracking, take a
  backup, inspect it, and run `python -m alembic stamp head` once from
  `services/api` with its production `DATABASE_URL`, then run
  `python -m alembic check`. Do not stamp if the schema differs from the checked-in
  baseline; reconcile it first.
- **Rate limiting** — login is limited to 10/min/IP in-process; front it with
  trusted proxy / shared Redis limits when scaling horizontally. The app ignores
  untrusted raw `X-Forwarded-For` values.
- **Password recovery** — configure `SMTP_HOST` and `SMTP_FROM`; authenticated SMTP
  also needs `SMTP_USER` and `SMTP_PASSWORD`. Reset links expire after 20 minutes
  and are single-use. Requests are rate-limited by client IP.
- **Row rules between workspaces** — at each start the API creates the database role `proofos_workspace` and a row-level
  security policy on every table with customer data, and refuses to start if it cannot. The API's own database user needs
  to own the tables and be allowed to create roles (the bundled PostgreSQL user is). Restore a dump into a new server with
  `pg_restore --no-owner --no-privileges`; the next start sets the rights again. A migration that changes the type of an
  `org_id` column must drop that table's `workspace_…` policy first. `PROOFOS_WORKSPACE_RULES=off` is an emergency switch:
  the application's own filters remain, the second barrier does not.
- **Memory limits** — every container has a ceiling, so a runaway part is stopped and restarted by itself instead of
  taking the server down. They are ceilings, not reservations: normal use is about 2 GB in total. Change one in the
  environment Compose reads (for example `PROOFOS_API_MEMORY=2g`), then run `up -d` again.

  | Service | Setting | Default | Highest seen under test load |
  |---|---|---|---|
  | api (4 workers) | `PROOFOS_API_MEMORY` | 3g | 1.8 GB |
  | postgres | `PROOFOS_POSTGRES_MEMORY` | 3g | 1.6 GB |
  | clickhouse | `PROOFOS_CLICKHOUSE_MEMORY` | 3g | 2.1 GB in normal use |
  | meshcentral | `PROOFOS_MESHCENTRAL_MEMORY` | 1g | 0.5 GB in normal use |
  | proof | `PROOFOS_PROOF_MEMORY` | 512m | 0.2 GB in normal use |
  | redis | `PROOFOS_REDIS_MEMORY` | 384m | under 0.1 GB in normal use |
  | web | `PROOFOS_WEB_MEMORY` | 256m | under 0.1 GB in normal use |
  | omniroute, otel-collector (optional) | `PROOFOS_OMNIROUTE_MEMORY`, `PROOFOS_OTEL_MEMORY` | 1536m, 512m | not measured |

  On a small server, lower `PROOFOS_API_WORKERS` before lowering the API limit. Keep the Redis limit above 256 MB: Redis
  refuses new data at that size by itself. If a container keeps restarting, `docker inspect -f '{{.State.OOMKilled}}'`
  says whether memory was the reason.
- **WebSocket tenant isolation** — live events are sent only to clients with the
  matching organization claim; events without an organization are dropped.
- **Backups** — back up Postgres (`pgdata`) and `omniroute-data` (if using the AI
  gateway profile).

## 5. What was hardened (v1 hardening pass)

- Fail-closed secret validation in production.
- Bootstrap gated off in production; org/user creation now requires auth + role.
- Per-device agent secrets (SHA-256, returned once at registration). There is no
  shared agent token.
- Proof records org-scoped (list/chain/verify/emit) + compliance export (`/v1/proof/export`) and report (`/v1/proof/report`).
- Alert delivery via Slack webhook, SMTP email, or generic webhook (`docs`).
- Security headers (`nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, CSP, Permissions-Policy, HSTS in prod).
- Login rate limiting.
- Password reset links are signed, short-lived, single-use, and sent through SMTP.
- Web: static production build served by nginx, non-root, healthchecks.
- Frontend: auto-logout on 401 + error boundary + component tests.
- Test coverage enforced (>=70%) in CI.

See `docs/SECURITY.md` for the full threat model and residual risks.

## 6. Inventory, incoming integrations, and operations reports

Agent v1.1.0 collects hardware, disk volumes, network interfaces, and native
software packages at startup and hourly. Enroll it with the per-device secret
shown when registering a device. Inventory upload failure retries after five
minutes without preventing heartbeat and command polling. The agent reads
Windows uninstall registry entries, dpkg/rpm package databases on Linux, or
system_profiler on macOS. Collection does not install or repair software.
Uncollected fields and collection errors remain visible in the UI. Agent
credentials are required for POST `/v1/devices/{id}/inventory`; inventory reads,
cross-device software search, and endpoint activity require tenant user auth.
Complete software snapshots emit added/removed package counts into the proof
trail. Fresh inventory means received within 24 hours.

The Integrations page supports custom metric JSON and the default alert arrays
from Grafana Alerting and Prometheus Alertmanager. Create a named connection,
copy the one-time credential, and configure a source webhook with either
`X-Integration-Token: <credential>` or `Authorization: Bearer <credential>`.
The source must be able to reach your deployed URL; a remote cloud service cannot
reach a localhost-only app. Configure TLS for any non-local deployment.
See the official [Grafana webhook settings](https://grafana.com/docs/grafana/latest/alerting/configure-notifications/manage-contact-points/integrations/webhook-notifier/)
and [Alertmanager webhook configuration](https://prometheus.io/docs/alerting/latest/configuration/#webhook_config).

Credentials are hashed at rest and can be revoked with Disable. Webhooks accept
up to 200 records / 256 KiB, with a per-process 120-delivery/minute limit per
connection. Matching alert labels identify a single alert across retries:
repeated firing notifications update it, resolved notifications acknowledge it,
and a later firing notification reopens it. The labeled test button creates an
explicit test event. Delivery counts record accepted requests, not verified
ongoing source health. Configure shared ingress limits when scaling workers.

Reports show current device, inventory, alert, patch, and integration counts
alongside 7/30/90-day ticket and execution activity. Daily ticket buckets use UTC.
The cohort resolution rate counts resolved or closed tickets created within the
selected period; cancelled tickets are not counted as resolved. CSV exports
contain all current scoped rows and are independent of the activity period.
Software exports contain one row per device/package. Credential hashes and tokens
are excluded, and formula-like cells are escaped for spreadsheet use.

The inventory/integration schema is migration `c4e9d7a2f601`. Docker API startup
runs Alembic before serving. Back up the database before upgrading production.
