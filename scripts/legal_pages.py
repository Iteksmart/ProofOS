"""Generate the public legal pages from one template. Run from anywhere; writes into apps/web/public."""
import pathlib

OUT = pathlib.Path(r"D:\proofos\apps\web\public")
UPDATED = "1 December 2026"
F = lambda s: f'<mark class="fill">[{s}]</mark>'  # noqa: E731 - a fact the owner must supply
CONTACT = '<!--email_off--><a href="mailto:iteksmart@gmail.com">iteksmart@gmail.com</a><!--/email_off-->'  # Cloudflare would otherwise obfuscate it behind a script our CSP blocks
ADDRESS = "a Delaware corporation headquartered in Georgia, United States. Phone: <a href=\"tel:+17062501690\">706-250-1690</a>"
STATE = "the State of Delaware, United States"

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title} · ProofOS</title>
<meta name="description" content="{desc}">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;500;600&family=IBM+Plex+Mono:wght@400;500&family=Fraunces:opsz,wght@9..144,600&display=swap">
<link rel="stylesheet" href="/site.css">
<link rel="stylesheet" href="/legal.css">
<script src="/site.js" defer></script>
</head>
<body>
<div id="site-nav"></div>
<main class="legal">
  <aside class="legal-side" aria-label="Legal pages">
    <h4>Legal</h4>
    <ul>{side}</ul>
  </aside>
  <article>
    <p class="eyebrow">Legal</p>
    <h1>{title}</h1>
    <p class="updated">Last updated {updated}</p>
    {body}
  </article>
</main>
<div id="site-foot"></div>
</body>
</html>
"""

PAGES = [("terms.html", "Terms of service"), ("privacy.html", "Privacy policy"),
         ("refunds.html", "Refunds and cancellation"), ("dpa.html", "Data processing agreement")]

TERMS = f"""
<p class="lede">These terms are an agreement between you (the customer) and iTechSmart Inc. ("iTechSmart", "we") for the use of ProofOS, whether on our hosted service at proofos.itechsmart.dev or installed on your own servers. By creating a workspace, installing ProofOS or paying for a plan, you accept them. If you accept on behalf of an organisation, you confirm you are authorised to bind it.</p>

<h2>1. The service</h2>
<p>ProofOS is IT operations software: endpoint management, patching, monitoring, service desk, remote access, security review and a signed record of actions. The features available depend on your plan, as described on the <a href="/#pricing">pricing page</a>.</p>

<h2>2. Accounts</h2>
<ul>
<li>You must give accurate sign-up information and keep it current.</li>
<li>You are responsible for everything done under your workspace, including by people you invite and by automations you configure.</li>
<li>Keep passwords and agent enrolment tokens secret and tell us promptly at {CONTACT} if you believe your workspace has been compromised.</li>
</ul>

<h2>3. Your responsibilities when managing endpoints</h2>
<p>ProofOS can run commands, install software and change settings on the computers you connect to it. You confirm that:</p>
<ul>
<li>you own the endpoints you manage, or have the owner's permission to manage them;</li>
<li>you will tell people whose devices are managed, where the law requires it;</li>
<li>you review scripts, patches and AI suggestions before approving them. ProofOS records who approved each action, but the decision to run it is yours.</li>
</ul>

<h2>4. Acceptable use</h2>
<p>You must not use ProofOS to access systems without authorisation, distribute malware, attack or disrupt networks, send spam, infringe others' rights, or break the law. You must not try to get around plan limits, licence checks or security controls, or resell the hosted service without a written agreement with us. We may suspend a workspace that is being used this way, and will tell you why unless the law or an active security incident prevents it.</p>

<h2>5. Plans, fees and payment</h2>
<ul>
<li><strong>Community</strong> is free for up to 25 endpoints.</li>
<li><strong>Paid plans</strong> are charged per managed endpoint per month at the prices on the pricing page when you subscribe, with a $99 monthly minimum. Annual billing is charged up front for 12 months at 10 months' price.</li>
<li><strong>Adding endpoints.</strong> On a paid plan, when you register endpoints beyond your current subscription, your subscription increases automatically to cover them. The increase is prorated for the rest of the billing period and charged to your payment method on file. Removing endpoints does not reduce your subscription automatically; you can lower it at your next renewal.</li>
<li><strong>Price changes.</strong> We will give at least 30 days' notice of a price change. At renewal, your per-endpoint price will not rise by more than 5% a year.</li>
<li>Payments are processed by Stripe. Prices exclude taxes; you pay any sales, use or similar taxes that apply.</li>
<li>If a payment fails, your workspace keeps working while Stripe retries the card. If payment is still not made when your licence period ends, the workspace returns to the free Community plan.</li>
</ul>

