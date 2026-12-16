import React, { useState } from "react";

const fail = (e) => window.alert(e.message);

export function ApprovalDetails({ api, id }) {
  const [d, setD] = useState(null);
  if (!d) return <button type="button" className="ops-link" onClick={() => api(`/v1/approvals/${id}/details`).then(setD).catch(fail)}>What will this do?</button>;
  const b = d.blast_radius;
  return (
    <div className="ops-note" role="region" aria-label={`Approval ${id} details`} style={{ flexBasis: "100%" }}>
      {b ? <p><strong>Touches 1 endpoint: {b.hostname}</strong> ({[b.os, b.device_type, b.client].filter(Boolean).join(" · ")}). {b.open_alerts} open alert{b.open_alerts === 1 ? "" : "s"}, {b.open_tickets} open ticket{b.open_tickets === 1 ? "" : "s"} on it now.</p> : <p>No single endpoint is recorded for this action.</p>}
      {d.command && <><pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{d.command}</pre>
        {d.check.findings.length ? <ul>{d.check.findings.map((f) => <li key={f.what}><strong>{f.level === "high" ? "High risk" : "Check"}:</strong> {f.what} (line {f.line})</li>)}</ul> : <p>No known risky patterns found.</p>}
        <small className="ops-muted">{d.check.note}</small></>}
      {d.status !== "pending" && <div><p><strong>Receipt:</strong> {d.status} by {d.decided_by || "unknown"}{d.decided_at ? ` on ${new Date(d.decided_at).toLocaleString()}` : ""}.</p>
        {d.runs.map((r) => <p key={r.id}>Run #{r.id}: {r.status}{r.exit_code != null ? `, exit code ${r.exit_code}` : ""}</p>)}
        {d.proof.map((p) => <p key={p.id}><small>{p.what} · signed record {p.id}</small></p>)}</div>}
      <button type="button" className="ops-link" onClick={() => setD(null)}>Close</button>
    </div>
  );
}

export function AlertEvidence({ api, id }) {
  const [d, setD] = useState(null);
  if (!d) return <button type="button" className="ops-link" onClick={() => api(`/v1/monitor/alerts/${id}/evidence`).then(setD).catch(fail)}>Evidence</button>;
  const e = d.endpoint;
  return (
    <div className="ops-note" role="region" aria-label={`Alert ${id} evidence`}>
      {e ? <p><strong>{e.hostname}</strong> · CPU {Math.round(e.cpu)}% · memory {Math.round(e.mem)}% · disk {Math.round(e.disk)}% · last check-in {new Date(e.last_seen).toLocaleString()}</p> : <p>No endpoint is linked to this alert.</p>}
      <p>Seen {d.occurrences} time{d.occurrences === 1 ? "" : "s"}, first on {new Date(d.first_seen).toLocaleString()}.</p>
      {d.ai_actions.length ? d.ai_actions.map((f) => <p key={f.id}>AI: {f.playbook.replaceAll("_", " ")} · {f.status.replaceAll("_", " ")}. {f.reason}{f.ticket_id ? ` Ticket #${f.ticket_id}.` : ""}{f.approval_id ? ` Approval #${f.approval_id}.` : ""}{f.run ? ` Run #${f.run.id} (${f.run.status}).` : ""}</p>) : <p>The AI has not done anything about this alert.</p>}
      <button type="button" className="ops-link" onClick={() => setD(null)}>Close</button>
    </div>
  );
}
