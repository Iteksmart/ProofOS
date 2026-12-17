import { useCallback, useEffect, useState } from "react";
import { askConfirm } from "./ConfirmDialog.jsx";

const when = (v) => new Date(v).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
const clock = (v) => new Date(v).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const KIND = { alert: "Alert", action: "Automatic fix", log: "Error log", slo: "Service objective" };

function Detail({ api, id, canWork, onChanged }) {
  const [d, setD] = useState(null);
  const [error, setError] = useState("");
  const load = useCallback(() => api(`/v1/incidents/${id}`).then(setD).catch((e) => setError(e.message)), [api, id]);
  useEffect(() => { load(); }, []);
  async function act(path, body) {
    setError("");
    try {
      await api(`/v1/incidents/${id}/${path}`, { method: "POST", body: JSON.stringify(body || {}) });
      await load();
      onChanged();
    } catch (e) { setError(e.message); }
  }
  async function resolve() {
    if (await askConfirm(`Resolve this incident and clear its ${d.uncleared} open ${d.uncleared === 1 ? "alert" : "alerts"}?`)) act("resolve");
  }
  if (!d) return error ? <p role="alert">{error}</p> : <p className="ops-muted" role="status">Loading the timeline…</p>;
  const open = d.status === "open";
  return <div style={{ display: "grid", gap: 12, marginTop: 10 }}>
    {open && canWork && <div style={{ display: "flex", gap: 10, flexWrap: "wrap", alignItems: "end" }}>
      {!d.acked_at && <button type="button" className="ops-button" onClick={() => act("ack")}>I'm working on it</button>}
      <label>Assigned to<select aria-label="Assigned to" value={d.assigned_to?.id || ""} onChange={(e) => e.target.value && act("assign", { user_id: Number(e.target.value) })}>
        <option value="">Nobody</option>
        {d.people.map((p) => <option key={p.id} value={p.id}>{p.email}</option>)}
      </select></label>
      <button type="button" className="ops-button primary" onClick={resolve}>Resolve incident</button>
    </div>}
    <div>
      <h4>Likely causes</h4>
      {d.causes?.length ? <ol className="contact-list" aria-label="Likely causes">{d.causes.map((c, n) => <li key={n}>
        <strong style={{ overflowWrap: "anywhere" }}>{n + 1}. {c.title}</strong>
        <small>{c.confidence} · {c.why}</small>
      </li>)}</ol> : <p className="ops-muted">Nothing on record points to a cause. ProofOS looks for switch failures at the same location, failures in things these computers depend on, and recent changes or jobs.</p>}
    </div>
    {d.load.length > 0 && <div>
      <h4>Highest readings around this time</h4>
      <ul className="contact-list">{d.load.map((m) => <li key={m.hostname}><strong>{m.hostname}</strong><small>CPU {m.cpu}% · memory {m.mem}% · disk {m.disk}%</small></li>)}</ul>
    </div>}
    <div>
      <h4>Timeline</h4>
      <ol className="contact-list" aria-label="Incident timeline">{d.events.map((e, n) => <li key={n}>
        <strong style={{ overflowWrap: "anywhere" }}>{clock(e.at)} · {e.text}</strong>
        <small>{[KIND[e.type], e.where, e.cleared ? "cleared" : ""].filter(Boolean).join(" · ")}</small>
        {open && canWork && e.type === "alert" && <button type="button" className="ops-link" onClick={() => act(`alerts/${e.alert_id}/unrelated`)}>Not part of this</button>}
      </li>)}</ol>
      {d.logs_truncated && <p className="ops-muted">Only the first 200 error logs are shown.</p>}
    </div>
    {error && <p role="alert">{error}</p>}
  </div>;
}

export default function IncidentsPanel({ api, canWork, onChanged }) {
  const [status, setStatus] = useState("open");
  const [rows, setRows] = useState(null);
  const [shown, setShown] = useState(null);
  const [error, setError] = useState("");
  const load = useCallback(() => api(`/v1/incidents?status=${status}`)
    .then((r) => { setRows(Array.isArray(r) ? r : []); setError(""); }).catch((e) => setError(e.message)), [api, status]);
  useEffect(() => {
    load();
    const timer = setInterval(load, 30000);
    return () => clearInterval(timer);
  }, [status]);
  const changed = () => { load(); onChanged?.(); };
  return <section className="card ops-section" aria-label="Incidents">
    <div className="ops-toolbar"><h2 className="ops-section-title">Incidents</h2>
      <select aria-label="Show incidents" value={status} onChange={(e) => { setStatus(e.target.value); setShown(null); setRows(null); }}>
        <option value="open">Open</option><option value="resolved">Resolved</option>
      </select></div>
    {rows && rows.length === 0 && <p className="ops-muted">{status === "open" ? "No open incidents. When several alerts from the same office, client or computer arrive within 15 minutes of each other, they are grouped here and sent to whoever is on call." : "No resolved incidents yet."}</p>}
    {rows && rows.length > 0 && <ul className="contact-list">{rows.map((r) => <li key={r.id}>
      <strong>{r.title}</strong>
      <small>{[r.severity, `${r.alerts} ${r.alerts === 1 ? "alert" : "alerts"}`, r.assigned_to ? `with ${r.assigned_to.email}` : "not assigned", r.acked_at ? "being worked on" : "", when(r.created_at)].filter(Boolean).join(" · ")}</small>
      <button type="button" className="ops-link" aria-expanded={shown === r.id} onClick={() => setShown(shown === r.id ? null : r.id)}>{shown === r.id ? "Close" : "Open timeline"}</button>
      {shown === r.id && <Detail api={api} id={r.id} canWork={canWork} onChanged={changed} />}
    </li>)}</ul>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
