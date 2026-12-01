# ProofOS Deployment Guide for Businesses

What a business needs, and the steps to put ProofOS into its IT environment, from sign-up to every
endpoint reporting in. Written for the person leading the rollout: an IT manager, a systems
administrator or the managed service provider (MSP) doing it for a client.

Version: December 2026 · agent 2.4

---

## 1. Choose how to run it

| | **Hosted by iTechSmart** | **Self-hosted** |
| --- | --- | --- |
| Where the server runs | Our servers in the United States | Your server, in your office, data centre or cloud |
| Who maintains it | iTechSmart (updates, backups, monitoring) | You |
| Address | `https://proofos.itechsmart.dev/app` | Your own, e.g. `https://proofos.yourcompany.com` |
| Best for | Most businesses and MSPs | Regulated data that must stay on-site, air-gapped or sovereign networks |
| Licence | Plan chosen in the app | Signed licence file pasted into the app |

Everything else in this guide applies to both. Self-hosting has its own section (8).

---

## 2. What you need before you start

**People (about two hours of their time in week one)**
- An **owner**: the admin who creates the workspace, invites people and approves changes.
- A **second admin or manager**: ProofOS asks a second person to approve risky actions (remote sessions, privileged access, vault reveals), so you need at least two.
- Someone with **admin rights on endpoints**, or on the tool that deploys software to them (Group Policy, Intune, Jamf, an RMM).

