import { useCallback, useEffect, useState } from "react";
import { askConfirm } from "./ConfirmDialog.jsx";

const money = (n) => Number(n || 0).toLocaleString(undefined, { style: "currency", currency: "USD" });
const day = (v) => new Date(v).toLocaleDateString(undefined, { dateStyle: "medium" });
const STAGE = { waiting: "Waiting for approval", ready: "Ready to invoice", invoiced: "Invoiced", paid: "Paid", rejected: "Rejected", not_billable: "Not billable" };
const duration = (m) => (m < 60 ? `${m} min` : `${Math.floor(m / 60)} h${m % 60 ? ` ${m % 60} min` : ""}`);

export function TicketMoney({ api, ticket }) {
  const [data, setData] = useState(null);
  const [form, setForm] = useState({ minutes: "", notes: "", billable: true });
  const [error, setError] = useState("");
  const load = useCallback(() => api(`/v1/service-desk/tickets/${ticket.id}`).then(setData).catch((e) => setError(e.message)), [api, ticket.id]);
  useEffect(() => { load(); }, [ticket.id, ticket.customer_id]);
  async function act(fn) {
    setError("");
    try { await fn(); await load(); } catch (e) { setError(e.message); }
  }
  const decide = (e, decision) => act(() => api(`/v1/service-desk/time/${e.id}/decision`, { method: "POST", body: JSON.stringify({ decision }) }));
  function log(ev) {
    ev.preventDefault();
    act(async () => {
      await api("/v1/time", { method: "POST", body: JSON.stringify({ org_id: ticket.org_id, ticket_id: ticket.id, minutes: Number(form.minutes), notes: form.notes, billable: form.billable }) });
      setForm({ minutes: "", notes: "", billable: true });
    });
  }
  if (!data) return error ? <p className="ops-muted">Time and billing could not load: {error}</p> : null;
  return <section aria-label="Time and billing" style={{ display: "grid", gap: 10, marginTop: 16 }}>
    <h3 className="ops-section-title">Time and billing</h3>
    <p className="ops-note" style={{ margin: 0 }}>{data.coverage.summary}</p>
    {data.entries.length > 0 && <ul className="contact-list">{data.entries.map((e) => <li key={e.id}>
      <strong>{duration(e.minutes)}{e.notes ? ` · ${e.notes}` : ""}</strong>
      <small>{[STAGE[e.stage], e.invoice_id ? `invoice #${e.invoice_id}` : "", e.by, day(e.created_at)].filter(Boolean).join(" · ")}</small>
      {data.can_approve && !e.invoice_id && e.stage !== "not_billable" && <span style={{ display: "flex", gap: 12 }}>
        {e.approval !== "approved" && <button type="button" className="ops-link" onClick={() => decide(e, "approved")}>Approve</button>}
        {e.approval !== "rejected" && <button type="button" className="ops-link" onClick={() => decide(e, "rejected")}>Reject</button>}
        {e.approval !== "pending" && <button type="button" className="ops-link" onClick={() => decide(e, "pending")}>Undo</button>}
      </span>}
    </li>)}</ul>}
    <form className="inline-fields" onSubmit={log}>
      <label>Minutes<input type="number" min="1" max="1440" required value={form.minutes} onChange={(e) => setForm({ ...form, minutes: e.target.value })} /></label>
      <label>What you did<input value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} /></label>
      <label className="check-inline"><input type="checkbox" checked={form.billable} onChange={(e) => setForm({ ...form, billable: e.target.checked })} /> Billable</label>
      <button className="ops-button" type="submit">Log time</button>
    </form>
    {error && <p role="alert">{error}</p>}
  </section>;
}

