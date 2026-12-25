# ProofOS User Guide

How to run your IT with ProofOS, step by step. This guide is for the people
who use ProofOS every day: technicians, service managers and administrators.
For installing and operating the server itself, see the Operations Manual
(`docs/MANUAL.md`).

Version: December 2026 · ProofOS agent 2.3

---

## 1. What ProofOS does

ProofOS manages endpoints (servers, laptops, network devices), the service work
around them (tickets, changes, customers, billing), and the signals they send
(monitors, logs, metrics, traces). Everything you do is recorded as a
**signed, tamper-evident proof record**, so you can later show exactly who did
what, when, and who approved it.

The everyday loop is: **Detect → Decide → Do → Prove.**

### Roles

| Role | Can do |
| --- | --- |
| Admin | Everything, including people, roles and the kill switch |
| Manager | Run operations, approve requests and changes, manage people |
| Engineer | Day-to-day work; privileged actions (terminal, secrets) need a manager's approval |
| Auditor | Read everything, including evidence and session recordings; change nothing |
| Viewer | Read dashboards and lists |

> **Two-person rule.** Opening a terminal or remote desktop, approving a change, and
> approving access all need a second admin or manager. Add one early (section 14).

---

## 2. Getting started

### 2.1 Sign in

1. Open the console. On the hosted service it is `https://proofos.itechsmart.dev/app` (the address without `/app` is the public homepage with pricing and the value calculator). On your own server it is `https://<your address>/app`, or `http://127.0.0.1:5280/app` on the server itself.
2. Sign in with your email and password, or with Google or your company's single sign-on if your admin set it up.
3. Forgot your password? Choose **Forgot password** on the sign-in page; the link in the email works for 20 minutes.

### 2.2 The setup guide

A new workspace opens on **Overview** with a **Get started** checklist:

1. Register your first endpoint
2. Install the agent
3. Add a monitor
4. Connect alerts and data
5. Invite a teammate
6. Add your first customer

Each step has a **Start** or **Go** button that takes you to the right page. Steps tick
themselves off as you complete them. Choose **Hide guide** to dismiss it.

### 2.3 Finding your way around

- **Sidebar:** the everyday tools. Choose **All tools** at the bottom to see everything (inventory, topology, vault, CMDB and more); ProofOS remembers your choice.
- **Search:** press **Ctrl+K** (Cmd+K on a Mac) anywhere to jump to any page, device or ticket.
- **Theme:** the moon/sun icon at the top switches between dark and light.
- **Refresh:** reloads the current data without leaving the page.

### 2.4 Status words you will see

| Status | Meaning |
| --- | --- |
| awaiting agent | Registered, but the agent has never checked in; no health data yet |
| online | Agent checked in within the last 3 minutes |
| stale | No check-in for 3–10 minutes |
| offline | No check-in for more than 10 minutes; an alert is raised |

---

## 3. Endpoints (Devices)

### 3.1 Register an endpoint

1. Open **Devices** and choose **Register an endpoint**. (Remote machines reach this server at its public agent address, for example `https://proofos.itechsmart.dev`; the install command already uses it.)
2. Enter the hostname, operating system, type (workstation, server, switch…), and optionally the IP address and customer.
3. Choose **Register**. ProofOS shows an **install command** containing a one-time secret. Copy it now; it is shown only once.

### 3.2 Install the agent

Open the endpoint, choose **Get install command**, copy it and paste it on that machine. One line does
everything:

- **Windows:** paste into any PowerShell window. It asks Windows for administrator rights itself.
- **Linux or macOS:** paste into a terminal (it uses `sudo`).

The installer checks it can reach ProofOS (outbound HTTPS only), sets up a private Python just for the agent
(it uses a released Python already on the machine, or installs one silently; whatever else is installed cannot
interfere), installs the agent's packages there, enrolls, starts the agent as a background service that runs at
boot, and confirms it is reporting. Within a minute the endpoint shows **online**. It is safe to run again: it
repairs or upgrades the agent in place. If something blocks it, it stops with one plain sentence saying what to
do (for example, allow outbound HTTPS in a firewall), and keeps a log in `C:\ProgramData\ProofOS\install.log`
or `/var/log/proofos-install.log`.

Tested end to end on Debian 12, Ubuntu 24.04, Rocky Linux 8 and 9, and Alpine 3.20; and on Windows 11 (asked for admin rights, chose a released Python over a preview, built its private environment, reinstalled the background task, which reported within seconds).

> Many endpoints at once? **Agents → Deploy to many endpoints** creates one workspace enrollment key and shows commands for Group Policy, Intune, Jamf or any script; each machine registers itself. See the Deployment Guide.

> Lost the command? Open the endpoint and choose **Get install command**. This creates a
> new secret and stops any agent still using the old one.

### 3.3 The endpoint page

Click an endpoint's name to open it. The header shows status, open alerts, last
check-in, pending patches, agent version, reboot state and customer. Tabs:

| Tab | What it shows |
| --- | --- |
| Overview | Type, OS, IP, status, CPU/disk/memory history |
| Monitoring | Recent checks and alerts for this endpoint |
| Inventory | Hardware, disks, network interfaces and installed software |
| Patches | Missing updates, with **Deploy** per patch |
| Operations | Command console, terminal, event logs, remote desktop |
| Activity | The signed history of everything done to this endpoint |

### 3.4 Run a command

1. Open the endpoint → **Operations** → **Command console**.
2. Choose the shell (PowerShell, bash, Python…), type the command, press **Enter** (Shift+Enter adds a line).
3. Output streams live. **Cancel** stops a long-running command.

Every command is signed by the server and checked by the agent before it runs.

### 3.5 Open a terminal

1. **Request access:** on **Operations → Interactive terminal**, choose **Open terminal**. If you need approval, ProofOS asks why; enter a reason and choose **Request 30-minute access**.
2. **Get approval:** a second admin or manager approves it on the **Access** page.
3. **Open terminal** again. You get a live shell on the endpoint.
4. **End session** when done. Revoking the approval or letting it expire also ends the session.

Every keystroke and output is recorded. Under **Recent sessions**, choose **View recording**
to replay it; "complete, hash matches" confirms nothing was altered.

> In a workspace with only one admin or manager, the terminal opens without a second
> approval, and the record is marked **single operator**.

### 3.6 Remote desktop

