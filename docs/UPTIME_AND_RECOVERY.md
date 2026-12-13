# Uptime and recovery targets

Written 12 December 2026. These are internal targets, **not a promise to customers**. Do not publish an SLA until
ProofOS runs on a server that is not one person's PC.

## Targets

| Measure | Target now (one PC) | Target after the move to our own server | Measured |
|---|---|---|---|
| Availability per month | none promised | 99.5 % (about 3.6 hours down) | not yet measured; no outside monitor is running |
| Data lost if the machine is destroyed (RPO) | under 1 hour | under 15 minutes | by design: change log closed every 30 min and shipped every 15 min |
| Database restored from a backup | under 15 minutes | under 15 minutes | 28 s for the restore step, from the Backblaze copy, 12 Dec 2026 |
| Whole service back on a new machine (RTO) | under 8 hours | under 2 hours | **never timed** |
| Outage noticed | within 1 hour | within 10 minutes | GitHub check written; blocked by an account billing lock |

## What protects the data

- Nightly encrypted database dump and base backup to Backblaze B2 at 2:45 AM. A missed night starts itself.
- Change-log (WAL) shipping every 15 minutes, for recovery to a point in time.
- Restore drill every Sunday on the newest local copy. The Backblaze copy was restored by hand on 12 December 2026;
  repeat that every quarter.

## What a backup does NOT contain

The backups hold the database and the proof ledger. Recovery also needs these, which are **not** in any backup:

| File | Why it matters |
|---|---|
| `%USERPROFILE%\.proofos\backup-encryption.key` | Without it no off-site backup can be opened. Ever. |
| `.env` in the repository folder | `VAULT_KEY` opens stored passwords; `PROOF_SIGNING_SEED_HEX` signs new evidence; `JWT_SECRET` |
| `infra\.env` | database passwords |
| The Mission Control vault env file, if used | integration secrets |
| rclone configuration | access to the Backblaze bucket (a new key can be made from the Backblaze account) |

**Keep a copy of the first two somewhere that is not this PC** (a password manager, or a USB drive locked away), and
update it when they change. Source code is on GitHub.

## Rebuilding on a new machine

1. Install Docker, Git, Python and rclone. Clone the repository.
2. Put back `.env`, `infra\.env` and the encryption key.
3. Download the newest `.tar.enc` from Backblaze and check it: `python scripts/restore_check.py <file> --key <keyfile>`.
4. Start the stack, load the dump into Postgres, and confirm the ledger verifies.
5. Point the domain (Cloudflare tunnel) at the new machine.

Steps 4 and 5 have not been rehearsed end to end. Rehearse them when the new server arrives; that rehearsal is the
first real measurement of recovery time.

## Known weak points

- One PC, one power supply, one internet connection. It shut down unexpectedly five times from 10 to 12 December 2026.
- Services start only after someone signs in to Windows.
- Point-in-time replay from the Backblaze copy has not been drilled (the dump restore has).
