# Things to test on the live site

Use a test workspace or your own machines. Tick each one, and note anything confusing.

| # | Where | Do this | You should see |
| --- | --- | --- | --- |
| 1 | Admin, Multi-factor sign-in | Set up with your phone, sign out, sign in | A code is asked for; a recovery code also works |
| 2 | Import & M365 backup, ticket history | Choose a ticket CSV, **Check the tickets** | Counts by status; nothing changes until you import |
| 3 | Import & M365 backup, devices | Choose a device export | New devices and clients listed before import |
| 4 | Reports, Client readiness report | Pick a client, **Print or save as PDF** | One report; missing data says so |
| 5 | Monitor, then Nemotron auto-fix | Add a service check (from the agent) for a harmless service, turn on **Restart the stopped service**, stop the service | A ticket opens, the service starts, the ticket closes. Needs auto-fix on and Nemotron reachable |
| 6 | Continuum | Add a service with an endpoint that is backed up and restore-tested until it shows ready, then disable its backup and wait | A "readiness dropped" ticket once the backup is older than the target (checked every 15 minutes) |
| 7 | Tickets, then Playbooks | Resolve a ticket, draft a playbook from it, approve, apply to another | Steps added to the second ticket |
| 8 | Proof | Open one receipt's public check link in a private window | Verified, without signing in |
| 9 | Threat defence | Switch it on for a test endpoint | Events arrive from a Windows endpoint |
| 10 | Backups | Back up a test folder to S3 or B2, then run a restore test | Both succeed |

Needs equipment or accounts you may not have yet: a real switch (LLDP, SNMP traps, NetFlow), a server with iDRAC or iLO,
a Microsoft 365 tenant, ConnectWise or Autotask.

The one-file Windows agent is not offered by the site. To try it, copy `apps\\agent\\dist\\proofos-agent.exe` to a test
machine and use the same enroll command with the program in place of `python proofos-agent.pyz`.