1. An admin links the endpoint to its MeshCentral node once: **Operations → Remote desktop → MeshCentral node id** (looks like `node//…`) → **Link node**.
2. Choose **Open desktop** (the same approval as the terminal applies). The screen appears inside ProofOS; **Larger** expands it.
3. **End session** when finished. MeshCentral records the session.

### 3.7 Event logs and services

**Operations → Event log and services**: pick **Event log** (System, Application or Security;
critical, errors or warnings) or **Services**, then **Read from endpoint**. Use **Filter results**
to search what comes back. Admins and managers only, because logs can contain sensitive data.

### 3.8 Lock down an endpoint locally

Someone at the endpoint can block all remote execution, whatever the server asks:

```
proofos-agent lockdown on      # block
proofos-agent lockdown off     # allow again
```

---

### 3.9 Network devices (switches, routers, firewalls, printers)

Devices that cannot run an agent are monitored through a **collector**: any endpoint with the agent on the same
network. **Network devices → Add network device**: choose the collector, enter the addresses (one per line,
optionally followed by a name), and choose how to read them:

- **SNMP v3 (recommended):** a user, SHA-256 or SHA-1 authentication with its password, and AES privacy with its
  password. MD5 and DES are not offered because they are not secure.
- **SNMP v2c:** the community string.
- **None:** only check that it answers.

On the device, enable SNMP read-only access for the collector's address. Within about 30 seconds ProofOS shows
the device's name, make and model (recognised from its SNMP identity: Cisco, Juniper, Fortinet, Palo Alto,
Ubiquiti, MikroTik, HP/Aruba, Huawei, Arista, pfSense, printers and more), uptime, location and every port with
its state and speed. Devices found by a **network scan** appear under **Found on your network**; tick them and
add them in one go.

Alerts open on a change and clear by themselves: **not answering** (critical), **SNMP stopped answering** while
the device still answers (warning), and **a port in use went down** (warning; ports switched off by an
administrator never alert). ProofOS only reads; it never changes a device's settings. Credentials are stored
encrypted and are sent only to the collector. Each network device counts as one endpoint.

### 3.10 Storage

**Storage** shows every volume on every endpoint: size, how full it is, how fast it is growing and when it will be
full. Alerts open at 85% full (warning) and 95% (critical), and when a volume will be full within 14 days at its
current growth (the forecast needs about six hours of history). **Disk health** lists each physical disk as the
drive or operating system reports it (Windows Storage, or `smartctl` on Linux when installed); a failing disk
raises a critical alert.

**Investigate** on a volume offers:

- **Largest folders:** the 20 biggest folders, measured on the endpoint.
- **Clean up** (admins and managers): fixed, reviewed actions only. Windows: temporary files older than 7 days,
  the Windows Update download cache, recycle bins. Linux and macOS: old files in /tmp, journal older than 14 days,
  the package cache. Each one reports the space it freed and is recorded.

### 3.11 Backups

ProofOS backs up endpoints with **restic**: encrypted on the endpoint, deduplicated, and stored where you choose.

1. **Add storage:** S3-compatible (Amazon S3, Wasabi, Backblaze S3, MinIO), Backblaze B2, Azure Blob, or a folder or
   NAS share. Keys are stored encrypted and sent only to the endpoint doing the backup. ProofOS creates a strong
   encryption password unless you give one. **It is shown once: save it in a password manager.** Without it nobody
   can read the backups. Admins can reveal it later; each reveal is recorded.
2. **New backup policy:** folders to back up, patterns to leave out, how often (hours), how many daily, weekly and
   monthly copies to keep, how often to run a restore test, and which endpoints.

The agent downloads restic (checksum verified) the first time. On Windows, when the agent runs as SYSTEM, open files
are copied through a Volume Shadow Copy. Alerts: **backup failed** (critical), **backup missed** (no successful
backup in twice the interval), **restore test failed** (critical).

**Restore tests** restore 20 random files from the latest backup, check them, and check a sample of the stored data.
**Back up now**, **Test restore** and **Restore…** are on each endpoint. A restore always goes into a new folder
(C:\ProofOS-Restores or /var/lib/proofos-restores), never over the original files.

### 3.12 Nemotron auto-fix

**Nemotron auto-fix** lets Nemotron handle common alerts by itself. It is off until an admin turns it on.

When a matching alert opens, Nemotron picks one fix from a fixed list (it never writes its own commands). ProofOS
opens a ticket assigned to Nemotron, runs the fix, measures again to check it worked, writes what it did and the
before and after numbers into the ticket, and closes it. Every step is in the proof record.

| Fix | For alerts | How |
| --- | --- | --- |
| Delete temporary files older than 7 days | disk full, disk filling, disk threshold | automatic |
| Empty recycle bins (Windows) / trim journal (Linux) | disk full, disk filling, disk threshold | automatic, off by default |
| Clear the Windows Update download cache | disk full, disk threshold | automatic, off by default |
| Retry a failed or missed backup once | backup failed, backup missed | automatic |
| Block RDP, SMB or VNC in the endpoint's firewall | security: port reachable on the network | **asks for approval** |

Safety limits: one fix per endpoint per hour, 30 per workspace per day, nothing while the kill switch is on, and
nothing when Nemotron cannot be reached. If a fix fails, frees no space, or the same problem returns within 24
hours, the ticket stays open and goes back to the queue for a person.

### 3.13 Vybe, the IT assistant

**Vybe** (under Workspace) helps with troubleshooting, outages, reports, audits, changes and rollbacks, backups,
tickets and scripts. It answers from this workspace's live alerts, tickets, endpoints, changes, rollouts, backups,
auto-fixes and knowledge articles, and cites what it used, for example [alert 12] or [ticket 7]. Name an endpoint in
your question to get its details. Vybe never runs anything by itself: its suggestions are buttons. A read-only command
runs when an admin or manager presses it; a command that changes an endpoint becomes an approval request; a suggested
ticket opens when you press it. Every question is recorded as proof.

- **Command vault:** reviewed commands for Windows, Linux and macOS (network, disk, services, logs, updates,
  security, Active Directory, printing, time). Marked **read** (only looks) or **change** (needs approval). Commands
  with `<placeholders>` are copied into the command console.
