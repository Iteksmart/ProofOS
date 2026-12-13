import PasswordInput from "./PasswordInput.jsx";
import { askConfirm } from "./ConfirmDialog.jsx";
import React, { useEffect, useState } from "react";
import { DataTable, Empty, Metrics, PageHead } from "./Operations";
import { relative } from "./shared";

const FIELD_NAMES = { hostname: "device", customer: "client", os: "operating system", ip: "IP address", role: "role", number: "ticket number",
  title: "summary", body: "description", status: "status", priority: "priority", requester: "contact email", assignee: "assignee", created: "date" };
const DEVICE_MISSING = { customer: ["client", "devices without one will have no client"], os: ["operating system", "devices will have none recorded"],
  ip: ["IP address", "devices will have none recorded"], role: ["role or type", "the type is guessed from the operating system"] };
const TICKET_MISSING = { number: ["ticket number", "a repeat import recognises tickets by their text"], body: ["description", "tickets will import without one"],
  status: ["status", "tickets will import as open"], priority: ["priority", "tickets will import as normal"], customer: ["client", "tickets will import without a client"],
  hostname: ["device", "tickets will not be linked to devices"], requester: ["contact email", "tickets will import without contacts"],
  assignee: ["assignee", "tickets will import unassigned"], created: ["readable date", "tickets will be dated today"] };

function ColumnMatch({ preview, missing }) {
  if (!preview.matched_columns) return null;
  return <>
    <p>Matched columns: {preview.matched_columns.map((m) => `${m.csv_header} → ${m.field === "hostname" && missing === DEVICE_MISSING ? "device name" : FIELD_NAMES[m.field]}`).join(", ") || "none"}</p>
    {preview.ignored_columns.length > 0 && <p className="ops-muted">Ignored columns: {preview.ignored_columns.join(", ")}</p>}
    {preview.missing_recommended.map((f) => <p key={f} className="ops-muted">No {missing[f][0]} found — {missing[f][1]}.</p>)}
  </>;
}

const clientList = (clients) => clients.map((c) => `${c.name} (${c.count})`).join(", ");

export function MigratePage({ api, canWrite, devices }) {
  return (
    <div className="ops-page">
      <PageHead eyebrow="Operations" title="Import and Microsoft 365 backup" description="Bring your clients and devices over from NinjaOne (or another RMM) with a CSV export, and back up a customer's Microsoft 365 OneDrive files to your own storage. Nothing is changed in the old system or in Microsoft 365." />
      <NinjaImport api={api} canWrite={canWrite} />
      <TicketImport api={api} canWrite={canWrite} />
      <M365 api={api} canWrite={canWrite} devices={devices} />
    </div>
  );
}

