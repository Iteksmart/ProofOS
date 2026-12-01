import React, { useEffect, useState } from "react";
import { DataTable, Empty, Status } from "./Operations";
import { relative, when } from "./shared";

const KINDS = {
  servicenow: { name: "ServiceNow", blurb: "Tickets become incidents; incident updates come back.", fields: [
    ["instance_url", "Instance address", "https://acme.service-now.com"], ["username", "Integration user", "proofos.integration"],
    ["password", "Password", "", "password"]] },
  jira: { name: "Jira", blurb: "Tickets become Jira issues; status, assignee and comments come back.", fields: [
    ["site_url", "Jira site", "https://acme.atlassian.net"], ["project_key", "Project key", "OPS"], ["email", "Account email", "bot@acme.com"],
    ["api_token", "API token", "", "password"], ["issue_type", "Issue type (optional)", "Task"]] },
  slack: { name: "Slack", blurb: "Alerts and urgent tickets posted to a channel, with resolved notices.", fields: [
    ["webhook_url", "Incoming webhook URL", "https://hooks.slack.com/services/...", "password"], ["min_severity", "Minimum severity (info, warning, critical)", "warning"]] },
  teams: { name: "Microsoft Teams", blurb: "Alerts and urgent tickets as cards in a channel (Workflows webhook).", fields: [
    ["webhook_url", "Workflows webhook URL", "https://...logic.azure.com/...", "password"], ["min_severity", "Minimum severity", "warning"]] },
  pagerduty: { name: "PagerDuty", blurb: "Critical alerts page on-call; acknowledging or resolving in PagerDuty acknowledges the alert here.", fields: [
    ["routing_key", "Events API v2 integration key", "32 characters", "password"], ["min_severity", "Minimum severity", "critical"]] },
  terraform: { name: "Terraform", blurb: "Run task: records every plan and apply, and can block applies without an approved change.", fields: [
    ["require_approved_change", "Block applies without an approved ProofOS change", "", "checkbox"]] },
  ansible: { name: "Ansible", blurb: "Dynamic inventory from your endpoints, and a signed record of every playbook run.", fields: [] },
  aws: { name: "AWS", blurb: "Import EC2 instances as endpoints. Read-only: needs ec2:DescribeInstances.", fields: [
    ["access_key_id", "Access key ID", "AKIA..."], ["secret_access_key", "Secret access key", "", "password"], ["regions", "Regions (comma-separated)", "us-east-1, us-west-2"]] },
  azure: { name: "Azure", blurb: "Import virtual machines as endpoints. Read-only: the app needs Reader on the subscription.", fields: [
    ["tenant_id", "Tenant ID", "GUID"], ["client_id", "App (client) ID", "GUID"], ["client_secret", "Client secret", "", "password"], ["subscription_id", "Subscription ID", "GUID"]] },
  gcp: { name: "Google Cloud", blurb: "Import Compute Engine instances. Read-only: the service account needs Compute Viewer.", fields: [
    ["service_account_json", "Service account key (JSON)", "Paste the key file contents", "textarea"]] },
};