<h2>6. Cancellation and refunds</h2>
<p>You can cancel at any time. See <a href="/refunds.html">Refunds and cancellation</a> for what happens to your data and when refunds apply.</p>

<h2>7. Your data</h2>
<p>You keep all rights to the data you and your endpoints put into ProofOS ("Customer Data"). You give us permission to host, process and transmit it only to provide and support the service, to keep it secure, and as the law requires. How we handle personal data is described in the <a href="/privacy.html">Privacy policy</a> and, for business customers, the <a href="/dpa.html">Data processing agreement</a>. You can export your data at any time while your workspace is active.</p>

<h2>8. AI features</h2>
<p>Some features use an AI model to summarise tickets, draft scripts or review security. AI output can be wrong. It is offered as a suggestion; ProofOS does not let AI change an endpoint without a person approving it. Data sent to the AI model is limited to what the feature needs and is described in the Privacy policy.</p>

<h2>9. Self-hosted licences</h2>
<p>If you run ProofOS on your own servers, a paid plan comes with a signed licence for the number of endpoints and period you paid for. You may install it for your own organisation or, if you are a managed service provider, for your clients. You may not remove licence checks or share a licence with another organisation. You are responsible for your servers, backups and security.</p>

<h2>10. Availability and support</h2>
<p>We work to keep the hosted service available and to fix problems quickly, but we do not promise it will be uninterrupted or error-free. We may carry out maintenance and will try to schedule it outside business hours. Support is provided by email; the Assured plan includes priority support.</p>

<h2>11. Intellectual property</h2>
<p>iTechSmart owns ProofOS, including its software, design and documentation. These terms give you a right to use it while your workspace or licence is active; they do not transfer ownership. If you send us suggestions, we may use them without obligation to you.</p>

<h2>12. Confidentiality</h2>
<p>Each of us will protect the other's non-public information with reasonable care and use it only for this agreement.</p>

<h2>13. Warranties and disclaimers</h2>
<p>We will provide the service with reasonable skill and care. Apart from that, and to the extent the law allows, ProofOS is provided "as is", without other warranties, express or implied, including fitness for a particular purpose and non-infringement.</p>

<h2>14. Limitation of liability</h2>
<p>To the extent the law allows: neither party is liable for indirect, incidental, special or consequential losses, or for lost profits, revenue or data; and each party's total liability under these terms is limited to the fees you paid us in the 12 months before the claim. These limits do not apply to your payment obligations, a breach of section 4, or liability that cannot be limited by law.</p>

<h2>15. Indemnity</h2>
<p>You will defend us against third-party claims arising from endpoints you managed without authorisation or from your breach of section 4, and pay resulting costs and damages.</p>

<h2>16. Suspension and termination</h2>
<p>Either party may end this agreement if the other materially breaches it and does not fix the breach within 30 days of notice. We may suspend access immediately to stop a security threat or unlawful use. When the agreement ends, you may export your data for 30 days, after which we delete it as described in the Privacy policy.</p>

<h2>17. Changes to these terms</h2>
<p>We may update these terms. For material changes we will give at least 30 days' notice by email or in the app. Continuing to use ProofOS after a change takes effect means you accept it.</p>

<h2>18. General</h2>
<p>These terms are governed by the laws of {STATE}, without regard to conflict-of-law rules, and disputes will be heard in the state or federal courts located in Delaware, unless both parties agree otherwise. If any part is unenforceable, the rest stays in effect. Neither party may assign this agreement without consent, except to a successor of its business. Neither party is liable for delays caused by events beyond its reasonable control.</p>

