import { useCallback, useEffect, useState } from "react";
import { askConfirm } from "./ConfirmDialog.jsx";

const day = (v) => new Date(v).toLocaleDateString(undefined, { dateStyle: "medium" });
function statusLine(d) {
  if (d.status === "current") return `Checked ${day(d.verified_at)} by ${d.verified_by}. Check again by ${day(d.review_due)}.`;
  if (d.status === "stale") return `May be out of date. Last checked ${day(d.verified_at)} by ${d.verified_by}.`;
  return "Nobody has checked this yet.";
}

function Editor({ initial, people, onSave, onCancel }) {
  const [form, setForm] = useState(initial);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function save(e) {
    e.preventDefault(); setError(""); setBusy(true);
    try { await onSave(form); } catch (x) { setError(x.message); setBusy(false); }
  }
  return <form aria-label="Edit documentation" onSubmit={save} style={{ display: "grid", gap: 10, marginTop: 10 }}>
    <label>Title<input required minLength={2} maxLength={200} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></label>
    <label>What a technician needs to know<textarea required rows={10} maxLength={50000} value={form.body} onChange={(e) => setForm({ ...form, body: e.target.value })} /></label>
    <p className="ops-muted" style={{ margin: 0 }}>Keep passwords in the Vault. Write which Vault entry to use instead.</p>
    <div className="inline-fields">
      <label>Owner<select value={form.owner_id || ""} onChange={(e) => setForm({ ...form, owner_id: e.target.value ? Number(e.target.value) : null })}>
        <option value="">Nobody</option>{people.map((p) => <option key={p.id} value={p.id}>{p.email}</option>)}</select></label>
      <label>Check it again every<select value={form.review_every_days} onChange={(e) => setForm({ ...form, review_every_days: Number(e.target.value) })}>
        {[...new Set([30, 90, 180, 365, form.review_every_days])].sort((a, b) => a - b).map((n) => <option key={n} value={n}>{n} days</option>)}</select></label>
    </div>
    <div style={{ display: "flex", gap: 8 }}>
      <button className="ops-button primary" type="submit" disabled={busy}>Save</button>
      <button className="ops-button" type="button" onClick={onCancel}>Cancel</button>
    </div>
    {error && <p role="alert">{error}</p>}
  </form>;
}

export default function ClientDocs({ api, customerId, ticket }) {
  const path = ticket ? `/v1/client-docs/tickets/${ticket.id}` : `/v1/client-docs/clients/${customerId}`;
  const [data, setData] = useState(null);
  const [shown, setShown] = useState(null);
  const [editing, setEditing] = useState(null);
  const [error, setError] = useState("");
  const load = useCallback(() => api(path).then(setData).catch((e) => setError(e.message)), [api, path]);
  useEffect(() => { setData(null); setShown(null); setEditing(null); setError(""); load(); }, [path, ticket?.customer_id, ticket?.device_id]);
  if (!data) return error ? <p className="ops-muted">Documentation could not load: {error}</p> : null;
  if (!data.client) return null;
  const json = (method, body) => ({ method, body: JSON.stringify(body) });
  async function save(form) {
    const body = { title: form.title, body: form.body, owner_id: form.owner_id || null, review_every_days: form.review_every_days };
    const saved = form.id ? await api(`/v1/client-docs/${form.id}`, json("PUT", { ...body, version: form.version }))
      : await api(`/v1/client-docs/clients/${data.client.id}`, json("POST", body));
    setEditing(null); setShown(saved.id);
    await load();
  }
  async function act(fn) {
    setError("");
    try { await fn(); await load(); } catch (e) { setError(e.message); }
  }
  function start(value) {
    const t = data.templates.find((x) => x.title === value);
    setEditing({ title: t ? t.title : "", body: t ? t.body : "", owner_id: null, review_every_days: 180 });
  }
  return <section aria-label="Client documentation" style={{ display: "grid", gap: 8, marginTop: 16 }}>
    <h3 className="ops-section-title">{ticket ? `About ${data.client.name}` : "Documentation"}</h3>
    {data.docs.length === 0 && !editing && <p className="ops-muted">Nothing written down for {data.client.name} yet.</p>}
    {data.docs.length > 0 && <ul className="contact-list">{data.docs.map((d) => <li key={d.id}>
      <strong>{d.title}</strong>
      <small>{[statusLine(d), d.owner ? `Owner: ${d.owner}` : ""].filter(Boolean).join(" ")}</small>
      <button type="button" className="ops-link" aria-expanded={shown === d.id} onClick={() => setShown(shown === d.id ? null : d.id)}>{shown === d.id ? "Close" : "Read"}</button>
      {shown === d.id && editing?.id !== d.id && <div>
        <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{d.body}</p>
        {data.can_edit && <div style={{ display: "flex", gap: 12, flexWrap: "wrap" }}>
          <button type="button" className="ops-link" onClick={() => act(() => api(`/v1/client-docs/${d.id}/verify`, json("POST", { version: d.version })))}>This is still right</button>
          <button type="button" className="ops-link" onClick={() => setEditing(d)}>Edit</button>
          {data.can_delete && !ticket && <button type="button" className="ops-link" onClick={async () => { if (await askConfirm(`Delete "${d.title}" for ${data.client.name}? This cannot be undone.`)) act(() => api(`/v1/client-docs/${d.id}`, { method: "DELETE" })); }}>Delete</button>}
        </div>}
      </div>}
      {editing?.id === d.id && <Editor key={`${d.id}-${d.version}`} initial={editing} people={data.people} onSave={save} onCancel={() => setEditing(null)} />}
    </li>)}</ul>}
    {editing && !editing.id && <Editor key={editing.title || "blank"} initial={editing} people={data.people} onSave={save} onCancel={() => setEditing(null)} />}
    {data.can_edit && !editing && <label>Add a page
      <select aria-label="Add a documentation page" value="" onChange={(e) => e.target.value && start(e.target.value)}>
        <option value="">Choose a template…</option>
        {data.templates.map((t) => <option key={t.title}>{t.title}</option>)}
        <option value="__blank">Blank page</option>
      </select></label>}
    {error && <p role="alert">{error}</p>}
  </section>;
}
