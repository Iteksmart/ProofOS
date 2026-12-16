import { useEffect, useState } from "react";
import { askConfirm } from "./ConfirmDialog.jsx";
import { DataTable, Status } from "./Operations";

const money = (v) => new Intl.NumberFormat(undefined, { style: "currency", currency: "USD" }).format(v);
const BLANK = { description: "", quantity: 1, unit_price: "" };
const TONE = { accepted: "good", declined: "bad" };

export function Quotes({ api, apiBase, canWrite }) {
  const [quotes, setQuotes] = useState([]);
  const [customers, setCustomers] = useState([]);
  const [form, setForm] = useState({ customer_id: "", title: "", lines: [BLANK] });
  const [error, setError] = useState("");
  const load = () => Promise.all([api("/v1/billing/quotes"), api("/v1/customers")]).then(([q, c]) => { setQuotes(q); setCustomers(c); }).catch((e) => setError(e.message));
  useEffect(() => { load(); }, []);
  const setLine = (i, patch) => setForm({ ...form, lines: form.lines.map((l, n) => n === i ? { ...l, ...patch } : l) });
  const total = form.lines.reduce((n, l) => n + (Number(l.quantity) || 0) * (Number(l.unit_price) || 0), 0);
  async function receipt(id) {
    setError("");
    try {
      const r = await fetch(`${apiBase}/v1/billing/quotes/${id}/receipt`, { headers: { Authorization: `Bearer ${localStorage.getItem("proofos_token") || ""}` } });
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `Download failed (${r.status})`);
      const url = URL.createObjectURL(await r.blob());
      const a = document.createElement("a"); a.href = url; a.download = `proofos-quote-${id}-receipt.txt`; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (x) { setError(x.message); }
  }
  async function send(e) {
    e.preventDefault(); setError("");
    const name = customers.find((c) => c.id === Number(form.customer_id))?.name;
    if (!await askConfirm(`Send this quote for ${money(total)} to ${name}? Their portal contacts will see it and can accept it.`)) return;
    try {
      await api("/v1/billing/quotes", { method: "POST", body: JSON.stringify({ customer_id: Number(form.customer_id), title: form.title,
        lines: form.lines.map((l) => ({ description: l.description, quantity: Number(l.quantity), unit_price: Number(l.unit_price) })) }) });
      setForm({ customer_id: "", title: "", lines: [BLANK] });
      await load();
    } catch (x) { setError(x.message); }
  }
  return (
    <section className="card ops-section" aria-label="Quotes">
      <h2 className="ops-section-title">Quotes</h2>
      <p className="ops-muted">Price a piece of work; the client accepts or declines it in their portal.</p>
      {error && <p role="alert">{error}</p>}
      {quotes.length ? <DataTable columns={["Quote", "Customer", "Total", "Status", ""]}>
        {quotes.map((q) => <tr key={q.id}><td><strong>{q.title}</strong><small>#{q.id}</small></td><td>{q.customer}</td><td>{money(q.total)}</td>
          <td><Status tone={TONE[q.status]}>{q.status === "sent" ? "Waiting for client" : q.status}</Status>{q.decided_by && <small>{q.decided_by}</small>}</td>
          <td>{TONE[q.status] && <button className="ops-link" onClick={() => receipt(q.id)}>Receipt</button>}{canWrite && q.status === "sent" && <button className="ops-link" onClick={async () => { if (!await askConfirm(`Withdraw quote "${q.title}"?`)) return; try { await api(`/v1/billing/quotes/${q.id}/withdraw`, { method: "POST" }); await load(); } catch (x) { setError(x.message); } }}>Withdraw</button>}</td></tr>)}
      </DataTable> : <p className="ops-muted">No quotes yet.</p>}
      {canWrite && <form className="quote-form" aria-label="New quote" onSubmit={send}>
        <div className="inline-fields">
          <label>Customer<select required aria-label="Quote customer" value={form.customer_id} onChange={(e) => setForm({ ...form, customer_id: e.target.value })}><option value="">Choose…</option>{customers.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
          <label>Quote title<input required minLength={2} maxLength={255} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></label>
        </div>
        {form.lines.map((l, i) => <div key={i} className="inline-fields">
          <label>Item<input required maxLength={255} value={l.description} onChange={(e) => setLine(i, { description: e.target.value })} /></label>
          <label>Quantity<input required type="number" min="0.01" step="0.01" value={l.quantity} onChange={(e) => setLine(i, { quantity: e.target.value })} /></label>
          <label>Unit price<input required type="number" min="0" step="0.01" value={l.unit_price} onChange={(e) => setLine(i, { unit_price: e.target.value })} /></label>
          {form.lines.length > 1 && <button type="button" className="ops-link" onClick={() => setForm({ ...form, lines: form.lines.filter((_, n) => n !== i) })}>Remove line</button>}
        </div>)}
        <div className="ops-head-actions"><button type="button" className="ops-button" onClick={() => setForm({ ...form, lines: [...form.lines, BLANK] })}>Add line</button><button type="submit" className="ops-button primary">Send quote ({money(total)})</button></div>
      </form>}
    </section>
  );
}

export function PaymentSettings({ api }) {
  const [form, setForm] = useState(null);
  const [note, setNote] = useState("");
  useEffect(() => { api("/v1/billing/payment-settings").then(setForm).catch((e) => setNote(e.message)); }, []);
  async function save(e) {
    e.preventDefault(); setNote("");
    try { setForm(await api("/v1/billing/payment-settings", { method: "PUT", body: JSON.stringify(form) })); setNote("Saved."); } catch (x) { setNote(x.message); }
  }
  return (
    <details className="card ops-section">
      <summary>How clients pay you</summary>
      <p className="ops-muted">Shown on unpaid invoices in the client portal. Money goes straight to you; ProofOS never handles it. Only an admin can change this.</p>
      {form && <form className="inline-fields" onSubmit={save}>
        <label>Your payment page (https)<input type="url" maxLength={500} value={form.link} onChange={(e) => setForm({ ...form, link: e.target.value })} /></label>
        <label>Instructions<input maxLength={1000} value={form.instructions} onChange={(e) => setForm({ ...form, instructions: e.target.value })} /></label>
        <button className="ops-button primary" type="submit">Save</button>
      </form>}
      {note && <p role="status" className="ops-muted">{note}</p>}
    </details>
  );
}

export function Automation({ api }) {
  const [form, setForm] = useState(null);
  const [note, setNote] = useState("");
  const [preview, setPreview] = useState(null);
  async function dryRun() {
    setNote("");
    try { setPreview(await api("/v1/billing/automation/dry-run")); } catch (x) { setNote(x.message); }
  }
  useEffect(() => { api("/v1/billing/automation").then(setForm).catch((e) => setNote(e.message)); }, []);
  async function save(e) {
    e.preventDefault(); setNote("");
    const days = Number(form.reminder_after_days) || 0;
    if ((form.auto_invoice || days) && !await askConfirm(`${form.auto_invoice ? "Invoices for last month will be issued without asking, starting within an hour. " : ""}${days ? "Customer contacts will be emailed about unpaid invoices." : ""}`)) return;
    try { setForm(await api("/v1/billing/automation", { method: "PUT", body: JSON.stringify({ ...form, reminder_after_days: days }) })); setNote("Saved."); } catch (x) { setNote(x.message); }
  }
  return (
    <details className="card ops-section">
      <summary>Automatic billing</summary>
      <p className="ops-muted">All off until you switch them on. Only an admin can change these.</p>
      {form && <form className="quote-form" onSubmit={save}>
        <label className="switch-label"><input type="checkbox" checked={form.auto_invoice} onChange={(e) => setForm({ ...form, auto_invoice: e.target.checked })} /> Issue last month's invoices automatically</label>
        <label className="switch-label"><input type="checkbox" checked={form.prorate_devices} onChange={(e) => setForm({ ...form, prorate_devices: e.target.checked })} /> Pro-rate per-device fees for endpoints added during the month</label>
        <div className="inline-fields"><label>Remind about unpaid invoices after (days, 0 = never)<input type="number" min="0" max="365" value={form.reminder_after_days} onChange={(e) => setForm({ ...form, reminder_after_days: e.target.value })} /></label>
          <button className="ops-button primary" type="submit">Save</button></div>
      </form>}
      <p><button type="button" className="ops-button" onClick={dryRun}>Preview last month's invoices</button></p>
      {preview && <div role="status" aria-label="Invoice preview">
        <p><strong>{preview.would_issue ? `${preview.would_issue} invoice${preview.would_issue === 1 ? "" : "s"} for ${preview.period}, ${money(preview.total)} in total.` : `Nothing to invoice for ${preview.period}.`}</strong> This is a preview: nothing was issued or sent.</p>
        {preview.customers.length > 0 && <ul className="contact-list">{preview.customers.map((c) => <li key={c.customer_id}><strong>{c.customer}</strong><small>{{ would_issue: money(c.total), already_issued: "Already invoiced", nothing_to_bill: "Nothing to bill" }[c.outcome]}</small></li>)}</ul>}
      </div>}
      {note && <p role="status" className="ops-muted">{note}</p>}
    </details>
  );
}