<h2>Contact</h2>
<p>iTechSmart Inc., {ADDRESS}. Email: {CONTACT}.</p>
"""

PRIVACY = f"""
<p class="lede">This policy explains what personal data ProofOS collects, why, who it is shared with and your choices. It covers our website and the hosted service at proofos.itechsmart.dev. iTechSmart Inc. is the controller for account and billing data; for data inside your workspace (your endpoints, tickets and users), you are the controller and we process it for you under the <a href="/dpa.html">Data processing agreement</a>.</p>

<h2>What we collect</h2>
<table>
<thead><tr><th>Data</th><th>Examples</th><th>Why</th></tr></thead>
<tbody>
<tr><td>Account</td><td>Name, email, workspace name, password (stored only as a hash), sign-in times</td><td>To create and secure your account</td></tr>
<tr><td>Billing</td><td>Plan, endpoint count, Stripe customer and subscription IDs. Card details go directly to Stripe; we never see or store them.</td><td>To charge for paid plans and issue licences</td></tr>
<tr><td>Endpoint data</td><td>Hostname, operating system, hardware, installed software, patch and security status, IP addresses, logged-on user names, event logs, script output</td><td>To manage, patch, monitor and secure the endpoints you connect</td></tr>
<tr><td>Service desk data</td><td>Tickets, notes, customer contacts, time entries, invoices</td><td>To run your service desk</td></tr>
<tr><td>Activity record</td><td>Who did what, when, where and why, signed and chained</td><td>To give you tamper-evident proof of every action</td></tr>
<tr><td>Remote sessions</td><td>Recordings of remote terminal and desktop sessions, when you use them</td><td>Accountability for privileged access</td></tr>
<tr><td>Technical</td><td>IP address, browser type, request logs</td><td>Security, abuse prevention and troubleshooting</td></tr>
</tbody>
</table>
<p>We do not sell personal data, and we do not use your workspace data to advertise to you or to train AI models.</p>

<h2>Who we share it with</h2>
<p>Only with service providers who help us run ProofOS, under contracts that limit their use of it:</p>
<ul>
<li><strong>Stripe</strong>: payment processing.</li>
<li><strong>Cloudflare</strong>: secure network delivery of the website, app and agent connections.</li>
<li><strong>Backblaze</strong>: stores our encrypted backups. The data is encrypted before it leaves our servers, and Backblaze cannot read it.</li>
<li><strong>NVIDIA</strong>: hosts the AI model used by AI features, when you use them. Only the data a feature needs is sent (for example, the facts for a security review or the text of a ticket).</li>
<li><strong>Google</strong>: only if you choose to sign in with Google.</li>
<li><strong>Email delivery provider</strong>: account and password-reset emails. We will name it here when it is in use.</li>
</ul>
<p>Integrations you connect yourself (ServiceNow, Jira, Slack, Teams, PagerDuty, AWS, Azure, Google Cloud and others) receive the data you configure them to receive. We may also disclose data when the law requires it or to protect people's safety, and we will tell you about such requests where we are allowed to.</p>

<h2>Where it is stored</h2>
<p>The hosted service runs on servers in the United States (Georgia). Self-hosted installations keep data on your own servers; we receive none of it except licence checks (licence key and endpoint count).</p>

<h2>How long we keep it</h2>
<ul>
<li>Workspace data: while your workspace is active, then deleted within 30 days of closure, after the export period described in the terms.</li>
<li>Backups: daily copies on our servers are kept for 7 days. Encrypted off-site copies are locked against change for 30 days and then deleted.</li>
<li>Billing records: as long as tax law requires (typically 7 years).</li>
<li>Signed activity records are designed not to be altered; they are deleted with the workspace.</li>
</ul>

<h2>Security</h2>
<p>Data is encrypted in transit. Passwords are hashed, stored credentials are encrypted, every action is signed, and access by our staff is limited and recorded. No system is perfectly secure; if a breach affects your personal data we will tell you without undue delay.</p>

<h2>Your rights</h2>
<p>Depending on where you live (including under GDPR and California law), you may have the right to access, correct, export or delete your personal data, to object to or restrict processing, and to complain to a data protection authority. Email {CONTACT} and we will respond within 30 days. If your data is in a workspace run by your employer or IT provider, contact them first; we will help them answer you.</p>

