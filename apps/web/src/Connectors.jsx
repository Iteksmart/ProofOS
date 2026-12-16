import PasswordInput from "./PasswordInput.jsx";
import { askConfirm } from "./ConfirmDialog.jsx";
import React, { useEffect, useState } from "react";
import { DataTable, Empty, Status } from "./Operations";
import { relative, when } from "./shared";

const KINDS = {
  active_directory: { name: "Active Directory", blurb: "Computers, user hygiene, admin groups, password policy and Group Policy, read by the agent on a domain controller. No domain passwords stored.", fields: [
    ["dc_device_id", "Domain controller (with the ProofOS agent)", "", "device"]] },
  servicenow: { name: "ServiceNow", blurb: "Tickets become incidents; incident updates come back.", fields: [
    ["instance_url", "Instance address", "https://acme.service-now.com"], ["username", "Integration user", "proofos.integration"],
    ["password", "Password", "", "password"]] },
  mcp_server: { name: "MCP server", blurb: "Connect any remote MCP server (Streamable HTTP). Test lists the tools it offers. The token is stored encrypted and never shown again.", fields: [
    ["url", "MCP server address", "https://tools.example.com/mcp"], ["token", "Access token (optional)", "", "password"],
    ["auth_header", "Header name (optional)", "Authorization"], ["auth_scheme", "Scheme (optional; none = send the token as-is)", "Bearer"]] },
  http_api: { name: "Other tool (HTTP API)", blurb: "Any service with an API key: backup, email security, documentation, billing. Test calls the address you give with the key.", fields: [
    ["base_url", "API address", "https://api.vendor.com"], ["api_key", "API key", "", "password"], ["auth_header", "Header name (optional)", "Authorization"],
    ["auth_scheme", "Scheme (optional; none = send the key as-is)", "Bearer"], ["test_path", "Path to test (optional)", "/"]] },
  jira: { name: "Jira", blurb: "Tickets become Jira issues; status, assignee and comments come back.", fields: [
    ["site_url", "Jira site", "https://acme.atlassian.net"], ["project_key", "Project key", "OPS"], ["email", "Account email", "bot@acme.com"],
    ["api_token", "API token", "", "password"], ["issue_type", "Issue type (optional)", "Task"]] },
  connectwise: { name: "ConnectWise Manage", blurb: "Tickets become service tickets on one board for one company; status and owner come back through a ConnectWise callback. Names (board, status, priority) must match your ConnectWise setup. Not yet tried on a live instance: test with a sandbox company first.", fields: [
    ["site_url", "ConnectWise site", "https://api-na.myconnectwise.net"], ["company_id", "Company ID (the one you log in with)", "acme"], ["client_id", "Client ID (from developer.connectwise.com)", "", "password"],
    ["public_key", "API member public key", "", "password"], ["private_key", "API member private key", "", "password"], ["board", "Service board", "Service Desk"],
    ["company_identifier", "Company identifier tickets are filed under", "AcmeDental"], ["status_closed", "Status for resolved tickets (optional)", "Closed"]] },
  autotask: { name: "Autotask PSA", blurb: "Tickets become Autotask tickets for one company; notes go across and the status of linked tickets is read back when you press Push open tickets. Status and priority numbers differ per Autotask setup. Not yet tried on a live instance: test with a sandbox company first.", fields: [
    ["site_url", "Autotask zone address", "https://webservices5.autotask.net"], ["integration_code", "API integration code", "", "password"], ["username", "API user", "api@acme.com"],
    ["secret", "API secret", "", "password"], ["company_id", "Company ID (number)", "29682104"], ["queue_id", "Queue ID (optional)", ""],
    ["status_new", "New status ID (optional)", "1"], ["status_complete", "Complete status ID (optional)", "5"]] },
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
  const [devices, setDevices] = useState([]);
  const [directory, setDirectory] = useState(null);
  useEffect(() => { let org = ""; try { org = localStorage.getItem("proofos_org") || ""; } catch { /* private mode */ }
    if (org) api(`/v1/devices?org_id=${org}`).then(setDevices).catch(() => setDevices([])); }, []);
  const [ticketed, setTicketed] = useState({});
  async function ticketFor(f) {
    const id = directory.connector_id;
    try {
      const r = await api(`/v1/connectors/${id}/active-directory/ticket`, { method: "POST", body: JSON.stringify({ title: f.title }) });
      setTicketed((t) => ({ ...t, [f.title]: r.created ? `Ticket #${r.ticket_id} created` : `Already ticket #${r.ticket_id}` }));
    } catch (e) { setTicketed((t) => ({ ...t, [f.title]: e.message })); }
  }
  async function viewDirectory(c) {
    try { setDirectory({ name: c.name, connector_id: c.id, ...(await api(`/v1/connectors/${c.id}/active-directory`)) }); } catch (err) { setNote(err.message); }
  }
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
    if (!await askConfirm(`Remove the ${c.name} connector? The outside system can no longer reach ProofOS through it.`)) return;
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
        {KINDS[kind].fields.map(([key, label, placeholder, type]) => type === "device"
          ? <label key={key} className="field"><span>{label}</span><select className="field-input" required value={form[key] || ""} onChange={(e) => setForm({ ...form, [key]: Number(e.target.value) })}>
              <option value="">Choose a Windows server…</option>{devices.filter((d) => (d.os || "").toLowerCase().startsWith("windows")).map((d) => <option key={d.id} value={d.id}>{d.hostname}{d.agent_version ? "" : " (no agent yet)"}</option>)}</select></label>
          : type === "checkbox"
          ? <label key={key} className="check-inline"><input type="checkbox" checked={!!form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.checked })} />{label}</label>
          : type === "textarea"
            ? <label key={key} className="field" style={{ gridColumn: "1 / -1" }}><span>{label}</span><textarea className="field-input mono" rows={5} required placeholder={placeholder} value={form[key] || ""} onChange={(e) => setForm({ ...form, [key]: e.target.value })} /></label>
            : <label key={key} className="field"><span>{label}</span><PasswordInput className="field-input" type={type || "text"} autoComplete={type === "password" ? "new-password" : "off"} required={!["regions", "issue_type", "min_severity"].includes(key)} placeholder={placeholder} value={form[key] || ""} onChange={(e) => setForm({ ...form, [key]: e.target.value })} /></label>)}
        <span className="ops-head-actions" style={{ gridColumn: "1 / -1" }}><button className="ops-button primary" type="submit">Connect</button><button className="ops-button" type="button" onClick={() => setKind("")}>Cancel</button></span>
      </form>}
      {directory && <section className="card ops-section" aria-label="Active Directory">
        <div className="ops-toolbar"><h3 className="ops-section-title">Active Directory · {directory.summary?.domain || directory.name}</h3><button className="ops-button" onClick={() => setDirectory(null)}>Close</button></div>
        {!directory.collected ? <p className="ops-muted">{directory.pending ? "Collection is running on the domain controller. Check back in a minute." : directory.error ? `The last collection failed: ${directory.error}` : "Nothing collected yet. Choose Collect now."}</p> : <>
          <p className="ops-muted">{directory.summary.enabled_computers} enabled computers · {directory.summary.enabled_users} enabled users · {directory.summary.privileged_accounts} privileged accounts · {directory.summary.linked_gpos} of {directory.summary.gpos} GPOs linked · collected {relative(directory.summary.collected)}{directory.imported ? ` · ${directory.imported.created} new endpoints imported` : ""}</p>
          {directory.findings.length ? <DataTable columns={["Severity", "Finding", "What to do", ""]}>{directory.findings.map((f) => <tr key={f.title}>
            <td><Status tone={f.severity === "critical" ? "bad" : f.severity === "warning" ? "warn" : "neutral"}>{f.severity}</Status></td>
            <td><strong>{f.title}</strong>{f.items.length > 0 && <small>{f.items.slice(0, 12).join(", ")}{f.items.length > 12 ? ` and ${f.items.length - 12} more` : ""}</small>}</td>
            <td><small>{f.detail}</small></td>
            <td>{canWrite && <button className="ops-link" onClick={() => ticketFor(f)}>{ticketed[f.title] || "Create ticket"}</button>}</td></tr>)}</DataTable> : <p className="ops-muted">No findings. The directory looks healthy.</p>}
          <details><summary>Group Policy objects ({directory.summary.gpos})</summary><DataTable columns={["GPO", "Status", "Linked", "Modified"]}>
            {directory.summary.gpo_list.map((g) => <tr key={g.name}><td>{g.name}</td><td>{g.status}</td><td>{g.linked ? "yes" : "no"}</td><td><small>{when(g.modified)}</small></td></tr>)}</DataTable></details>
        </>}
      </section>}
      {rows.length ? <DataTable columns={["Connector", "Status", "Last activity", ""]}>
        {rows.map((c) => <tr key={c.id}>
          <td><strong>{c.name}</strong><small>{KINDS[c.kind]?.name || c.kind}{c.config.instance_url ? ` · ${c.config.instance_url}` : ""}{c.config.regions ? ` · ${c.config.regions.join(", ")}` : ""}</small></td>
          <td><Status tone={c.last_status === "ok" ? "good" : c.last_status === "error" ? "bad" : "neutral"}>{c.last_status === "never" ? "not used yet" : c.last_status}</Status></td>
          <td><small title={when(c.last_sync_at)}>{c.last_message || "—"}{c.last_sync_at ? ` · ${relative(c.last_sync_at)}` : ""}</small></td>
          <td className="row-actions">{canWrite && <>
            {["servicenow", "jira", "connectwise", "autotask", "slack", "teams", "pagerduty", "aws", "azure", "gcp"].includes(c.kind) && <button className="ops-link" disabled={busy === c.id} onClick={() => act(c, "test")}>Test</button>}
            {["servicenow", "jira", "connectwise", "autotask", "aws", "azure", "gcp", "active_directory"].includes(c.kind) && <button className="ops-link" disabled={busy === c.id} onClick={() => act(c, "sync")}>{busy === c.id ? "Working…" : ["servicenow", "jira", "connectwise", "autotask"].includes(c.kind) ? "Push open tickets" : c.kind === "active_directory" ? "Collect now" : "Import instances"}</button>}
            {c.kind === "active_directory" && <button className="ops-link" onClick={() => viewDirectory(c)}>View directory</button>}
            {c.kind === "pagerduty" && <button className="ops-link" onClick={() => addSecret(c)}>Add signing secret</button>}
            <button className="ops-link danger" onClick={() => remove(c)}>Remove</button></>}</td>
        </tr>)}
      </DataTable> : !kind && <Empty title="No connectors yet">Choose a system above to connect it.</Empty>}
    </section>
  );
}