- **Script helper:** describe the task and the operating system; Vybe drafts a script with a dry-run switch and
  notes on rolling back. ProofOS flags risky lines (formatting disks, deleting a whole drive, erasing logs,
  downloading code, turning off security, hard-coded passwords, reboots). Nothing runs; save it to the Scripts
  library after reading and testing it.
- **Walkthroughs:** step-by-step guides for an outage, rolling back an update, restoring files, a failed backup,
  a full disk and bringing a new endpoint under management.
- **Knowledge from tickets:** turn a resolved ticket into an internal article. Vybe writes it from the ticket, its
  notes and the signed proof records of what was done, and attaches those records (with their digests) as evidence.
  It is saved unpublished; review and publish it under Knowledge.

**Ask Vybe on every page.** The round Vybe button at the bottom right (or **Ctrl+J**) opens Vybe beside whatever
you are looking at. It knows the page, and the endpoint or ticket you have open, so "what is wrong here?" works.
Answers stream in as they are written where the AI model supports it; **Stop** ends an answer early.

**Roles.** Tell Vybe what you do (system administrator, systems engineer, network administrator, network
engineer, DevOps or developer). Its suggested questions and the command vault follow that role.

- **Command vault:** 100 reviewed commands, including traceroute, DNS lookups, ARP, link speed and interface
  errors, Wi-Fi, certificates, pending reboots, failed scheduled tasks, IIS, Hyper-V, SQL Server, nginx, Docker,
  Kubernetes and runtime versions.
- **Script helper:** write a script, **explain** a script or an error message, **convert** a script to another
  operating system, or **review** it for bugs and risks (with a corrected version).
- **Network tools:** subnet calculator (mask, wildcard for ACLs, host range, private or public), splitting a
  network into smaller subnets, and sizing a subnet for a number of hosts. These run in your browser.

### 3.14 Choosing the AI model

**Admin → AI model.** ProofOS uses Nemotron unless an admin chooses another provider for the workspace: Claude
(Anthropic), ChatGPT (OpenAI), Gemini (Google), DeepSeek, Mistral, Groq, OpenRouter, or any other HTTPS
OpenAI-compatible endpoint. Enter the model name and API key; ProofOS tests it before saving, stores the key
encrypted and afterwards shows only its last four characters. The choice applies to Vybe, investigations,
auto-fix, security reviews, ticket assist, audits and reports. With another provider, the questions and the facts
sent with them (alerts, hostnames, ticket text) go to that provider under your own account with them. Choose
**Nemotron** to switch back.

### 3.15 Network map and configuration backups

**Network devices → Network map** draws what is plugged into what, from LLDP (switches and routers report the
device and port on each of their ports; most have LLDP on). Devices seen but not monitored appear in grey; hover a
line for the ports. Each device's details list its **Neighbours**.

**Configuration backups** (per device, admins and managers): ProofOS creates one SSH key for the workspace. Choose
**Show the SSH key**, add it to a read-only user on the device (the page shows how for Cisco, Juniper, FortiGate,
MikroTik, pfSense/OPNsense, Aruba and Palo Alto), enter that username and **Save**. Every day the collector signs in
with the key, runs only read-only commands (for example `show running-config`), and returns the configuration.
A version is kept only when it changed, encrypted at rest; **View changes** shows exactly what changed, and a change
raises an alert. The device's SSH host key is pinned on first contact, so a replaced or impersonated device fails the
backup instead of being trusted. No device passwords are stored.

### 3.16 The phone app

Open ProofOS on your phone and add it to the Home Screen (iPhone: Share → Add to Home Screen; Android: the menu →
Install app). It opens like an app with a bar at the bottom: **Alerts** (acknowledge with one tap), **Approvals**
(approve or deny), **Vybe**, and **More** for the full console. On **Alerts**, choose **Turn on** under
Notifications to get critical alerts and approvals waiting on your lock screen (admins and managers get approvals).
On iPhone, notifications work once ProofOS is added to the Home Screen and opened from there.

### 3.17 Continuum: recovery you can prove

**Continuum** answers "if this fails, how does the business come back, and how fast?"

- **Infrastructure DNA:** every endpoint gets a blueprint built from its inventory, monitors and backups (hardware,
  operating system, storage, network, software, security settings), hashed and versioned only when something real
  changes. Operating-system, security, backup and removed-software changes raise a **drift** alert. **Export**
  downloads the blueprint.
- **Services:** add each business service (Payroll, Email, Website), the endpoints it runs on, a standby level
  (cold: rebuilt from backup; warm: a standby with recent data; hot: a second copy already serving), how long it may
  be down (**RTO**), how much data it may lose (**RPO**), a standby endpoint, the services it needs first, and a
  runbook.
- **Readiness:** a score per service from checks that need no AI: blueprints captured, newest backup within the RPO,
  a restore test passed in the last 30 days, a standby online for warm and hot services, a runbook, and the services
  it depends on being ready. Each gap is listed in plain words.
- **What if…:** pick an endpoint or service; ProofOS lists every service that stops (including those that depend on
  it), whether each can meet its targets today, how it comes back, and the order to recover them in.
- **Recovery drills:** **Run a recovery drill** restores a sample of each endpoint's latest backup for real, checks
  it, and measures recovery time and data age against the targets. The result (passed or failed, with the measured
  numbers) is sealed in the proof record.

Continuum never moves production traffic or promotes databases by itself; failover between sites or clouds is
planned as a later addition (see `docs/BUILD_LIST.md`).

### 3.18 Power: switch servers on remotely

**Power** switches servers and devices on through the agent at the site (the collector), for example after a
power cut. Add each one with how it can be switched on:

- **Server management controller** (Dell iDRAC, HPE iLO, Supermicro, Lenovo XCC and others, using the Redfish
  standard): the controller's address and a user with power rights. ProofOS shows whether the server is on, and can
  power it on, shut it down, restart it or power-cycle it. **Turn on automatically after a power cut** sets the
  server to start by itself when power returns.
- **Wake-on-LAN**: the network card's MAC address (ProofOS suggests the ones the agent reported). Wake-on-LAN must
  be on in the BIOS and on the network card.
- **PoE port**: a switch already added under Network devices (with SNMP write access) and the port, as group.port
  (for example 1.12). For access points, cameras, phones and other PoE devices.

