# ProofOS integrations

Create each connector in ProofOS under **Integrations → Connectors** (Professional plan or above).
Credentials you enter are encrypted at rest. Each connector shows an **inbound token** once; the
outside system uses it to call ProofOS. Keep it in that system's secret store.

| System | What it does | Direction |
| --- | --- | --- |
| Jira | Tickets become issues; status, assignee and new comments come back | Both |
| Slack / Microsoft Teams | Alerts at or above a chosen severity and new urgent/high tickets, plus resolved notices | ProofOS → chat |
| PagerDuty | Critical alerts trigger incidents (Events API v2) that resolve when the alert clears; acknowledging or resolving in PagerDuty acknowledges the ProofOS alert | Both |
| Active Directory / Group Policy | Computers imported as endpoints; findings on stale and unsupported computers, stale and never-expiring accounts, admin group size, password policy, unlinked or disabled GPOs; Group Policy applied per computer | AD → ProofOS (read-only, via the agent on a domain controller) |
| ServiceNow | Tickets become incidents; incident updates (state, priority, assignee, comments, work notes) come back | Both |
| Terraform (HCP Terraform / Terraform Enterprise) | Run task: records every plan/apply in the proof ledger and can block applies without an approved ProofOS change | Terraform → ProofOS |
| Ansible | Dynamic inventory from ProofOS endpoints; callback plugin records each playbook run and alerts on failed hosts | Both |
| AWS | Imports EC2 instances as endpoints (read-only) | ProofOS → AWS |
| Azure | Imports virtual machines as endpoints (read-only) | ProofOS → Azure |
| Google Cloud | Imports Compute Engine instances as endpoints (read-only) | ProofOS → GCP |

## ServiceNow

1. In ServiceNow, create an integration user with the `itil` role (or an OAuth client).
2. In ProofOS, add a ServiceNow connector with the instance address (`https://<name>.service-now.com`) and that user's credentials. Choose **Test**, then **Sync** to push open tickets.
3. To send incident changes back, add an **async business rule** on the Incident table (after update) with this script, storing the inbound token in a system property:

```javascript
(function executeRule(current, previous) {
    if (!current.correlation_id.toString().startsWith('proofos:')) return;
    var r = new sn_ws.RESTMessageV2();
    r.setEndpoint('https://<your-proofos>/v1/connectors/<connector-id>/servicenow/webhook');
    r.setHttpMethod('POST');
    r.setRequestHeader('Content-Type', 'application/json');
    r.setRequestHeader('X-Integration-Token', gs.getProperty('proofos.inbound_token'));
    r.setRequestBody(JSON.stringify({
        sys_id: current.sys_id.toString(), number: current.number.toString(),
        state: current.state.toString(), priority: current.priority.toString(),
        assigned_to: current.assigned_to.getDisplayValue(),
        comments: current.comments.getJournalEntry(1), work_notes: current.work_notes.getJournalEntry(1)
    }));
    r.executeAsync();
})(current, previous);
```

ProofOS ignores text it wrote itself (marked `[ProofOS]`), so updates never bounce back and forth.

## Active Directory and Group Policy

1. Install the ProofOS agent on a domain controller (or a server with RSAT and the `ActiveDirectory` and `GroupPolicy`
   PowerShell modules) running as an account that can read the directory. No domain passwords are stored in ProofOS.
2. In ProofOS add an **Active Directory** connector and choose that server. **Collect now** queues a signed, read-only
   PowerShell job; **View directory** shows the domain summary, findings and every GPO, and imports enabled computers as endpoints
   (matched to existing endpoints by name).
3. On any Windows endpoint: **Operations → Event log and services → Group Policy applied** shows `gpresult` for the computer.

The AI security review (Posture page) includes the Active Directory findings.

## Jira

1. Create an API token at id.atlassian.com → Security → API tokens (for a bot account with access to the project).
2. In ProofOS add a Jira connector: site (`https://<name>.atlassian.net`), project key, the account email and token.
3. In Jira: **Settings → System → WebHooks → Create**. URL: `https://<your-proofos>/v1/connectors/<id>/jira/webhook?token=<inbound token>`,
   events *Issue updated* and *Comment created*, JQL `labels = proofos`.