function NinjaImport({ api, canWrite }) {
  const [text, setText] = useState("");
  const [fallback, setFallback] = useState("");
  const [preview, setPreview] = useState(null);
  const [done, setDone] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const body = () => JSON.stringify({ csv: text, default_customer: fallback });
  const pick = async (e) => { const f = e.target.files?.[0]; if (f) { setText(await f.text()); setPreview(null); setDone(null); } };
  const run = async (kind) => {
    setError(""); setBusy(true);
    try {
      const r = await api(`/v1/migrate/ninja/${kind}`, { method: "POST", body: body() });
      if (kind === "preview") { setPreview(r); setDone(null); } else { setDone(r); setPreview(null); }
    } catch (e) { setError(e.message); } finally { setBusy(false); }
  };
  return <section className="card ops-section" aria-label="Import from NinjaOne">
    <h2 className="ops-section-title">Import from NinjaOne</h2>
    <p className="ops-muted">In NinjaOne open Devices (or in ConnectWise open Configurations) and export the list as CSV. Columns are matched by name: device name, organization, operating system, IP address and role. Imported devices show as waiting for an agent until you install the ProofOS agent on them. Importing the same file again adds nothing twice.</p>
    {error && <p role="alert">{error}</p>}
    <label className="field"><span>CSV file</span><input type="file" accept=".csv,text/csv" onChange={pick} disabled={!canWrite} /></label>
    <label className="field"><span>Client name for rows that have none (optional)</span><input className="field-input" value={fallback} onChange={(e) => setFallback(e.target.value)} disabled={!canWrite} /></label>
    <div className="ops-toolbar">
      <button className="ops-button" disabled={!canWrite || !text || busy} onClick={() => run("preview")}>Check the file</button>
      {preview && preview.devices_new > 0 && <button className="ops-button" disabled={!canWrite || busy} onClick={() => run("import")}>Import {preview.devices_new} device{preview.devices_new === 1 ? "" : "s"}</button>}
    </div>
    {preview && <div className="ops-note"><p><strong>{preview.devices_new}</strong> new device{preview.devices_new === 1 ? "" : "s"}, {preview.devices_already_here} already here, for {preview.customers.length} client{preview.customers.length === 1 ? "" : "s"}{preview.customers.length ? `: ${preview.customers.slice(0, 8).join(", ")}${preview.customers.length > 8 ? "…" : ""}` : ""}.</p>
      {preview.skipped.length > 0 && <p className="ops-muted">{preview.skipped.length} row{preview.skipped.length === 1 ? "" : "s"} skipped (for example no device name or a duplicate in the file).</p>}
      {preview.devices_in_file === 0 && <p>No devices found. Columns seen: {preview.columns_found.join(", ")}.</p>}
      <ColumnMatch preview={preview} missing={DEVICE_MISSING} />
      {preview.clients_detected?.length > 0 && <p>Devices to add by client: {clientList(preview.clients_detected)}</p>}
      {preview.rows?.length > 0 && <DataTable columns={["Name", "Client", "Operating system"]}>{preview.rows.map((r) => <tr key={`${r.client}/${r.name}`}><td>{r.name}</td><td>{r.client || "—"}</td><td>{r.os || "—"}</td></tr>)}</DataTable>}
      {preview.rows_total > preview.rows?.length && <p className="ops-muted">…and {preview.rows_total - preview.rows.length} more</p>}</div>}
    {done && <div className="ops-note"><p>Imported {done.devices_added} device{done.devices_added === 1 ? "" : "s"} and {done.customers_added} new client{done.customers_added === 1 ? "" : "s"}. {done.next}</p></div>}
  </section>;
}