Switching **on** runs straight away; **shutting down, restarting and power cycling need an approval**. Mark a
server **Keep on** and ProofOS checks it every 5 minutes and switches it back on if it is found off, with an alert.
For this to work after an outage, the collector itself must come back first: put it, the switch and the firewall
on a UPS and set them to power on when power returns. Commands to do the same by hand are in **Vybe → Command
vault**, category **Power**.

### 3.18e ConnectWise Manage and Autotask

For MSPs that keep their tickets in ConnectWise Manage or Autotask, add the connector under **Integrations**. ProofOS
tickets are created in your PSA (one board and company for ConnectWise, one company for Autotask), replies and notes go
across as ticket notes, and resolving a ticket in ProofOS closes it there.

- **ConnectWise Manage:** needs an API member (public and private key), your company ID, a client ID from
  developer.connectwise.com, a board and a company identifier. For changes coming back, add a ConnectWise callback of type
  "ticket" pointing at the address shown on the connector. ProofOS then reads the ticket from ConnectWise itself.
- **Autotask:** needs an API user, secret, integration code, your zone address and a company ID. Autotask has no simple
  callback, so **Push open tickets** also reads the status of linked tickets back.
- Names (ConnectWise) and numbers (Autotask) for status and priority differ between setups; the defaults may need
  adjusting. **Neither has been tried against a live ConnectWise or Autotask instance yet. Test with a sandbox company first.**

### 3.18f Playbooks

A playbook is the written-down fix for a problem you have solved before. Open **Operations > Playbooks**, pick a resolved
ticket and press **Draft playbook**. Nemotron writes a first draft from the ticket and its notes; if Nemotron is not
reachable you get the notes to edit yourself. Check every step: the draft can be wrong, and you should remove names,
passwords and addresses.

An admin or manager approves it, which signs that exact version into the proof ledger. Editing an approved playbook makes
a new draft that needs approval again. **Apply to an open ticket** adds the steps as an internal note. A playbook never
runs a command by itself.

### 3.18g NetFlow and IPFIX (who is using the link)

On a router, switch or firewall that is already listed under **Network devices** with a collector, point the flow export
(NetFlow v5 or v9, or IPFIX) at the collector's address on **UDP 2055**. Allow that port inbound on the collector's
firewall. Open the device to see the last 24 hours: the largest conversations by source, destination and service.
Totals arrive every five minutes and are kept for a week. Only packets from managed devices are read, and sampled
exports are shown as sent, not multiplied up.

### 3.18h Roles

**Viewer** and **auditor** are read-only. They can change their own password and notifications, ask Vybe questions, run
what-if checks, request access, and use an access grant an administrator approved. Everything else is refused. Only an
administrator can change single sign-on, and only an administrator or manager can write a proof record by hand.

### 3.18h-1 Single sign-on

Open **Admin**, find **Single sign-on** and choose **Set up single sign-on** to let people sign in with their Microsoft Entra ID, Okta or
other SAML account. Test it, turn it on, and if you want, require it for everyone except administrators. People enter their
email on the sign-in page and choose **Continue with single sign-on**. Steps for each provider: `SINGLE_SIGN_ON.md`.

### 3.18i Multi-factor sign-in

Open **Admin**, find **Multi-factor sign-in** and press **Set up**. Enter the key in an authenticator app (Microsoft or
Google Authenticator, 1Password and similar), then type your password and the 6-digit code. Save the recovery codes: each
works once if you lose your phone. After that, password sign-in asks for a code. Sign-in with Google or SAML relies on your
provider's own protection. If someone loses both phone and codes, an administrator can press **Reset MFA** next to their
name. **Requiring it:** once it is on for your own account, an
administrator can tick **Require it for everyone**. Anyone signing in with a password then has to set it up before they can
do anything else, including in sessions that are already open. This also affects scripts that sign in with a password.

### 3.18i-1 Passkeys

A passkey lets you sign in with your fingerprint, face, device PIN or a security key instead of a password. Open **Admin**,
find **Passkeys** and choose **Add a passkey**. If you signed in with a password you enter it once more, then your device
asks for its usual check. Next time choose **Continue with a passkey**; you do not type your email.

- It works only on the real ProofOS address, so a fake sign-in page cannot use it.
- It counts as multi-factor sign-in: no code is asked for, also where the workspace requires one.
- ProofOS stores a public key. Your fingerprint or face never leaves your device.
- Your other ways to sign in keep working. You can have up to 10 passkeys; add one on a second device in case you lose the first.
- **Lost a device?** Remove its passkey from the same card. An administrator can do it for a colleague with **Reset MFA and
  passkeys**.
- Where the workspace requires single sign-on, passkeys are only for administrators.

### 3.18j Importing ticket history

On the import page, choose a ticket CSV exported from ConnectWise, Autotask, NinjaOne or another help desk, press **Check
the tickets**, then import. Columns are matched by name; dates are read as month/day/year or ISO. Completed tickets arrive
closed with their original date. Open ones get a new due date from today. Nothing is emailed and no automation runs.
Importing the same file again adds nothing. Notes and time entries are not imported.

### 3.18k One-file Windows agent (build it yourself)

`python apps/agent/build.py --binary` makes `apps/agent/dist/proofos-agent.exe`, which needs no Python on the endpoint.
Copy it over, run `proofos-agent.exe enroll ...` with the same options as the script version, then
`proofos-agent.exe install-service` as administrator. Limits: it is **not code-signed**, so Windows will warn about it;
it updates itself only if you publish it with
`python apps/agent/build.py --publish-binary` and rebuild the server (otherwise replace the file and run `install-service` again); Python-language scripts need the normal
agent; switch config backups need it to have been built with the SSH library installed. It is not offered for download
on your site.

### 3.18l Client readiness report

On **Reports**, choose a client under **Client readiness report**. It shows that client's endpoints, waiting updates,
backups and restore tests, recovery readiness, threat incidents, tickets and recent signed receipts for the chosen period.
**Print or save as PDF** prints the report alone. Where ProofOS has no data it says so ("no data", "not set up"); that is
not the same as healthy. Read it before sending it to a client.

### 3.18m Restarting a stopped service, and readiness tickets

In **Nemotron auto-fix**, turn on **Restart the stopped service** (off by default). When a service check run from the agent
finds a Windows or Linux service stopped, the service is started and checked; the ticket closes only if it is running.
In **Continuum**, a service that was ready and stops being ready opens a high-priority ticket with the reasons.

