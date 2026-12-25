> **Draft for approval. Not published.** Every statement below was checked against the code or a test run on
> 12 December 2026. Review it, then say whether to publish it on the website.

# Security and architecture

## How ProofOS is put together

- **Web app and API.** Your browser talks to the ProofOS API over HTTPS. The database is on an internal network that the
  web tier cannot reach directly.
- **Agent.** A small program on each endpoint. It connects out to ProofOS; you do not open inbound ports for it. Jobs it
  receives are signed by the server, and the agent checks the signature against a key it pinned when it was installed.
- **Collector.** An agent on your network that polls switches, routers and firewalls (SNMP), and receives their traps and
  flow records.
- **Backups.** Endpoint data goes from the endpoint to storage you choose, encrypted before it leaves. It does not pass
  through ProofOS. Microsoft 365 data goes from Microsoft to your collector, then to your storage.

## The proof ledger

Actions are written to a ledger. Each record is hashed, signed (Ed25519) and linked to the one before it, so a changed or
removed record is detectable. You can check a single receipt without signing in, and export the ledger to verify it
yourself. Records can also be timestamped by an outside RFC 3161 time authority.

**What this does not mean:** the signing key belongs to ProofOS and is not certified by a third party. The ledger shows
that records have not been altered since they were signed. It is not an independent audit.

## Protecting your account and data

- Passwords are stored as bcrypt hashes. You can add an authenticator-app code to password sign-in, and require it
  for your whole workspace. You can also sign in with a passkey, which a fake sign-in page cannot use. Single sign-on is
  available on plans that include it.
- Stored secrets are encrypted at rest.
- Each workspace's data is separated twice: by the application, and again by rules in the database that hide and refuse
  other workspaces' rows. Both are tested automatically.
- Viewer and auditor roles cannot change anything, apart from their own sign-in and notification settings, access
  requests and grants an administrator approved.
- Each endpoint has its own credential.
- Sign-in attempts are rate limited.
- Automatic fixes and remote commands are limited by role and approval, and a kill switch stops them.

## Resilience

The ProofOS database is backed up off-site every night, with the change log shipped every 15 minutes. Restores are
tested weekly on the local copy, and the off-site copy was restored successfully on 12 December 2026.

## What we have not done yet

We would rather you heard this from us:

- No independent penetration test and no SOC 2 report.
- ProofOS currently runs on a single server, with no availability guarantee.
- The agent is not yet a code-signed installer.

## Reporting a problem

Email **[security contact address]** with what you found. Please do not test against other customers' data.