**Endpoints**
- Windows 10/11 and Windows Server 2016 or later; macOS 12 or later; Ubuntu, Debian, RHEL, Rocky, AlmaLinux or Alpine.
- Nothing to pre-install: the installer sets up a private Python for the agent (Windows downloads a signed one from python.org if needed; Linux uses the distribution's packages; macOS uses Python 3.13 from python.org or Homebrew). Allow outbound HTTPS to python.org and pypi.org during installation.
- About 40 MB of memory and a fraction of one CPU core per endpoint.

**Network**
- Endpoints need **outbound HTTPS (port 443)** to the ProofOS address. Nothing inbound: no ports to open on your firewall, no VPN.
- If a proxy inspects TLS, allow the ProofOS address through it, or give the agent your proxy's CA bundle with `--ca-bundle`.

**Accounts for the tools you want to connect (optional, any time later)**
- Slack, Microsoft Teams or PagerDuty, for alerts.
- ServiceNow or Jira, if tickets should flow to and from them.
- A **read-only** key for AWS, Azure or Google Cloud, to import cloud machines.
- A domain controller with the agent, to read Active Directory and Group Policy.
- Any MCP server or other tool's API key.

---

## 3. Week one, step by step

### Day 1: workspace and people (30 minutes)
1. Go to `https://proofos.itechsmart.dev` and choose **Start free**. Enter the company name, your email and a password of 12 characters or more. You get the free Community plan (25 endpoints) straight away.
2. **Admin → People and roles → Add a person** for your second admin or manager and each technician. Roles: admin, manager, engineer, auditor, viewer (the User Guide explains each).
3. Over 25 endpoints, or need the service desk, remote access, connectors or 24/7 security monitoring? **Admin → Plan** shows the price for your endpoint count; pay by card on Stripe's page.

### Day 1: pilot endpoints (30 minutes)
Pick 3 to 5 machines that represent the fleet: a couple of workstations, a server, a laptop.
1. **Devices → Register** each one, then copy the install command ProofOS shows and run it on that machine as administrator or root.
2. Within a minute each shows **online**, with its hardware, software and security posture.
3. Try it: run a harmless command (`hostname`), open the event log viewer, run a patch scan.

### Days 2–3: deploy to everything (bulk)
1. **Agents → Deploy to many endpoints → Create enrollment key.** Copy the key; it is shown once.
2. Push the agent with whatever you already use. ProofOS shows the exact commands with your address filled in:

   **Windows: Group Policy (computer startup script), Intune (platform script, run as system), or by hand**
   ```
   & ([scriptblock]::Create((irm https://proofos.itechsmart.dev/install.ps1))) -EnrollKey <key>
   ```

   **macOS (Jamf policy script) and Linux (Ansible, cloud-init, any shell)**
   ```
   curl -fsSL https://proofos.itechsmart.dev/install.sh | sudo sh -s -- --enroll-key <key>
   ```
   The installer checks connectivity, installs a private Python for the agent if needed, enrolls, starts the
   background service and confirms it reports. Servers are detected and labelled automatically. Run it again any
   time to repair or upgrade.
3. Watch **Agents** fill up. Each machine registers itself with its own secret; the key can only add endpoints and cannot take over one that already has an agent. A paid plan grows to cover what you add; Community stops at 25.
4. When everything is in, **Turn off** bulk enrollment (or keep it on for new machines and **Replace key** every few months).

> Self-hosted or private address? Replace `https://proofos.itechsmart.dev` with yours. Pin the server's signing key with `--server-key <hex>` (shown on the agent page) for the strongest protection against impersonation.

### Days 3–4: policies
1. **Patches → Policies**: which severities are approved automatically, a maintenance window, and the reboot rule. Start with critical and security updates on servers outside business hours.
2. **Apps**: send app updates as **staged rollouts**: a pilot ring first, then the rest. Too many failures pause the rollout on its own, and **Roll back** reverses it on every endpoint where it ran.
3. **Monitor**: add checks for your key services (websites, ports, printers, network gear).
4. **Thresholds**: CPU, memory and disk warning levels.

### Day 3: network devices
Switches, routers, firewalls, printers and access points are monitored without an agent, through a
**collector** (an endpoint with the agent at the same site; a server is best).
1. On each device, enable **SNMP v3** read-only (or v2c where v3 is unavailable) for the collector's IP address.
   Nothing needs to be opened to the internet: only the collector talks to the devices, and it reports to ProofOS
   over outbound HTTPS like every agent.
2. From the collector, run **Network scan** (Devices → the collector → Operations) to find what is on the network.
3. **Network devices → Found on your network**: tick the switches, firewalls and printers; enter the SNMP details
   once for all of them; add. Or **Add network device** by address.
4. Each site needs its own collector. If a collector goes offline, its devices show "collector offline".

### Day 3: backups and storage
1. Create a bucket (Wasabi, Backblaze, S3 or Azure) or a NAS share, with a key that can read and write only that
   bucket. The endpoints need outbound HTTPS to it (or access to the share).
2. **Backups → Add storage**, then save the encryption password in your password manager.
3. **New backup policy** for servers first (for example nightly, 7 daily, 4 weekly, 6 monthly, restore test every
   7 days), then laptops. After the first night, check **Restore tests passed** on the Backups page.
4. **Storage** needs nothing: volumes and disk health appear from the hourly inventory.

### Day 4: connect your tools (Professional and above)
**Integrations → Connectors.** Add each service, then **Test**. Credentials are encrypted, belong to your workspace only and are never shown again.
- **Alerts:** Slack, Teams or PagerDuty.
- **Tickets:** ServiceNow or Jira (two-way).
- **Directory:** Active Directory: choose the domain controller that has the agent, then **Collect now**. No domain password is stored.
- **Cloud:** AWS, Azure, Google Cloud, with a read-only key.
- **Anything else:** **MCP server** (any remote MCP endpoint) or **Other tool (HTTP API)**.
- Store other passwords and API keys your team uses in **Vault**; reveals are approved and recorded.

### Day 5: security baseline
1. **Posture**: fix endpoints failing encryption, firewall or antivirus checks.
2. **Vulnerabilities**: anything marked **actively exploited** first.
3. **Posture → AI security review**: Nemotron ranks what to fix first. From here on, on Professional and Assured, it watches the workspace **24/7** and alerts your channels when a new risk appears.

---

## 4. Rollout plan for larger businesses

| Phase | Endpoints | Length | Exit criteria |
| --- | --- | --- | --- |
| Pilot | 3–10 (IT's own machines) | 3–5 days | Agents online, a patch cycle and an app rollout completed, alerts reaching the right channel |
| Early wave | 10% (one department or site) | 1 week | No user complaints, patch success over 95% |
| Everyone | Remaining endpoints | 1–2 weeks | 100% of endpoints online, old tools' agents removed |
| Retire | Old RMM, patching or monitoring tools | After 30 days in parallel | Reports and evidence now come from ProofOS |

Run the old tools alongside ProofOS for 30 days, then retire them. The value calculator
(`/value.html`) shows the savings to report to management.

---

## 5. Security notes for your security team

- **Outbound only.** Endpoints call out over HTTPS; nothing listens on them for ProofOS.
- **Signed commands.** Every job sent to an agent is signed by the server; the agent pins the server's key at enrollment and refuses anything unsigned or altered.
- **Per-endpoint secrets.** Each endpoint has its own credential. The enrollment key only creates endpoints and can be replaced or turned off at any time.
- **Local control.** `proofos-agent lockdown on` blocks remote execution on a machine, whatever the server says.
- **Two-person rule** for remote terminal and desktop, privileged access and vault reveals.
- **Everything is recorded** in a signed, tamper-evident log: who did what, where, when and why. Export it for auditors.
- **Data separation.** Every workspace's data, credentials and events are kept apart; one tenant cannot see another's.
- **AI never acts alone.** Nemotron reads and recommends; a person approves any change.
- The privacy policy, data processing agreement and list of sub-processors are at `/privacy.html` and `/dpa.html`.

---

## 6. For MSPs: one workspace per client, or one for all?

- **One workspace per client** (recommended when clients must be fully separated or billed separately): each has its own people, enrollment key, connectors and evidence.
- **One workspace with customers** (simpler for small clients): add each client under **Customers**, assign endpoints to them, and use the customer portal, contracts and invoices; tickets, time and invoices are tracked per customer.

---

## 7. Removing ProofOS from an endpoint

```
proofos-agent uninstall-service
```
then delete the agent file and its configuration (`%ProgramData%\ProofOS\agent` on Windows, `/etc/proofos-agent` on Linux and macOS), and delete the endpoint in ProofOS. Its history stays in the signed record.

---

## 8. Self-hosted installation

**Server:** 4 vCPU, 8 GB RAM and 50 GB SSD for up to about 2,000 endpoints (2 vCPU / 4 GB for a trial); Linux or Windows with Docker Engine 24+ and Docker Compose v2; a DNS name and a TLS certificate.

1. Get the ProofOS release and your licence from iTechSmart.
2. Copy `.env.example` to `.env` and set at least: `ENV=production`, a 64-character `JWT_SECRET`, `VAULT_KEY`, `PROOF_SIGNING_SEED_HEX` (64 hex characters; **back it up**, it signs your evidence), a strong `POSTGRES_PASSWORD`, `WEB_URL` and `CORS_ORIGINS` set to your https address, `PROOFOS_AGENT_URL` (the address agents use), and SMTP settings for email. ProofOS refuses to start in production mode with weak values and tells you which.
3. Start it: `docker compose -f infra/docker-compose.yml up -d --build`.
4. Put your TLS proxy (nginx, Caddy, IIS, a load balancer) in front of the web port, allowing WebSocket upgrades.
5. Open `https://<your address>/app`, create the workspace, then **Admin → Plan → License** and paste the licence.
6. Backups: schedule `scripts/backup.py` daily with an encrypted off-site copy; test a restore with `scripts/restore_check.py`.
7. Connectors to tools on your own network (an internal MCP server, for example): set `PROOFOS_ALLOW_PRIVATE_CONNECTORS=1`.
8. Check it: `python scripts/launch_smoke.py` with `PROOFOS_URL` set to your address.

Full operations detail (configuration reference, upgrades, scaling, backups) is in the Operations Manual (`docs/MANUAL.md`).

---

## 9. Getting help

- Email: iteksmart@gmail.com · Phone: 706-250-1690
- In the app: the User Guide covers every screen; **Troubleshooting** covers agents that will not come online, alerts that do not arrive and sign-in problems.

### Deployment checklist

- [ ] Workspace created, second admin added, plan chosen
- [ ] Pilot endpoints online and tested
- [ ] Enrollment key created and agent pushed to all endpoints
- [ ] Patch policy, monitors and thresholds set
- [ ] Alert channel connected and a test alert received
- [ ] Active Directory, cloud and ticketing connectors added (as needed)
- [ ] Posture and actively exploited vulnerabilities reviewed; 24/7 monitoring on
- [ ] Old tools retired after 30 days in parallel
