import React, { useEffect, useState } from "react";

const when = (v) => (v ? new Date(v).toLocaleDateString(undefined, { dateStyle: "medium" }) : "never");

function lastMonth() {
  const d = new Date();
  return new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() - 1, 1)).toISOString().slice(0, 7);
}

function MonthlyReports({ api, customerId }) {
  const [rows, setRows] = useState([]);
  const [month, setMonth] = useState(lastMonth);
  const [link, setLink] = useState("");
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const load = () => api(`/v1/client-reports?customer_id=${customerId}`).then((r) => setRows(Array.isArray(r) ? r : [])).catch((e) => setError(e.message));
  useEffect(() => { setLink(""); setError(""); load(); }, [customerId]);
  async function run(path, body) {
    setBusy(true); setError(""); setCopied(false); setLink("");
    try {
      const out = await api(path, { method: "POST", body: JSON.stringify(body || {}) });
      if (out.path) setLink(window.location.origin + out.path);
      await load();
    } catch (e) { setError(e.message); }
    setBusy(false);
  }
  async function copy() {
    try { await navigator.clipboard.writeText(link); setCopied(true); } catch { setError("Select the link and copy it."); }
  }
  return <div className="no-print" aria-label="Monthly reports" style={{ display: "grid", gap: 10, margin: "12px 0 20px" }}>
    <h3>Monthly report for the client</h3>
    <p className="ops-muted">What was done, what failed and what is still open, each line with its signed receipt. You get a private link to send; the client does not need an account. Nothing is emailed automatically.</p>
    <form className="inline-fields" onSubmit={(e) => { e.preventDefault(); run("/v1/client-reports", { customer_id: Number(customerId), month }); }}>
      <label>Month<input type="month" required value={month} onChange={(e) => setMonth(e.target.value)} /></label>
      <button className="ops-button primary" type="submit" disabled={busy}>Make the report</button>
    </form>
    {link && <div className="ops-note" role="status">
      <p>Copy this link now. It is shown once; you can make a new one later.</p>
      <input readOnly aria-label="Private report link" value={link} onFocus={(e) => e.target.select()} style={{ width: "100%" }} />
      <div style={{ display: "flex", gap: 8, marginTop: 8 }}>
        <button className="ops-button" type="button" onClick={copy}>{copied ? "Copied" : "Copy link"}</button>
        <a className="ops-button" href={link} target="_blank" rel="noopener noreferrer">Preview</a>
      </div>
    </div>}
    {rows.length > 0 && <ul className="contact-list">{rows.map((r) => <li key={r.id}>
      <strong>{r.month}</strong>
      <small>made {when(r.created_at)} · {r.totals.done} done, {r.totals.failed} did not work, {r.totals.open} open{r.revoked ? " · link switched off" : ""}</small>
      <span style={{ display: "flex", gap: 12 }}>
        <button className="ops-link" disabled={busy} onClick={() => run(`/v1/client-reports/${r.id}/link`)}>New link</button>
        {!r.revoked && <button className="ops-link" disabled={busy} onClick={() => run(`/v1/client-reports/${r.id}/revoke`)}>Switch off link</button>}
      </span>
    </li>)}</ul>}
    {error && <p role="alert">{error}</p>}
  </div>;
}

export function ClientReport({ api, apiBase, days }) {
  const [customers, setCustomers] = useState([]);
  const [id, setId] = useState("");
  const [report, setReport] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => { api("/v1/customers").then((r) => setCustomers(Array.isArray(r) ? r : [])).catch(() => setCustomers([])); }, []);
  useEffect(() => {
    setReport(null); setError("");
    if (id) api(`/v1/reports/customer/${id}?days=${days}`).then(setReport).catch((e) => setError(e.message));
  }, [id, days]);
  const s = report?.summary;
  const origin = apiBase || window.location.origin;
  return (
    <section className="card ops-section client-report" aria-label="Client readiness report">
      <div className="ops-toolbar no-print">
        <h2 className="ops-section-title" style={{ flex: 1 }}>Client readiness report</h2>
        <select aria-label="Client" className="field-input" value={id} onChange={(e) => setId(e.target.value)}>
          <option value="">Choose a client…</option>
          {customers.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
        </select>
        {report && <button className="ops-button" onClick={() => window.print()}>Print or save as PDF</button>}
      </div>
      {error && <p role="alert">{error}</p>}
      {id && <MonthlyReports api={api} customerId={id} />}
      {!id && <p className="ops-muted">A one-client summary you can hand over: patches, backups and restore tests, recovery, threats, tickets and signed receipts.</p>}
      {report && <>
        <h3>{report.customer}: last {report.days} days</h3>
        <p className="ops-muted">Generated {new Date(report.generated_at).toLocaleString()}</p>
        <ul>
          <li>{s.online} of {s.endpoints} endpoints online</li>
          <li>{s.with_patch_data ? `${s.patches_waiting} updates waiting, ${s.critical_waiting} critical (patch list received from ${s.with_patch_data} of ${s.endpoints})` : "Updates: no patch list received yet"}</li>
          <li>{s.backed_up} of {s.endpoints} backed up in the last 48 hours; restore proven in the last 30 days for {s.restore_proven}</li>
          <li>{report.tickets.opened} tickets opened, {report.tickets.closed} closed, {report.tickets.open_now} still open</li>
          <li>{report.threats.monitoring_on ? `Threat monitoring is switched on: ${report.threats.incidents} incident(s), ${report.threats.still_open} still open` : "Threat monitoring is switched off"}</li>
        </ul>
        {report.endpoints.length > 0 && <table className="client-report-table">
          <thead><tr><th>Endpoint</th><th>Status</th><th>Updates waiting</th><th>Last backup</th><th>Last restore test</th></tr></thead>
          <tbody>{report.endpoints.map((e) => <tr key={e.hostname}>
            <td>{e.hostname}</td><td>{e.status.replace("_", " ")}</td><td>{e.patch_data ? e.patches_waiting : "no data"}</td>
            <td>{e.backup_set_up ? when(e.last_backup) : "not set up"}</td><td>{e.backup_set_up ? when(e.last_restore_test) : "—"}</td>
          </tr>)}</tbody>
        </table>}
        <h4>Recovery readiness</h4>
        {report.recovery.length === 0 ? <p>No recovery plan has been set up for this client's systems.</p>
          : report.recovery.map((r) => <div key={r.name}><p><strong>{r.name}</strong>: {r.score}% ({r.status})</p><ul>{r.findings.map((f) => <li key={f}>{f}</li>)}</ul></div>)}
        {report.threats.items.length > 0 && <><h4>Incidents</h4><ul>{report.threats.items.map((i, n) => <li key={n}>{i.title} ({i.severity}, {i.status.replace("_", " ")})</li>)}</ul></>}
        <h4>Signed receipts</h4>
        <p>{report.receipts.total} recorded action(s) on these endpoints{report.receipts.truncated ? " (only the most recent ledger entries were searched)" : ""}. Each link below can be checked without signing in.</p>
        <ul>{report.receipts.latest.map((r) => <li key={r.id}>{when(r.when)}: {r.what} · <a href={`${origin}/v1/proof/public/${r.id}`} target="_blank" rel="noreferrer">{r.id}</a> · {r.verified ? "signature checked" : "CHECK FAILED"}</li>)}</ul>
        <p className="ops-muted">Receipts are signed with ProofOS's own key. They show a record has not changed since it was made; they are not an outside audit.</p>
      </>}
    </section>
  );
}