<h2>Cookies</h2>
<p>We use only the storage needed to keep you signed in and remember settings. We do not use advertising or tracking cookies.</p>

<h2>Children</h2>
<p>ProofOS is a business service and is not meant for children under 16.</p>

<h2>Changes</h2>
<p>We will post changes here and, for material changes, tell account owners by email or in the app.</p>

<h2>Contact</h2>
<p>iTechSmart Inc., {ADDRESS}. Email: {CONTACT}.</p>
"""

REFUNDS = f"""
<p class="lede">You can cancel a paid ProofOS plan at any time. Here is what happens and when you get money back.</p>

<h2>Cancelling</h2>
<ul>
<li>To cancel, email {CONTACT} from the workspace owner's address, or use the billing link in the app when it is available.</li>
<li>Your paid plan stays active until the end of the period you have paid for. After that the workspace returns to the free Community plan.</li>
<li>Nothing is deleted when you cancel. Features above Community become unavailable, and if you have more than 25 endpoints you cannot add new ones until you upgrade again or reduce the count.</li>
<li>To close your workspace entirely and have your data deleted, ask us. You will have 30 days to export it first.</li>
</ul>

<h2>Refunds</h2>
<ul>
<li><strong>Monthly plans:</strong> no refunds for the current month. Cancelling stops the next charge.</li>
<li><strong>Annual plans:</strong> a full refund if you cancel within 14 days of the first annual payment. After that, the plan runs to the end of the year and is not refunded.</li>
<li><strong>Endpoints added mid-period:</strong> prorated charges for added endpoints are not refunded, but you can lower your endpoint count at renewal.</li>
<li><strong>Our mistakes:</strong> if you were charged in error, or the hosted service had a serious outage that we caused, contact us and we will refund or credit the affected amount.</li>
<li>Refunds go back to the original payment method through Stripe, usually within 5 to 10 business days.</li>
</ul>

<h2>Failed payments</h2>
<p>If a card payment fails, Stripe retries it automatically and your workspace keeps working in the meantime. If it is still unpaid when the licence period ends, the workspace returns to Community; nothing is deleted.</p>

<h2>Where the law gives you more</h2>
<p>Nothing here limits rights you have under consumer protection law where you live.</p>

<h2>Contact</h2>
<p>Billing questions: {CONTACT}.</p>
"""

DPA = f"""
<p class="lede">This Data Processing Agreement ("DPA") forms part of the <a href="/terms.html">Terms of service</a> between the customer ("Controller") and iTechSmart Inc. ("Processor") when ProofOS processes personal data on the customer's behalf. It is designed to meet Article 28 of the EU and UK GDPR and similar laws. Business customers who need a signed copy can request one at {CONTACT}.</p>

<h2>1. Scope and roles</h2>
<p>The customer is the controller of personal data in its workspace (users, endpoint data, tickets, contacts, recordings). iTechSmart processes it only to provide ProofOS. Details of the processing are in Annex 1 below.</p>

<h2>2. Instructions</h2>
<p>We process personal data only on the customer's documented instructions, which are the terms, this DPA and the customer's use and configuration of ProofOS, unless the law requires otherwise, in which case we will tell the customer first if we are allowed to.</p>

<h2>3. Confidentiality</h2>
<p>Everyone at iTechSmart who can access customer personal data is bound by confidentiality and has access only as far as their job requires. Access is recorded.</p>

<h2>4. Security</h2>
<p>We maintain the technical and organisational measures in Annex 2 and may improve them, but will not reduce overall protection.</p>

<h2>5. Sub-processors</h2>
<p>The customer authorises the sub-processors listed in Annex 3. We will give at least 30 days' notice of a new sub-processor by updating this page and emailing account owners. The customer may object on reasonable data protection grounds; if we cannot resolve the objection, the customer may cancel and receive a refund of prepaid fees for the remaining period. We impose data protection terms on each sub-processor at least as protective as this DPA and remain responsible for them.</p>

<h2>6. Helping the customer</h2>
<p>Taking into account the nature of the processing, we will help the customer respond to data subject requests (ProofOS also provides export and deletion tools), and with security, breach notification, data protection impact assessments and consultations with authorities.</p>

