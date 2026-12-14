import { useEffect, useState } from "react";

export default function EscalationPanel({ api, canWrite }) {
  const [form, setForm] = useState(null);
  const [note, setNote] = useState("");
  useEffect(() => { api("/v1/monitor/escalation").then(setForm).catch((e) => setNote(e.message)); }, []);
  async function save(e) {
    e.preventDefault(); setNote("");
    try {
      setForm(await api("/v1/monitor/escalation", { method: "PUT", body: JSON.stringify({ after_minutes: Number(form.after_minutes) || 0, email: form.email || "" }) }));
      setNote("Saved.");
    } catch (x) { setNote(x.message); }
  }
  return (
    <section className="card ops-section" aria-label="Alert escalation">
      <h2 className="ops-section-title">Alert escalation</h2>
      <p className="ops-muted">An alert nobody acknowledges is sent once more, to your Slack, Teams or PagerDuty connectors, by email to one person on your team, and as a push notification to phones that switched notifications on. 0 minutes turns it off.</p>
      {form && <form className="inline-fields" onSubmit={save}>
        <label>Minutes without acknowledgement<input type="number" min="0" max="1440" value={form.after_minutes} onChange={(e) => setForm({ ...form, after_minutes: e.target.value })} /></label>
        <label>Also email (a user in this workspace)<input type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></label>
        <button className="ops-button" type="submit" disabled={!canWrite}>Save</button>
      </form>}
      {note && <p role="status" className="ops-muted">{note}</p>}
    </section>
  );
}
