import { useEffect, useState } from "react";
import { askConfirm } from "./ConfirmDialog.jsx";

const when = (v) => new Date(v).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });

export default function OnCallPanel({ api, canWrite }) {
  const [data, setData] = useState(null);
  const [form, setForm] = useState({ user_ids: [], starts_at: "", ends_at: "", weeks: 1 });
  const [note, setNote] = useState("");
  const load = () => api("/v1/monitor/oncall").then(setData).catch((e) => setNote(e.message));
  useEffect(() => { load(); }, []);
  async function save(e) {
    e.preventDefault(); setNote("");
    try {
      await api("/v1/monitor/oncall", { method: "POST", body: JSON.stringify({ user_ids: form.user_ids, weeks: Number(form.weeks) || 1,
        starts_at: new Date(form.starts_at).toISOString(), ends_at: new Date(form.ends_at).toISOString() }) });
      setForm({ user_ids: [], starts_at: "", ends_at: "", weeks: 1 });
      await load();
    } catch (x) { setNote(x.message); }
  }
  async function remove(s) {
    if (!await askConfirm(`Remove the on-call shift for ${s.email} starting ${when(s.starts_at)}?`)) return;
    try { await api(`/v1/monitor/oncall/${s.id}`, { method: "DELETE" }); await load(); } catch (x) { setNote(x.message); }
  }
  return (
    <section className="card ops-section" aria-label="On-call schedule">
      <h2 className="ops-section-title">On-call schedule</h2>
      <p className="ops-muted">Whoever is on call is emailed when an alert is escalated, and gets a push notification if they switched notifications on from the Alerts screen on their phone (set the minutes above; 0 means nothing is sent).</p>
      {data && (data.shifts.length ? <ul className="oncall-list">{data.shifts.slice(0, 10).map((s) => <li key={s.id}>
        <span><strong>{s.email}</strong>{s.active ? " · on call now" : ""}<small>{when(s.starts_at)} – {when(s.ends_at)}</small></span>
        {canWrite && <button type="button" className="ops-link" onClick={() => remove(s)}>Remove</button>}
      </li>)}</ul> : <p className="ops-muted">Nobody is scheduled.</p>)}
      {data && data.shifts.length > 10 && <p className="ops-muted">{data.shifts.length - 10} later shifts not shown.</p>}
      {data && canWrite && <form className="inline-fields" onSubmit={save}>
        <label>People, taking turns<select multiple required aria-label="People on call" className="oncall-people" value={form.user_ids.map(String)}
          onChange={(e) => setForm({ ...form, user_ids: [...e.target.selectedOptions].map((o) => Number(o.value)) })}>
          {data.people.map((p) => <option key={p.id} value={p.id}>{p.email}</option>)}</select></label>
        <label>First shift starts<input type="datetime-local" required value={form.starts_at} onChange={(e) => setForm({ ...form, starts_at: e.target.value })} /></label>
        <label>Ends<input type="datetime-local" required value={form.ends_at} onChange={(e) => setForm({ ...form, ends_at: e.target.value })} /></label>
        <label>Repeat for weeks<input type="number" min="1" max="26" value={form.weeks} onChange={(e) => setForm({ ...form, weeks: e.target.value })} /></label>
        <button className="ops-button primary" type="submit">Add shifts</button>
      </form>}
      {note && <p role="alert">{note}</p>}
    </section>
  );
}
