import React, { useEffect, useState } from "react";

const when = (v) => (v ? new Date(v).toLocaleDateString(undefined, { dateStyle: "medium" }) : "never");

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