### 3.18d Recover a service to its standby

On **Resilience → Continuum**, a service that has a standby endpoint has a **Recover to standby** button. It asks to restore
the newest good backup of each of the service's endpoints onto the standby, into a **new folder** (never over anything). An
admin must approve it on the Approvals page (or the phone app); nothing is sent before that. When it finishes, the data is in
the standby's restore folder, ready for the service's runbook: ProofOS does not start or switch the service itself. The plan
(what would be restored and what blocks it, such as an offline standby or an endpoint with no good backup) is at
`GET /v1/continuum/services/{id}/recovery`. Every step is recorded in the proof ledger.

**Checking a file.** **Check** shows which columns were matched and which are ignored, the clients, how statuses will be read,
and the first devices to be added. Two clients may use the same device name; each gets its own device. Sign-up with the
workspace enrollment key will not guess between them: use **Get install command** on the right one. Contact names without
an email address are not imported.

### 3.18a Moving from NinjaOne or another RMM

Export your device list from the old system as CSV (NinjaOne: Devices, Export). Columns are matched by name: device
name ("System Name"), client ("Organization"), operating system, IP address and role ("Node Class"). Admins and managers
open **Operations → Import & M365 backup**, choose the file and press **Check the file** to see how many devices and clients
would be added, then **Import**. (The same steps are available as `POST /v1/migrate/ninja/preview` and `/import`.) Clients are created as customers; servers and network devices are
recognised from the role. Imported devices show as awaiting an agent until you install the ProofOS agent on them, and
importing the same file again adds nothing twice. Nothing is changed in the old system, so you can run both side by
side during a pilot. Tickets, contacts and patch history are not imported yet.

### 3.18b Microsoft 365 backup (OneDrive files)

Backs up each user's OneDrive files for a customer's Microsoft 365 tenant. The files go from Microsoft to a **collector**
(an endpoint with the ProofOS agent, version 2.7.1 or later, and enough free disk) and from there, encrypted with restic,
to your own backup repository. They do not pass through the ProofOS server. It uses the same schedule, retention,
restore tests and alerts as other backups. Only files are copied (mailboxes and SharePoint are not covered yet), the app
only needs read access, and nothing is changed in Microsoft 365.

Setup (admin or manager):
1. In Microsoft Entra admin center, create an app registration (single tenant).
2. Under API permissions add Microsoft Graph **application** permissions `User.Read.All` and `Files.Read.All`, then grant admin consent.
3. Create a client secret.
4. On **Operations → Import & M365 backup** press **Connect a tenant** and enter the tenant ID, application (client) ID,
   secret, your backup repository and the collector endpoint (or send them to `POST /v1/m365`). ProofOS signs in to check them before saving; the secret is stored encrypted and is only sent to the collector.
5. The page lists connections with **Check** (re-test the sign-in) and **Disconnect** (stops backups;
   existing backups stay, and you should also delete the app registration in Microsoft to revoke access).

Not yet proven against a live customer tenant: run it on one test tenant before selling it.

**Mailboxes (optional).** Tick the mailbox option when connecting, or press **Include mail** on a connected tenant. Add the
Mail.Read application permission and give admin consent. Each message is saved as an .eml file under `_mailboxes`, in
folders like the mailbox's. Restoring gives you those files to open in Outlook; ProofOS does not put mail back into the
mailbox. The collector needs agent 2.9.0 or later. Not yet tried against a real tenant.

**SharePoint (optional).** Tick the SharePoint option, or press **Include SharePoint**, and add the Sites.Read.All
application permission with admin consent. Files in every site's document libraries are saved under `_sharepoint`. Lists,
pages and permissions are not copied. The collector needs agent 2.10.0 or later. Not yet tried against a real tenant.

### 3.18c SNMP traps (instant network alerts)

Network devices polled through a collector can tell ProofOS the moment something happens, instead of waiting for the next
poll. Point the device's trap destination at the collector's address (UDP port 162; port 1162 is used if 162 is not
allowed) and use the same SNMP v2c community that was entered for the device. Needs agent 2.7.2 or later on the collector.

- **Port down** raises an alert (for example "Gi1/0/7 went down"); the alert clears when the matching **port up** trap arrives.
- **Restart** (cold or warm start) and a **failed SNMP login** against the device raise a warning.
- Other traps are recorded only. `GET /v1/network-devices/{id}/traps` lists the latest 100.
- Only traps from devices ProofOS manages, with that device's own community, are accepted; each device is limited to 30 a
  minute. The collector must be able to resolve or match the device's address, and traps sent through address translation
  may not match. Not yet run against a real switch; test on one first.

**SNMP v3 traps** (agent 2.11.0 or later) use the same user and passwords ProofOS uses to poll the device. Unsigned
traps are refused, and so are unencrypted ones when a privacy password is set. Configure v3 **traps**, not informs.

### 3.19 Threat defence

**Governance → Threat defence** shows attacks on your endpoints and how to stop them. Agents (version 2.7.0 and later)
report facts about each machine: programs that start, new network connections from risky programs, new listening
ports, changes to important system files, new local administrators, failed sign-ins in bursts, and attempts to tamper
with the agent. For the first ten minutes after install the agent only learns what is normal on that machine.

- **Detection** uses fixed rules (for example, an Office program starting a command shell, a script running from a
  temp folder, a new local administrator, many failed sign-ins). It works without any AI. Related signals on one
  endpoint become one **incident**, and confidence rises as independent rules agree.
- **Nemotron's second opinion:** for each incident Nemotron says how likely a real attack is and what would stop it.
  Its answer is advice. It can only choose from a fixed list of steps, and text an attacker plants in file or
  process names cannot make it do anything.
- **Stopping it:** steps are worked out from the evidence: stop that one program, block an internet address, disable
  a newly added login, isolate the endpoint from the network. Each needs an approval (Approvals page or the phone
  app) and can be undone. Isolation keeps ProofOS reachable and ends by itself after an hour unless confirmed.
- **Automatic response** is off by default. When an admin turns it on, only these low-impact steps run without a
  person: stop a program, block an address, disable a new login. They run only on ordinary workstations, only when
  the rules reach 90% confidence from two or more independent signals, and only when Nemotron independently rates
  it high. Servers, collectors, network devices and isolation always need a person; nothing runs during a kill-switch
  freeze or when Nemotron is unreachable. Every automatic step is announced at once and recorded in the proof ledger.
