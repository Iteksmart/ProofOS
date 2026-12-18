import { useCallback, useEffect, useState } from "react";
import { askConfirm } from "./ConfirmDialog.jsx";

const when = (v) => new Date(v).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
const clock = (v) => new Date(v).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
const KIND = { alert: "Alert", action: "Automatic fix", log: "Error log", slo: "Service objective" };
const STATE = { checked: "Checked and passed", failed: "Did not work", ran: "Ran, not checked", waiting: "In progress", none: "" };
const UNDO = { available: "Can be reversed", done: "Reversed", failed: "Reversal did not work", waiting: "Reversing now", manual: "Reversed by hand", none: "No rollback plan" };
const RECEIPT = { "incident.opened": "Incident opened", "incident.assigned": "Assigned", "incident.acked": "Someone took it", "incident.resolved": "Incident resolved",
  "incident.alert_removed": "Alert marked unrelated", "autofix.started": "Fix started", "autofix.fixed": "Fix finished", "autofix.failed": "Fix did not work",
  "autofix.declined": "Fix declined", "autofix.undo": "Fix undone" };

function Affected({ a }) {
  return <section aria-label="What is affected">
    <h4>1. What is affected</h4>
    {a.clients.length > 0 && <p>{a.clients.join(", ")}</p>}
    <p>{a.summary}</p>
    {a.services.length > 0 && <ul className="contact-list">{a.services.map((s) => <li key={s.id}>
      <strong>{s.name}</strong>
      <small>{[s.people ? `${s.people} ${s.people === 1 ? "person" : "people"}` : "", s.client, s.direct ? `runs on ${s.computer}` : `needs ${s.because.join(", which needs ")}`].filter(Boolean).join(" · ")}</small>
    </li>)}</ul>}
    {a.computers.length > 0 && <p className="ops-muted">Computers with alerts: {a.computers.map((d) => `${d.hostname} (${d.status})`).join(", ")}</p>}
  </section>;
}

function Actions({ story }) {
  return <section aria-label="What was done">
    <h4>3. What was done, and who allowed it</h4>
    {story.actions.length ? <ol className="contact-list">{story.actions.map((x, n) => <li key={n}>
      <strong style={{ overflowWrap: "anywhere" }}>{clock(x.at)} · {x.title}{x.where ? ` on ${x.where}` : ""}</strong>
      {x.allowed && <small>{x.allowed}</small>}
      <small style={{ overflowWrap: "anywhere", whiteSpace: "pre-wrap" }}>{STATE[x.state] ? `${STATE[x.state]}. ` : ""}{x.result}</small>
    </li>)}</ol> : <p className="ops-muted">Nothing has been run on these computers through ProofOS since the first alert.</p>}
    {story.actions_truncated && <p className="ops-muted">Only the first 200 jobs are shown.</p>}
    <h5>Rolling it back</h5>
    {story.rollback.length ? <ul className="contact-list" aria-label="Rolling it back">{story.rollback.map((x, n) => <li key={n}>
      <strong style={{ overflowWrap: "anywhere" }}>{x.title}</strong>
      <small style={{ overflowWrap: "anywhere", whiteSpace: "pre-wrap" }}>{UNDO[x.state]}. {x.text}</small>
    </li>)}</ul> : <p className="ops-muted">No automatic fix, rollout or change on these computers from around this time has a rollback to show.</p>}
  </section>;
}

function Outcome({ story }) {
  return <section aria-label="Did it work">
    <h4>4. Did it work</h4>
    <p><strong>{story.verdict.text}</strong></p>
    {story.tickets.length > 0 && <ul className="contact-list" aria-label="Tickets">{story.tickets.map((t) => <li key={t.id}>
      <strong>Ticket #{t.id}: {t.title}</strong><small>{t.status.replace(/_/g, " ")}</small>
    </li>)}</ul>}
    {story.receipts.length > 0 && <details><summary>{story.receipts.length} signed {story.receipts.length === 1 ? "receipt" : "receipts"}</summary>
      <ul className="contact-list">{story.receipts.map((r) => <li key={r.id}>
        <strong>{clock(r.at)} · {RECEIPT[r.what] || r.what}</strong>
        <small>{r.verified ? "Signature checks out" : "Signature does not check out"} · {r.id}</small>
      </li>)}</ul>
    </details>}
  </section>;
}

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
    {d.story && <Affected a={d.story.affected} />}
    <section aria-label="Evidence" style={{ display: "grid", gap: 12 }}>
    <div>
      <h4>{d.story ? "2. What we know: likely causes" : "Likely causes"}</h4>
      {d.causes?.length ? <ol className="contact-list" aria-label="Likely causes">{d.causes.map((c, n) => <li key={n}>
        <strong style={{ overflowWrap: "anywhere" }}>{n + 1}. {c.title}</strong>
        <small>{c.confidence} · {c.why}</small>
        {c.checks?.length > 0 && <small style={{ overflowWrap: "anywhere" }}>Check next:
          <ul>{c.checks.map((x) => <li key={x}>{x}</li>)}</ul></small>}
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
    </section>
    {d.story && <><Actions story={d.story} /><Outcome story={d.story} /></>}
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
    {shown !== null && rows?.some((r) => r.id === shown) && <div>
      <button type="button" className="ops-link" onClick={() => setShown(null)}>← All incidents</button>
      {rows.filter((r) => r.id === shown).map((r) => <div key={r.id}>
        <h3 style={{ margin: "8px 0 2px" }}>{r.title}</h3>
        <small className="ops-muted">{[r.severity, `${r.alerts} ${r.alerts === 1 ? "alert" : "alerts"}`, r.assigned_to ? `with ${r.assigned_to.email}` : "not assigned", when(r.created_at)].join(" · ")}</small>
        <Detail api={api} id={r.id} canWork={canWork} onChanged={changed} />
      </div>)}
    </div>}
    {rows && rows.length === 0 && <p className="ops-muted">{status === "open" ? "No open incidents. When several alerts from the same office, client or computer arrive within 15 minutes of each other, they are grouped here and sent to whoever is on call." : "No resolved incidents yet."}</p>}
    {rows && rows.length > 0 && !rows.some((r) => r.id === shown) && <ul className="contact-list">{rows.map((r) => <li key={r.id}>
      <strong>{r.title}</strong>
      <small>{[r.severity, `${r.alerts} ${r.alerts === 1 ? "alert" : "alerts"}`, r.assigned_to ? `with ${r.assigned_to.email}` : "not assigned", r.acked_at ? "being worked on" : "", when(r.created_at)].filter(Boolean).join(" · ")}</small>
      <button type="button" className="ops-link" onClick={() => setShown(r.id)}>Open incident</button>
    </li>)}</ul>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