export function ConnectorsPanel({ api, apiBase, canWrite }) {
  const [rows, setRows] = useState([]);
  const [kind, setKind] = useState("");
  const [form, setForm] = useState({});
  const [created, setCreated] = useState(null);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(0);
  async function load() { try { setRows(await api("/v1/connectors")); } catch (e) { setNote(e.message); } }
  useEffect(() => { load(); }, []);
  const base = apiBase || window.location.origin;

  async function create(e) {
    e.preventDefault(); setNote("");
    try {
      const c = await api("/v1/connectors", { method: "POST", body: JSON.stringify({ kind, name: form.name || KINDS[kind].name, settings: { ...form, name: undefined } }) });
      setCreated(c); setKind(""); setForm({}); load();
    } catch (err) { setNote(err.message); }
  }
  async function act(c, action) {
    setBusy(c.id); setNote("");
    try {
      const r = await api(`/v1/connectors/${c.id}/${action}`, { method: "POST" });
      setNote(r.last_message || "Done."); load();
    } catch (err) { setNote(err.message); load(); } finally { setBusy(0); }
  }
  async function addSecret(c) {
    const value = window.prompt(`Paste the signing secret PagerDuty showed when you created the webhook for
${base}${c.endpoints.webhook}`);
    if (!value) return;
    try { await api(`/v1/connectors/${c.id}/credentials`, { method: "PUT", body: JSON.stringify({ settings: { webhook_secret: value.trim() } }) }); setNote("Signing secret saved. Acknowledgements in PagerDuty now acknowledge the ProofOS alert."); load(); }
    catch (err) { setNote(err.message); }
  }
  async function remove(c) {
    if (!window.confirm(`Remove the ${c.name} connector? The outside system can no longer reach ProofOS through it.`)) return;
    try { await api(`/v1/connectors/${c.id}`, { method: "DELETE" }); load(); } catch (err) { setNote(err.message); }
  }

  return (
    <section className="card ops-section connectors" aria-label="Connectors">
      <div className="ops-toolbar"><div><h2 className="ops-section-title">Connectors</h2>
        <p className="ops-muted">Connect ServiceNow, Jira, Slack, Teams, PagerDuty, Terraform, Ansible and your cloud accounts. Credentials are encrypted; cloud access is read-only.</p></div></div>
      {note && <p className="ops-note" role="status">{note}</p>}
      {created && <div className="card ops-credential" role="status">
        <div className="ops-toolbar"><strong>{created.name} connected. Copy this token now; it is shown once.</strong><button className="ops-button" onClick={() => setCreated(null)}>Done</button></div>
        <label className="field"><span>Inbound token</span><code className="code-block">{created.inbound_token}</code></label>
        {Object.entries(created.endpoints || {}).map(([k, path]) => <label key={k} className="field"><span>{k.replace("_", " ")} address</span><code className="code-block">{base}{path}</code></label>)}
        <small className="ops-muted">Setup steps for each system are in integrations/README.md{created.kind === "terraform" ? ": use the token as the run task's HMAC key." : "."}</small>
      </div>}
      {canWrite && !kind && <div className="connector-grid">{Object.entries(KINDS).map(([k, v]) =>
        <button key={k} className="card connector-tile" onClick={() => { setKind(k); setForm({}); }}><strong>{v.name}</strong><span>{v.blurb}</span><span className="ops-link">Connect →</span></button>)}</div>}
      {kind && <form className="form-row grid md:grid-cols-2 gap-2" aria-label={`Connect ${KINDS[kind].name}`} onSubmit={create}>
        <h3 className="ops-section-title" style={{ gridColumn: "1 / -1" }}>Connect {KINDS[kind].name}</h3>
        <label className="field"><span>Name</span><input className="field-input" value={form.name || ""} placeholder={KINDS[kind].name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
        {KINDS[kind].fields.map(([key, label, placeholder, type]) => type === "checkbox"
          ? <label key={key} className="check-inline"><input type="checkbox" checked={!!form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.checked })} />{label}</label>
          : type === "textarea"
            ? <label key={key} className="field" style={{ gridColumn: "1 / -1" }}><span>{label}</span><textarea className="field-input mono" rows={5} required placeholder={placeholder} value={form[key] || ""} onChange={(e) => setForm({ ...form, [key]: e.target.value })} /></label>
            : <label key={key} className="field"><span>{label}</span><input className="field-input" type={type || "text"} autoComplete="off" required={!["regions", "issue_type", "min_severity"].includes(key)} placeholder={placeholder} value={form[key] || ""} onChange={(e) => setForm({ ...form, [key]: e.target.value })} /></label>)}
        <span className="ops-head-actions" style={{ gridColumn: "1 / -1" }}><button className="ops-button primary" type="submit">Connect</button><button className="ops-button" type="button" onClick={() => setKind("")}>Cancel</button></span>
      </form>}
      {rows.length ? <DataTable columns={["Connector", "Status", "Last activity", ""]}>
        {rows.map((c) => <tr key={c.id}>
          <td><strong>{c.name}</strong><small>{KINDS[c.kind]?.name || c.kind}{c.config.instance_url ? ` · ${c.config.instance_url}` : ""}{c.config.regions ? ` · ${c.config.regions.join(", ")}` : ""}</small></td>
          <td><Status tone={c.last_status === "ok" ? "good" : c.last_status === "error" ? "bad" : "neutral"}>{c.last_status === "never" ? "not used yet" : c.last_status}</Status></td>
          <td><small title={when(c.last_sync_at)}>{c.last_message || "—"}{c.last_sync_at ? ` · ${relative(c.last_sync_at)}` : ""}</small></td>
          <td className="row-actions">{canWrite && <>
            {["servicenow", "jira", "slack", "teams", "pagerduty", "aws", "azure", "gcp"].includes(c.kind) && <button className="ops-link" disabled={busy === c.id} onClick={() => act(c, "test")}>Test</button>}
            {["servicenow", "jira", "aws", "azure", "gcp"].includes(c.kind) && <button className="ops-link" disabled={busy === c.id} onClick={() => act(c, "sync")}>{busy === c.id ? "Working…" : ["servicenow", "jira"].includes(c.kind) ? "Push open tickets" : "Import instances"}</button>}
            {c.kind === "pagerduty" && <button className="ops-link" onClick={() => addSecret(c)}>Add signing secret</button>}
            <button className="ops-link danger" onClick={() => remove(c)}>Remove</button></>}</td>
        </tr>)}
      </DataTable> : !kind && <Empty title="No connectors yet">Choose a system above to connect it.</Empty>}
    </section>
  );
}