- **Privacy:** passwords and keys in command lines are masked on the endpoint before anything is sent. **Detailed
  capture** (the commands programs start with) is off by default and needs the admin to confirm that staff have been
  told; the page includes a notice text (have a lawyer check it for your country). File contents are never read.

ProofOS is a strong extra layer, not a replacement for dedicated endpoint protection, and no product stops every
attack.

## 4. Agents page (the whole fleet)

**Agents** lists every agent with its health, version and connection.

- **Filters:** All, Outdated, Offline, Restricted.
- **Run on many:** tick endpoints, type a command under **Bulk agent actions**, choose **Run on N**. Each result appears under **Multi-node results**.
- **Update:** outdated agents can be told to update; they verify the signed release first.
- **Block remote execution:** stops ProofOS from sending commands to the selected endpoints.

---

## 5. Monitoring and alerts

### 5.1 Add a monitor

1. Open **Monitor** → **Monitors**.
2. Enter a **Name** and choose the **Type**:
   - **Ping**: is the host reachable?
   - **TCP port**: is a port open (for example 443)?
   - **HTTP**: does a URL answer, and with the expected status code?
   - **SNMP GET**: read one value from a switch or printer (OID and community).
   - **Service running**: is a Windows service or Linux unit running on an endpoint?
3. Choose **Run from**: the ProofOS server, or **an endpoint's agent** for targets only reachable from inside a customer's network.
4. Set how often it runs, an optional latency limit, and after how many failures to alert.
5. Choose **Add monitor**. **Run now** tests it immediately.

### 5.2 How alerts behave

- Repeated failures update one alert with a count, instead of flooding you.
- When the target recovers, the alert closes by itself.
- Endpoints going stale or offline raise alerts automatically.
- CPU, memory and disk **thresholds** (Monitor page) raise alerts after the number of samples you choose.

### 5.3 Maintenance windows

Planned work? Under **Maintenance windows**, choose the endpoint (or all), which alerts to hold (all, or one group such
as backups or network devices), a reason and minutes, then **Start maintenance window**. **End now** finishes it early.

- Alerts in the window are counted and not sent. This covers every source, including Grafana, Alertmanager, automations, service objectives and security reviews.
- A problem that is still there when the window ends is raised then. One-time events, such as a failed backup, are listed under **Waiting for the window to end**; if the problem clears first, for example the next backup succeeds, nothing is raised.
- Device restarts, network configuration changes and configuration drift are the planned work itself. They are counted, stay on their own pages, and are not raised afterwards.
- **Security incidents and automatic containment always come through** a window for all alerts. To hold them, choose that group by name.
- A family member's call for help is never held back.
- Grafana, Alertmanager and service objective alerts belong to no endpoint, so only a window for all endpoints holds them.

---

## 6. Patching

1. **Scan:** on an endpoint's **Patches** tab, or for many endpoints on **Patches**, run a scan. Windows uses Windows Update and winget; Linux uses apt or dnf; macOS uses Software Update.
2. **Review:** missing updates are listed with severity.
3. **Deploy:** choose **Deploy** on a patch. It is marked installed only after the agent reports success.
4. **Policies:** on **Patches → Policies**, set which severities are approved automatically, a maintenance window, and the reboot rule (never, if required, always). Policies run on schedule.

Only the exact approved updates are installed; ProofOS never runs a blanket "upgrade everything".

### 6.1 Staged rollouts and rollback

On **Apps**, the staged rollout form (**Start rollout**) sends an app install, update or removal, or one patch, to endpoints in rings,
for example 10% (pilot) → 50% → 100%. Each ring must finish under the failure limit you set, and wait out the soak
time, before the next starts. Too many failures pause the rollout on their own. You can **Pause**, **Resume**,
**Promote now** or **Cancel** at any time.

**Roll back** undoes a rollout. It stops further rings and runs the reverse change, as its own rollout, on every
endpoint where the change succeeded:

| What was rolled out | What roll back does |
| --- | --- |
| App update (Windows) | Reinstalls the exact version the endpoint had before (recorded from its inventory) |
| App update (Linux) | Downgrades to the previous package version |
| App install / removal | Removes / reinstalls the app |
| Windows update (KB) | Uninstalls that update |
| Linux patch | Downgrades to the version installed before |

macOS (Homebrew) app updates and macOS system updates cannot be reversed automatically; those endpoints are listed in
the proof record so you can handle them by hand. A rollout can be rolled back once, and a rollback is not itself
rolled back.

---

## 7. Discovering devices on a network

**Devices → Network discovery**:

1. **Scan from…**: choose an endpoint with an agent on that network.
2. Leave **Subnet** blank to read what that endpoint already sees, or enter a private subnet such as `192.168.1.0/24` (up to 1,024 addresses) to actively check common ports.
3. Choose **Scan network**. Results show address, MAC, hostname, open services and a type guess (printer, Windows, web device…).
4. Unmanaged devices have **Register →** to add them.

Only private network ranges can be swept. Only sweep networks you are responsible for.

---

## 8. Tickets

### 8.1 Create a ticket

**Tickets → New ticket**: enter a title, details, the endpoint, customer and priority, then
**Create ticket**. Tickets also arrive from the customer portal and, if set up, by email.

### 8.2 Work a ticket

1. Click the ticket's title to open it.
2. Set **Status**, **Priority**, **Owner** (press Enter to save), endpoint and customer.
3. **Response target** shows when it is due and turns red when breached.
4. **AI assistant → Summarise and suggest** reads the endpoint's alerts, patches and knowledge base and drafts a reply. **Use as comment** puts it in the reply box for you to edit. Nothing is sent automatically.
5. **Suggested articles** shows matching knowledge-base articles; link the ones that helped.

### 8.3 Reply or add a note

Type in the reply box and choose **Post** (or press Ctrl+Enter).

- With **Reply to customer** ticked, the customer sees it in their portal.
- Without it, it is an **internal note** only your team sees.

### 8.4 Filters and search

Use **Active**, **Past SLA**, **Resolved and closed** or **All**, and the search box (title,
requester, owner or `#id`). **Start** and **Close** in each row are shortcuts.

---

## 9. Customers, contracts, billing and the portal

### 9.1 Customers and contracts