Resolving a ticket moves the issue through any available transition into a *Done* status. Text ProofOS wrote is marked
`[ProofOS]` and ignored when it comes back.

## Slack, Microsoft Teams and PagerDuty

| Service | Where to get the address or key |
| --- | --- |
| Slack | api.slack.com/apps → your app → Incoming Webhooks → *Add New Webhook to Workspace* |
| Teams | In the channel: **Workflows → "Post to a channel when a webhook request is received"**; copy the URL |
| PagerDuty | Service → Integrations → *Events API V2* → copy the integration key |

**Minimum severity** defaults to *warning* for chat and *critical* for PagerDuty. Every alert path (monitors,
thresholds, offline endpoints, Ansible failures, external alerts) is covered, and cleared alerts send a resolve.
Use **Test** to post a test message, or for PagerDuty a test incident that resolves itself immediately.

### PagerDuty acknowledgements back into ProofOS

1. In PagerDuty: **Integrations → Generic Webhooks (v3) → New Webhook**. URL: the connector's webhook address
   (`https://<your-proofos>/v1/connectors/<id>/pagerduty/webhook`), scope: the service ProofOS pages, events
   *incident.acknowledged*, *incident.resolved*, *incident.unacknowledged*, *incident.reopened*.
2. PagerDuty shows a **signing secret** once. In ProofOS choose **Add signing secret** on the PagerDuty connector and paste it.

Acknowledging or resolving the incident acknowledges the ProofOS alert and notes who did it; reopening it reopens
the alert. Each change is a signed record. Requests without a valid signature are refused, and these changes are
not echoed back to PagerDuty, though Slack and Teams still hear about them.

## Terraform

In HCP Terraform: **Organization settings → Run tasks → Create**. URL:
`https://<your-proofos>/v1/connectors/<connector-id>/terraform/run-task`, HMAC key: the connector's
inbound token. Attach it to workspaces at the *pre-apply* stage, enforcement *mandatory* if you want
ProofOS to block. Or with Terraform:

```hcl
resource "tfe_organization_run_task" "proofos" {
  organization = "acme"
  name         = "proofos"
  url          = "https://app.example.com/v1/connectors/12/terraform/run-task"
  hmac_key     = var.proofos_inbound_token
  enabled      = true
}

resource "tfe_workspace_run_task" "payments_prod" {
  workspace_id      = tfe_workspace.payments_prod.id
  task_id           = tfe_organization_run_task.proofos.id
  enforcement_level = "mandatory"
  stages            = ["pre_apply"]
}
```

With **Require an approved change** switched on, a real (not speculative) run passes only while an
approved ProofOS change whose title or description names the workspace is inside its window. The kill
switch fails every run. Every check is a signed record.

## Ansible

```bash
export PROOFOS_URL=https://app.example.com PROOFOS_CONNECTOR_ID=12 PROOFOS_CONNECTOR_TOKEN=...
ansible-inventory -i integrations/ansible/proofos_inventory.py --graph
```

Add `callback_plugins = integrations/ansible/callback_plugins` and `callbacks_enabled = proofos` to
`ansible.cfg` to record runs.

## Cloud accounts (read-only)

| Cloud | Give ProofOS | Least privilege |
| --- | --- | --- |
| AWS | Access key id and secret of an IAM user or role, and the regions | `ec2:DescribeInstances` only |
| Azure | Tenant id, app (client) id, client secret, subscription id | **Reader** on the subscription |
| Google Cloud | A service-account key file (JSON) | **Compute Viewer** on the project |

Choose **Sync** to import instances. Each becomes an endpoint (type *server*); running instances
show online, stopped ones offline. Install the ProofOS agent on an instance to manage it fully.
Imports count toward the plan's endpoint limit; instances over the limit are skipped and reported.