function TicketImport({ api, canWrite }) {
  const [text, setText] = useState("");
  const [preview, setPreview] = useState(null);
  const [done, setDone] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const pick = async (e) => { const f = e.target.files?.[0]; if (f) { setText(await f.text()); setPreview(null); setDone(null); } };
  const run = async (kind) => {
    setError(""); setBusy(true);
    try {
      const r = await api(`/v1/migrate/tickets/${kind}`, { method: "POST", body: JSON.stringify({ csv: text }) });
      if (kind === "preview") { setPreview(r); setDone(null); } else { setDone(r); setPreview(null); }
    } catch (e) { setError(e.message); } finally { setBusy(false); }
  };
  const plural = (n) => `${n} ticket${n === 1 ? "" : "s"}`;
  return <section className="card ops-section" aria-label="Import ticket history">
    <h2 className="ops-section-title">Import ticket history</h2>
    <p className="ops-muted">Export your tickets as CSV from ConnectWise, Autotask, NinjaOne or another help desk. Columns are matched by name: number, summary, description, status, priority, client, device, contact email, assignee and date (month/day/year or ISO). Nothing is emailed and no automation runs on imported tickets; open ones get a new due date from today.</p>
    {error && <p role="alert">{error}</p>}
    <label className="field"><span>Ticket CSV file</span><input type="file" accept=".csv,text/csv" onChange={pick} disabled={!canWrite} /></label>
    <div className="ops-toolbar">
      <button className="ops-button" disabled={!canWrite || !text || busy} onClick={() => run("preview")}>Check the tickets</button>
      {preview && preview.tickets_new > 0 && <button className="ops-button" disabled={!canWrite || busy} onClick={() => run("import")}>Import {plural(preview.tickets_new)}</button>}
    </div>
    {preview && <div className="ops-note"><p><strong>{preview.tickets_new}</strong> new, {preview.tickets_already_here} already here. {Object.entries(preview.by_status).map(([k, v]) => `${v} ${k.replace("_", " ")}`).join(", ")}</p>
      {preview.without_a_date > 0 && <p className="ops-muted">{preview.without_a_date} without a readable date will be dated today.</p>}
      {preview.skipped.length > 0 && <p className="ops-muted">{preview.skipped.length} row{preview.skipped.length === 1 ? "" : "s"} skipped (no summary, or a duplicate in the file).</p>}
      {preview.tickets_in_file === 0 && <p>No tickets found. Columns seen: {preview.columns_found.join(", ")}.</p>}
      <ColumnMatch preview={preview} missing={TICKET_MISSING} />
      {preview.clients_detected?.length > 0 && <p>Tickets to add by client: {clientList(preview.clients_detected)}</p>}
      {preview.contacts_detected?.count > 0 && <p>{preview.contacts_detected.count} contact{preview.contacts_detected.count === 1 ? "" : "s"} found: {preview.contacts_detected.values.join(", ")}{preview.contacts_detected.count > 10 ? "…" : ""}.
        {preview.contacts_detected.with_email < preview.contacts_detected.count ? " Contacts without an email address are not imported." : ""}</p>}
      {preview.status_mapping?.length > 0 && <p>Statuses: {preview.status_mapping.map((s) => `${s.from || "(blank)"} → ${s.to.replace("_", " ")} (${s.count})`).join(", ")}</p>}</div>}
    {done && <div className="ops-note"><p>Imported {plural(done.tickets_added)} and {done.customers_added} new client{done.customers_added === 1 ? "" : "s"}.</p></div>}
  </section>;
}