**Customers**: add a customer, its contacts and its endpoints. Add a **contract**: hourly,
monthly retainer with included hours, or fixed fee, plus an optional per-endpoint fee.

### 9.2 Time and invoices

1. Log time on tickets (**Time**), marking it billable.
2. **Billing**: pick a month to preview each customer's invoice.
3. **Issue invoice**: the lines and total are frozen and signed. Download it as CSV.
4. **Accounting export**: download QuickBooks Online or Xero CSV files for import.

### 9.3 Customer portal

1. Open a customer → **Customer portal** → enter the contact's email → **Create link**.
2. Send the link to the contact (shown once). It lasts the number of days you choose; **Revoke** ends it.
3. Contacts can also request their own link: on the portal page they choose **Email me a sign-in link** (needs email sending set up by your admin).

In the portal, customers see their tickets and invoices, open new tickets, and reply.
They never see internal notes.

---

## 10. Changes

1. **Changes → New change**: title, description, risk, impact, plan, **rollback plan** (required for high risk), endpoints, the change window, and an optional linked ticket.
2. **Submit**. A different admin or manager **Approves** or **Rejects** (you cannot approve your own change).
3. During the window, **Implement**, then record the outcome. If it went wrong: **Failed** → **Rolled back**.

The **Change calendar** at the top lists upcoming windows by day and flags overlapping
changes on the same endpoint.

---

## 11. Security

### 11.1 Posture

**Posture** shows, for every endpoint, disk encryption, firewall, antivirus, updates, reboot
state and agent version, with a score. Endpoints failing a required check are
**non-compliant**; their secure workspaces are suspended until they are fixed.

### 11.1a AI security review

**Posture → AI security review → Review my environment.** Nemotron reads posture failures, known vulnerabilities,
open alerts, missing important patches, services found by network sweeps and Active Directory findings, then lists
what to fix first with the endpoints affected. It changes nothing. The page shows which engine answered; if the AI
is unavailable you get a rule-based review of the same facts.

**24/7 monitoring (Professional and Assured).** You do not have to press the button: ProofOS checks every workspace
every hour, runs a full Nemotron review whenever anything has changed (and at least once a day), and keeps the
history. Alerts are raised from facts, not from the AI's wording, so they do not flap: a newly exploited
vulnerability on an endpoint, a security check that started failing, remote desktop or file sharing newly reachable,
a critical Active Directory finding, or a critical update not installed. Each new risk raises one alert, which goes
to your alert channels (Slack, Teams, PagerDuty or email) and links to the review. The panel shows **Monitored 24/7**,
when the last review ran and what is new since the one before.

### 11.1b Active Directory and Group Policy

See **Integrations → Connectors → Active Directory**. Pick a domain controller that has the agent, **Collect now**,
then **View directory** for stale computers and accounts, privileged groups, the password policy and every GPO.
Enabled computers are added as endpoints. For one computer's applied Group Policy, open it and choose
**Operations → Event log and services → Group Policy applied**.

### 11.2 Access requests

Engineers ask for time-limited access on **Access**: run one exact command, reveal one vault
secret, or open a terminal on one endpoint. A different admin or manager approves it; it
expires automatically, and revoking it ends any open session.

### 11.3 Vault

**Vault** stores passwords, API keys and other credentials, encrypted, separately for each workspace. Admins and managers add them; **Rotate** replaces a value (the old one is not kept) and **Delete** removes it. Revealing one is recorded, and engineers need an approved access request. Every add, reveal, rotation and deletion is in the proof record.

### 11.4 Vulnerabilities

**Vulnerabilities** matches installed software against public vulnerability data (OSV; Ubuntu, Debian, Alpine,
Rocky Linux and AlmaLinux today) and lists affected endpoints. Anything on CISA's list of vulnerabilities being
exploited in the wild is marked **actively exploited**, counted at the top and listed first, with CISA's fix-by date
and whether ransomware uses it. Tick **Actively exploited only** to see just those.

### 11.4a Access map

**Governance → Access map** (admins, managers and auditors) shows who can reach what. Left: people. Middle: how
they reach things (full control, operate or read only by role, temporary access grants, the vault). Right: what
they reach (workstations, laptops, servers, virtual machines, network devices, services, vault secrets,
connected tools). Dashed lines show what a role allows; solid lines show an approved grant or an action in the
signed record (choose 7, 30 or 90 days). Hover or Tab to a card to trace its connections; select it to see the
records behind it. **List view** shows the same as a list, and opens by default on phones.

### 11.5 Investigations

On **AI Copilot**, choose an endpoint, describe the problem and **Investigate endpoint**. ProofOS gathers its recent metrics, alerts, services and errors, and lists everything
that was changed on it in the last 72 hours (patches, scripts, commands, rollouts, change records, remote sessions),
taken from the signed record. Changes made in the six hours before the first alert are shown first, as the likeliest
cause, with their proof IDs. It is a lead to check, not a verdict; nothing is changed.

---

## 12. Logs, metrics, traces and dashboards

### 12.1 Send telemetry

1. **Integrations → New connection → OpenTelemetry**. Copy the connection id and token (shown once).
2. Your admin puts them in the OpenTelemetry Collector settings (Operations Manual).
3. Applications send OpenTelemetry data to the collector; it appears under **Telemetry**.

### 12.2 Search

Type in the **Telemetry** search box. Combine terms; all must match.

| Search | Finds |
| --- | --- |
| `service:checkout` | One service |
| `severity:error` | Errors (also fatal and critical) |
| `kind:span` or `kind:log` | Only spans or only logs |
| `duration>500` | Spans slower than 500 ms (also `>=`, `<`, `<=`) |
| `trace:4bf92f…` | Everything in one trace |
| `attr.http.route:/pay` | An attribute value |
| `"card declined"` | An exact phrase |
| `-service:health` | Exclude (minus sign) |

Pick the time range next to the search box. **View trace** shows a request's path across services.

### 12.3 Dashboards

1. **Dashboards → New dashboard name → Create dashboard**.
2. **Add panel**: a fleet count (online, offline, alerts, non-compliant…), a search count, a metric chart, or monitor status.
3. Panels refresh every 30 seconds. **Remove** deletes a panel.

---

## 13. Evidence, audits and reports