export function Reconciliation({ api, onChanged }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const load = useCallback(() => api("/v1/service-desk/reconciliation").then(setData).catch((e) => setError(e.message)), [api]);
  useEffect(() => { load(); }, []);
  async function act(path, method, body) {
    setError("");
    try { await api(path, { method, body: JSON.stringify(body) }); await load(); onChanged?.(); } catch (e) { setError(e.message); }
  }
  async function toggle(on) {
    const question = on ? "Only time that an admin or manager has approved will go on new invoices, including automatic ones. Time already invoiced is not affected. Turn this on?"
      : "All billable time that has not been rejected will go on new invoices, approved or not. Turn approval off?";
    if (await askConfirm(question)) act("/v1/service-desk/settings", "PUT", { require_time_approval: on });
  }
  if (!data) return error ? <p role="alert">{error}</p> : null;
  return <section className="card ops-section" aria-label="Reconciliation">
    <h2 className="ops-section-title">Does it add up?</h2>
    <p className="ops-muted">{money(data.totals.owed)} invoiced and not paid{data.totals.overdue > 0 ? `, of which ${money(data.totals.overdue)} is more than 30 days old` : ""}. {money(data.totals.paid)} recorded as paid.</p>
    {data.waiting.length > 0 && <>
      <h3>Time waiting for approval</h3>
      <ul className="contact-list">{data.waiting.map((w) => <li key={w.id}>
        <strong>{duration(w.minutes)} · {w.ticket}</strong>
        <small>{[w.client, w.by, day(w.created_at), w.notes].filter(Boolean).join(" · ")}</small>
        {data.can_approve && <span style={{ display: "flex", gap: 12 }}>
          <button type="button" className="ops-link" onClick={() => act(`/v1/service-desk/time/${w.id}/decision`, "POST", { decision: "approved" })}>Approve</button>
          <button type="button" className="ops-link" onClick={() => act(`/v1/service-desk/time/${w.id}/decision`, "POST", { decision: "rejected" })}>Reject</button>
        </span>}
      </li>)}</ul>
    </>}
    <h3>Needs a look</h3>
    {data.problems.length ? <ul className="contact-list">{data.problems.map((p, n) => <li key={n}><strong style={{ overflowWrap: "anywhere" }}>{p.text}</strong></li>)}</ul>
      : <p className="ops-muted">No billable time or invoices are out of line.</p>}
    {data.owed.length > 0 && <>
      <h3>Waiting to be paid</h3>
      <ul className="contact-list">{data.owed.map((o) => <li key={o.id}>
        <strong>Invoice #{o.id} · {o.client} · {money(o.total)}</strong>
        <small>{o.period} · issued {o.days === 0 ? "today" : `${o.days} ${o.days === 1 ? "day" : "days"} ago`}{o.overdue ? " · overdue" : ""}</small>
      </li>)}</ul>
    </>}
    {data.can_change_setting && <label className="check-inline" style={{ marginTop: 8 }}>
      <input type="checkbox" checked={data.require_time_approval} onChange={(e) => toggle(e.target.checked)} /> Only invoice time that has been approved
    </label>}
    {error && <p role="alert">{error}</p>}
  </section>;
}

export function DispatchPage({ api, onOpenTicket }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const load = useCallback(() => api("/v1/service-desk/dispatch").then(setData).catch((e) => setError(e.message)), [api]);
  useEffect(() => {
    load();
    const timer = setInterval(load, 60000);
    return () => clearInterval(timer);
  }, []);
  async function assign(id, email) {
    setError("");
    try { await api(`/v1/tickets/${id}`, { method: "PATCH", body: JSON.stringify({ assignee: email }) }); await load(); } catch (e) { setError(e.message); }
  }
  if (!data) return error ? <p role="alert">{error}</p> : <p className="ops-muted" role="status">Loading tickets…</p>;
  return <div style={{ display: "grid", gap: 16 }}>
    {error && <p role="alert">{error}</p>}
    {data.lanes.map((lane) => <section key={lane.email || "unassigned"} className="card ops-section" aria-label={lane.email || "Unassigned"}>
      <div className="ops-toolbar"><h2 className="ops-section-title" style={{ overflowWrap: "anywhere" }}>{lane.email || "Unassigned"}</h2>
        <small className="ops-muted">{[`${lane.tickets.length} open`, lane.overdue ? `${lane.overdue} past due` : "", lane.on_call ? "on call now" : "", lane.staff ? `${duration(lane.minutes_today)} logged today` : ""].filter(Boolean).join(" · ")}</small></div>
      {lane.tickets.length ? <ul className="contact-list">{lane.tickets.map((t) => <li key={t.id}>
        <button type="button" className="ops-link" style={{ textAlign: "left" }} onClick={() => onOpenTicket(t.id)}>#{t.id} {t.title}</button>
        <small>{[t.priority, t.status.replace("_", " "), t.client, t.overdue ? "past due" : t.due_at ? `due ${day(t.due_at)}` : ""].filter(Boolean).join(" · ")}</small>
        <select aria-label={`Owner of ticket ${t.id}`} value={data.people.includes(lane.email) ? lane.email : ""} onChange={(e) => assign(t.id, e.target.value)}>
          <option value="">Unassigned</option>
          {data.people.map((p) => <option key={p}>{p}</option>)}
        </select>
      </li>)}</ul> : <p className="ops-muted">{lane.email ? "Nothing assigned." : "Every open ticket has an owner."}</p>}
    </section>)}
  </div>;
}