function M365({ api, canWrite, devices }) {
  const [data, setData] = useState(null);
  const [repos, setRepos] = useState([]);
  const [form, setForm] = useState({ name: "", tenant_id: "", client_id: "", client_secret: "", repository_id: "", device_id: "", interval_hours: 24, include_mail: false, include_sharepoint: false });
  const [show, setShow] = useState(false);
  const [note, setNote] = useState("");
  const load = () => api("/v1/m365").then(setData).catch((e) => setNote(e.message));
  useEffect(() => { load(); api("/v1/backups").then((b) => setRepos(b.repositories || [])).catch(() => {}); }, []);
  const collectors = (devices || []).filter((d) => d.agent_version && d.device_type !== "network");
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });
  async function connect(e) {
    e.preventDefault(); setNote("Signing in to Microsoft to check the details…");
    try {
      await api("/v1/m365", { method: "POST", body: JSON.stringify({ ...form, repository_id: Number(form.repository_id), device_id: Number(form.device_id), interval_hours: Number(form.interval_hours) }) });
      setForm({ ...form, client_secret: "" }); setShow(false); setNote("Connected."); load();
    } catch (x) { setNote(x.message); }
  }
  const act = async (id, kind) => {
    try {
      if (kind === "delete") { if (!await askConfirm("Stop backing up this tenant? Existing backups stay in your repository.")) return; await api(`/v1/m365/${id}`, { method: "DELETE" }); }
      else await api(`/v1/m365/${id}/check`, { method: "POST", body: "{}" });
      load();
    } catch (x) { setNote(x.message); }
  };
  if (!data) return <section className="card ops-section"><p className="ops-muted">{note || "Loading…"}</p></section>;
  const ready = repos.length > 0 && collectors.length > 0;
  return <section className="card ops-section" aria-label="Microsoft 365 backup">
    <div className="ops-toolbar"><h2 className="ops-section-title" style={{ flex: 1 }}>Microsoft 365 backup (files, mail and SharePoint)</h2>
      {canWrite && <button className="ops-button" onClick={() => setShow(!show)}>{show ? "Cancel" : "Connect a tenant"}</button>}</div>
    <p className="ops-muted">Files go from Microsoft to a collector machine (an endpoint with the ProofOS agent, version 2.7.1 or later, with enough free disk) and from there, encrypted, to your own backup storage. They do not pass through ProofOS. Mailboxes and SharePoint document libraries are optional.</p>
    {note && <p role="status">{note}</p>}
    {show && <form onSubmit={connect}>
      <ol className="ops-muted">{data.setup.map((s) => <li key={s}>{s}</li>)}</ol>
      {!ready && <p role="alert">You need a backup repository (Backups page) and an endpoint with the agent first.</p>}
      <label className="field"><span>Name (the customer)</span><input className="field-input" required value={form.name} onChange={set("name")} /></label>
      <label className="field"><span>Directory (tenant) ID or domain</span><input className="field-input" name="m365-directory" autoComplete="off" required value={form.tenant_id} onChange={set("tenant_id")} /></label>
      <label className="field"><span>Application (client) ID</span><input className="field-input" required value={form.client_id} onChange={set("client_id")} /></label>
      <label className="field"><span>Client secret (stored encrypted, shown never again)</span><PasswordInput className="field-input" type="password" autoComplete="new-password" required minLength={8} value={form.client_secret} onChange={set("client_secret")} /></label>
      <label className="field"><span>Backup repository</span><select className="field-input" required value={form.repository_id} onChange={set("repository_id")}><option value="">Choose…</option>{repos.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select></label>
      <label className="field"><span>Collector endpoint</span><select className="field-input" required value={form.device_id} onChange={set("device_id")}><option value="">Choose…</option>{collectors.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}</select></label>
      <label className="field"><span>Back up every (hours)</span><input className="field-input" type="number" min="1" max="168" value={form.interval_hours} onChange={set("interval_hours")} /></label>
      <label><input type="checkbox" checked={form.include_mail} onChange={(e) => setForm({ ...form, include_mail: e.target.checked })} /> Also back up mailboxes (needs the Mail.Read permission and collector agent 2.9.0 or later)</label>
      <label><input type="checkbox" checked={form.include_sharepoint} onChange={(e) => setForm({ ...form, include_sharepoint: e.target.checked })} /> Also back up SharePoint libraries (needs Sites.Read.All and agent 2.10.0 or later)</label>
      <button className="ops-button" disabled={!ready}>Check and connect</button>
    </form>}
    {data.connections.length ? <DataTable columns={["Customer", "Tenant", "Users", "Last check", "Last backup", ""]}>{data.connections.map((c) => <tr key={c.id}>
      <td><strong>{c.name}</strong></td><td><small>{c.tenant_id}</small></td><td>{c.users_found}</td>
      <td>{c.last_check}<small>{c.last_checked_at ? relative(c.last_checked_at) : ""}</small></td>
      <td>{c.last_backup ? `${c.last_backup.status}${c.last_backup.finished_at ? " · " + relative(c.last_backup.finished_at) : ""}` : "not yet"}</td>
      <td>{canWrite && <><button className="ops-link" onClick={() => act(c.id, "check")}>Check</button> <button className="ops-link" onClick={async () => { try { await api(`/v1/m365/${c.id}`, { method: "PATCH", body: JSON.stringify({ include_mail: !c.include_mail }) }); load(); } catch (x) { setNote(x.message); } }}>{c.include_mail ? "Stop mail backup" : "Include mail"}</button> <button className="ops-link" onClick={async () => { try { await api(`/v1/m365/${c.id}`, { method: "PATCH", body: JSON.stringify({ include_sharepoint: !c.include_sharepoint }) }); load(); } catch (x) { setNote(x.message); } }}>{c.include_sharepoint ? "Stop SharePoint backup" : "Include SharePoint"}</button> <button className="ops-link" onClick={() => act(c.id, "delete")}>Disconnect</button></>}</td></tr>)}</DataTable>
      : <Empty title="No Microsoft 365 tenants connected">Connect a customer's tenant to start backing up their OneDrive files.</Empty>}
  </section>;
}