- **Proof**: every action as a signed record. **Verify** checks signatures and the chain; independent timestamps show the records existed at a given time.
- **Audit**: run a security, compliance, governance or full audit; download the PDF report.
- **Reports**: workspace summaries and CSV exports of devices, software, tickets, patches and integrations.

When someone asks "who did this, and who approved it?", open the endpoint's **Activity**
tab or search **Proof**.

---

## 14. Admin

### 14.1 People and roles

**Admin → People and roles → Add a person**: email, a temporary password (they should change
it), and a role (section 1). Add a second admin or manager so approvals work.

**Changing or ending someone's access** (admins only, next to each person). Every one of these signs the person out at once:

- **Role**: pick a new one. It applies straight away.
- **Sign out everywhere**: for a lost laptop or phone. They can sign in again.
- **Turn off**: they cannot sign in until you press **Turn on**. Temporary approvals, remote sessions, on-call shifts and alerts to them end.
- **Remove**: permanent. Their open tickets become unassigned. Their time entries, approvals and signed records stay.

You cannot change your own access; ask another admin. Changing your password signs out your other devices. If the person
knew passwords stored in the Vault, change those passwords too: ProofOS cannot take back something they have seen.

### 14.2 Automation rules and approvals

A rule on **Automations** says: when this happens, do that. It can start when a ticket is opened or closed, or when **an endpoint
goes offline**.

- **Offline** means the agent has been silent for 10 minutes, or a network device stopped answering its collector. The rule fires once per outage. A maintenance window holds it back; if the endpoint is still offline when the window ends, it fires then.
- **Only if** limits the rule. For offline rules you can use `device_type`, `hostname` or `os`, for example `{"field":"device_type","op":"eq","value":"server"}`.
- **Run a fix (script)**: an offline endpoint cannot run anything yet. The script is queued, and runs if the endpoint reconnects within 24 hours; after that it expires. The same script is never queued twice for one endpoint. Network devices have no agent, so scripts do not run on them.
- The alert a rule raised closes by itself when the endpoint is back.
- The kill switch stops rules from running scripts. They still notify.

Actions proposed by the AI copilot or automations wait under **Approvals** until someone
chooses **Approve** or **Deny**.

### 14.3 Kill switch (emergency stop)

If automation is doing harm, choose **Engage kill switch**. All scripts, automations and
remediations in your workspace stop until you choose **Release kill switch**. Both are recorded. Other workspaces are
not affected.

### 14.4 Your password

**Admin → My sign-in password**: current password (if you have one), new password (12+ characters), confirm, **Update password**.

---

### 14.5 Plan and billing

**Admin → Plan** shows your plan, how many endpoints you use and the monthly price. The free
Community plan covers 25 endpoints; a banner warns you as you get close, and adding the 26th opens
the upgrade window. Choose a plan, the number of endpoints and monthly or yearly billing, then
**Pay and upgrade** to pay securely on Stripe's page. Your plan changes as soon as the payment
completes. If online payment is not switched on, **Request upgrade** sends the request to iTechSmart.

On a paid plan you are never blocked from adding endpoints: when you go past the number you pay for, your subscription
grows to cover them, prorated for the rest of the billing period, and the change is recorded. It does not shrink on its
own; lower it at renewal.

Self-hosted? Paste the license iTechSmart sends you under **Admin → Plan → License**.

### 14.6 Connections, API keys and other tools

Everything a workspace connects to is set up under **Integrations → Connectors** (Professional and above). Pick the
service, fill in its form and **Save**; then **Test** checks the connection and shows the result.

| Connector | You enter |
| --- | --- |
| ServiceNow, Jira | Address, account and password or API token |
| Slack, Microsoft Teams, PagerDuty | Webhook address or integration key (and PagerDuty's signing secret) |
| AWS, Azure, Google Cloud | A read-only access key |
| Terraform, Ansible | Nothing secret: use the token ProofOS shows |
| Active Directory | The domain controller that has the agent (no domain password is stored) |
| **MCP server** | The server's https address and, if it needs one, an access token. **Test** lists the tools it offers |
| **Other tool (HTTP API)** | The API's https address and key, the header it expects (for example `X-Api-Key`) and a path to test |

How credentials are kept: every password, key and token is encrypted before it is stored, belongs to one workspace
only, and is never sent back to the browser; the form only shows that credentials are saved. To change one, enter
the new value and save. Only admins and managers can add, test or remove connectors, and each change is recorded.
On the hosted service, addresses must use https and cannot point at private networks; a self-hosted server can
allow internal addresses (see the Deployment Guide).

---

## 15. Troubleshooting

| Problem | What to do |
| --- | --- |
| Endpoint stays "awaiting agent" | Check the endpoint can reach your ProofOS address; re-run the install command; check the agent service is running |
| Endpoint went offline | Check power and network; on the endpoint, restart the ProofOS agent service |
| "terminal access needs a time-limited grant…" | Request access (3.5) and ask a second admin or manager to approve it on **Access** |
| "the agent on this device is not connected" | The agent is offline or its live connection is down; wait a minute or restart the agent |
| A command never starts | The endpoint may be locked down (3.8), blocked on the **Agents** page, or the kill switch is engaged |
| Patch stuck on "deploying" | The agent has not reported back; check the run on the endpoint's **Operations** tab |
| No telemetry arriving | Check the collector's connection id and token; the connection's **Last received** time on **Integrations** |
| Remote desktop shows MeshCentral's device list | The endpoint is not linked to its node yet (3.6) |
| Portal contact did not get an email | Email sending is not set up; create a link for them instead (9.3) |

---

## 16. Keyboard shortcuts

| Keys | Action |
| --- | --- |
| Ctrl+K / Cmd+K | Search and jump anywhere |
| Enter | Run a command in the console |
| Shift+Enter | New line in the console |
| Ctrl+Enter | Post a ticket reply |

## 17. Glossary

| Term | Meaning |
| --- | --- |
| Agent | The small program on an endpoint that reports health and runs signed jobs |
| Endpoint | A server, laptop or other managed device |
| Proof record | A signed, chained record of an action that cannot be altered unnoticed |
| SLA / response target | When a ticket must be answered by, from its priority |
| Grant | Time-limited permission approved by a second person |
| Maintenance window | A period when alerts are held back for planned work |
| Posture | Whether an endpoint meets your security baseline |
| Kill switch | Emergency stop for all automation |