<h2>7. Personal data breaches</h2>
<p>We will notify the customer without undue delay, and within 48 hours, after becoming aware of a breach affecting its personal data, with the information then available, and keep the customer updated.</p>

<h2>8. Deletion and return</h2>
<p>When the service ends, the customer may export its data for 30 days. We then delete it, and backups expire on their normal cycle, unless the law requires us to keep it.</p>

<h2>9. Audits</h2>
<p>We will make available the information needed to show compliance with this DPA, including the signed activity record of the customer's own workspace. If that is not enough, the customer may audit once a year with 30 days' notice, at its own cost, during business hours, under confidentiality.</p>

<h2>10. International transfers</h2>
<p>Where personal data is transferred from the EEA, UK or Switzerland to a country without an adequacy decision, the parties agree to the European Commission's Standard Contractual Clauses (Module 2, controller to processor) and the UK Addendum, which are incorporated by reference.</p>

<h2>11. Liability and precedence</h2>
<p>Liability under this DPA is subject to the limits in the terms. If this DPA conflicts with the terms on personal data, this DPA prevails.</p>

<h2>Annex 1: Details of processing</h2>
<table><tbody>
<tr><th>Subject matter and duration</th><td>Providing ProofOS for the term of the customer's subscription and the 30-day export period</td></tr>
<tr><th>Nature and purpose</th><td>Hosting, storing, analysing and transmitting data to manage, secure and support the customer's endpoints and service desk</td></tr>
<tr><th>Data subjects</th><td>The customer's staff and users, its clients' staff, and people who use managed endpoints</td></tr>
<tr><th>Categories of data</th><td>Names, emails, phone numbers, user names, IP addresses, device and software details, logs, ticket content, time records, session recordings</td></tr>
<tr><th>Special categories</th><td>None intended. The customer should not put special-category data into tickets or scripts.</td></tr>
</tbody></table>

<h2>Annex 2: Security measures</h2>
<ul>
<li>Encryption in transit (TLS) for the website, app, API and agent connections; agent commands are signed and verified by the agent.</li>
<li>Passwords hashed; stored credentials encrypted; secrets kept outside the codebase.</li>
<li>Role-based access, second-person approval for privileged access and remote sessions, and time-limited elevation.</li>
<li>Every action recorded in a signed, hash-chained log that shows any alteration.</li>
<li>Per-visitor rate limits on sign-in; developer API documentation not exposed publicly.</li>
<li>Automated security checks on each release: dependency vulnerability audits, secret scanning and a software bill of materials.</li>
<li>Database backups with restore testing.</li>
</ul>

<h2>Annex 3: Sub-processors</h2>
<table>
<thead><tr><th>Sub-processor</th><th>Purpose</th><th>Location</th></tr></thead>
<tbody>
<tr><td>Stripe, Inc.</td><td>Payment processing</td><td>United States</td></tr>
<tr><td>Cloudflare, Inc.</td><td>Network delivery and protection</td><td>Global</td></tr>
<tr><td>Backblaze, Inc.</td><td>Encrypted off-site backups (encrypted before upload)</td><td>United States</td></tr>
<tr><td>NVIDIA Corporation</td><td>AI model hosting for AI features</td><td>United States</td></tr>
<tr><td>Google LLC</td><td>Sign-in with Google, only when used</td><td>United States</td></tr>
<tr><td>Email delivery provider (named here when in use)</td><td>Account and notification email</td><td>United States</td></tr>
</tbody>
</table>
"""

BODIES = {"terms.html": (TERMS, "The terms for using ProofOS, hosted or self-hosted."),
          "privacy.html": (PRIVACY, "What personal data ProofOS collects, why, who it is shared with and your rights."),
          "refunds.html": (REFUNDS, "How to cancel ProofOS and when refunds apply."),
          "dpa.html": (DPA, "The ProofOS data processing agreement for business customers.")}

for name, title in PAGES:
    side = "".join(f'<li><a href="/{n}"{" aria-current=\"page\"" if n == name else ""}>{t}</a></li>' for n, t in PAGES)
    body, desc = BODIES[name]
    (OUT / name).write_text(PAGE.format(title=title, desc=desc, side=side, updated=UPDATED, body=body.strip()), encoding="utf-8")
    print("wrote", name)
