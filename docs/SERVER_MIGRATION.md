# Moving ProofOS to the ordered server

Prep only. Nothing here has been run on the server. **Rule above all others: only one stack ever writes.** Two writers fork the signed ledger.

## Before the rehearsal
- [ ] Off-PC copies of: backup key, `.env`, `infra/.env`, the vault env file (`proofos.env`), rclone config
- [ ] Server: Ubuntu 24.04, SSH keys only, firewall with no inbound web ports, automatic updates, Docker, rclone, `python3` with `cryptography` and `httpx`
- [ ] Repo at `/opt/proofos`; key at `/etc/proofos/backup-encryption.key`; set `VAULT_ENV_DIR` for Compose
- [ ] `install -d -o 70 -g 70 -m 700 /opt/proofos/backups/wal-archive` (Postgres must be able to write it)

## 1. Rehearsal (time every step)
Keep the copy silent: in its env files remove the SMTP, Stripe and Google settings, give it no tunnel for the real hostname, and point backups at a folder: `PROOFOS_BACKUP_REMOTE=/var/tmp/rehearsal`. **Do not run `install-timers.sh`.**

| # | Step | Pass when | Time taken |
|---|---|---|---|
| 1 | Fetch latest base backup/dump from Backblaze and decrypt | files open | |
| 2 | `python3 scripts/restore_check.py <archive> --key <key>` | 5 checks PASS | |
| 3 | Start postgres, load the dump | row counts match manifest | |
| 4 | Start the rest of the stack | containers healthy | |
| 5 | Add the reverse proxy rules below | each rule checked | |
| 6 | Sign in, verify a proof record, enrol one test agent (temporary hostname) | all work | |
| 7 | `PROOFOS_FORCE_DRILL=1 bash infra/linux/backup.sh`, then `wal-ship.sh`, then `python3 scripts/pitr.py drill` | exit 0 | |
| 8 | Note what fails for lack of the services left on the PC | list written | |
| | **Total (gives the real downtime figure)** | | |

Reverse proxy rules (today done by the shared nginx on the PC, in front of port 15290): 404 for `/docs`, `/redoc`, `/openapi.json`, `/v1/automation/`; pass `CF-Connecting-IP` as `X-Real-IP` and `X-Forwarded-For`; `X-Forwarded-Proto https`; websocket upgrade on `/v1/agent/ws`, `/v1/ws/`, `/ws`; max body 8M.

## 2. Cutover (quiet hour; announce first)
1. [ ] Restore the real SMTP, Stripe and Google settings on the server; wipe the rehearsal database
2. [ ] On the PC: disable the "ProofOS Offsite Backup" and "ProofOS WAL Shipping" tasks
3. [ ] On the PC: `docker stop infra-web-1 infra-api-1 infra-proof-1`
4. [ ] Record ledger head digest ______________ and record count ______
5. [ ] Final dump on the PC (`python scripts/backup.py`), copy over SSH, restore on the server
6. [ ] On the server, before starting api: head digest and count **identical** to step 4
7. [ ] Start the server stack
8. [ ] DNS/TLS: create a **new** tunnel for `proofos.itechsmart.dev` only and route that name to it. Leave the shared PC tunnel serving the other sites. TLS ends at Cloudflare
9. [ ] Health: `/health` ok, sign-in, Google sign-in, one email, Stripe webhook delivery, agent check-in and one signed job, live console (websocket), proof verification, blocked paths return 404
10. [ ] First new ledger record chains from the recorded head
11. [ ] `sudo bash infra/linux/install-timers.sh`; check the next backup really lands in Backblaze

## 3. Rollback
| Trigger | Decide within | Action |
|---|---|---|
| Restore check fails, or head/count differ (step 6) | immediately | A |
| Stack not healthy | 30 min after step 7 | A or B |
| Sign-in, agents, webhooks or proof verification broken | 60 min after step 8 | B |
| Suspected second writer or broken chain | immediately | stop **both**, investigate, then B |

**A. Nothing written on the server:** stop the server stack, start the PC containers, route the name back to the PC tunnel, re-enable the two PC tasks.

**B. Data written on the server:** stop server web/api/proof; dump the server database; restore it on the PC; confirm head digest and count match the server's; only then start the PC containers, route the name back and re-enable the tasks. Starting the old PC database instead loses data and forks the ledger.

Keep the PC's database untouched and its stack stopped for 14 days.

## Undecided before cutover
The API calls services that stay on the PC (MCP 3200, ProofLink 8004, ledger 8064, ITSM 8063, ProofLink Plus 18610, AI bridge 8089). For each: move it, reach it over a private network, or accept that the feature is off.
