import { useEffect, useState } from "react";
import { askConfirm } from "./ConfirmDialog.jsx";

const KINDS = { account: "Account", document: "Document", subscription: "Subscription", other: "Other" };

export default function HomeExtras({ api, apiBase, canWrite }) {
  const [summary, setSummary] = useState(null);
  const [settings, setSettings] = useState(null);
  const [items, setItems] = useState([]);
  const [form, setForm] = useState({ kind: "account", title: "", notes: "" });
  const [note, setNote] = useState("");
  async function load() {
    try {
      const [s, st, it] = await Promise.all([api(`/v1/home/summary?utc_offset_minutes=${-new Date().getTimezoneOffset()}`), api("/v1/home/settings"), api("/v1/home/items")]);
      setSummary(s); setSettings(st); setItems(it);
    } catch (e) { setNote(e.message); }
  }
  useEffect(() => { if (canWrite) load(); }, []);
  if (!canWrite) return null;
  const run = async (fn) => { setNote(""); try { await fn(); await load(); } catch (e) { setNote(e.message); } };
  const save = (patch) => { const next = { ...settings, ...patch }; setSettings(next); run(async () => { await api("/v1/home/settings", { method: "PUT", body: JSON.stringify(next) }); setNote("Saved."); }); };
  async function download() {
    try {
      const r = await fetch(`${apiBase}/v1/home/inventory.pdf`, { headers: { Authorization: `Bearer ${localStorage.getItem("proofos_token") || ""}` } });
      if (!r.ok) throw new Error(`Download failed (${r.status})`);
      const url = URL.createObjectURL(await r.blob());
      const a = document.createElement("a"); a.href = url; a.download = "household-inventory.pdf"; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) { setNote(e.message); }
  }
  const forecast = summary?.forecast;
  const [link, setLink] = useState("");
  const [shown, setShown] = useState(false);
  async function copyLink(made) {
    try {
      const r = made || await api("/v1/home/help-link");
      const full = `${window.location.origin}${r.path}`;
      setLink(full);
      try { await navigator.clipboard.writeText(full); setNote("Help link copied."); } catch { setShown(true); setNote("Select the link below and copy it."); }
    } catch (e) { setNote(e.message); }
  }
  const hours = Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{String(h).padStart(2, "0")}:00</option>);
  async function setBedtime(d, patch) {
    const next = { start: d.start, end: d.end, ...patch };
    if ((next.start < 0) !== (next.end < 0)) { if (next.start < 0) next.end = -1; else if (next.end < 0) next.end = 7; }
    if (next.start >= 0 && next.start === next.end) { setNote("Start and end must differ."); return; }
    if (next.start >= 0 && !await askConfirm(`${d.name} will be told to shut down, with 5 minutes' warning, whenever it is on between ${next.start}:00 and ${next.end}:00. Unsaved work can be lost.`)) return;
    await run(() => api(`/v1/home/devices/${d.id}/bedtime`, { method: "PUT", body: JSON.stringify({ start: next.start, end: next.end, utc_offset_minutes: -new Date().getTimezoneOffset() }) }));
  }
  return (
    <div className="ops-page">
      {note && <p role="status" className="ops-muted">{note}</p>}
      {settings && <section className="card ops-section" aria-label="Keeping watch">
        <h2 className="ops-section-title">Keeping watch</h2>
        <label className="switch-label"><input type="checkbox" checked={settings.weekly_digest} onChange={(e) => save({ weekly_digest: e.target.checked })} /> Email me a weekly summary</label>
        <label className="switch-label"><input type="checkbox" checked={settings.watch_network} onChange={(e) => save({ watch_network: e.target.checked })} /> Tell me when a new device joins my Wi-Fi (one of your computers looks once a day)</label>
      </section>}
      {summary?.bedtimes?.length > 0 && <section className="card ops-section" aria-label="Bedtime">
        <h2 className="ops-section-title">Bedtime</h2>
        <p className="ops-muted">The computer shuts down at night, after a 5-minute warning. It needs the ProofOS agent installed. This also saves power.</p>
        {summary.bedtimes.map((d) => <div key={d.id} className="inline-fields">
          <strong>{d.name}{d.person ? ` (${d.person})` : ""}</strong>
          <label>From<select aria-label={`${d.name} bedtime from`} value={d.start} onChange={(e) => setBedtime(d, { start: Number(e.target.value) })}><option value={-1}>Off</option>{hours}</select></label>
          <label>Until<select aria-label={`${d.name} bedtime until`} value={d.end} onChange={(e) => setBedtime(d, { end: Number(e.target.value) })}><option value={-1}>Off</option>{hours}</select></label>
          {d.start >= 0 && <button type="button" className="ops-button" onClick={() => run(async () => { await api(`/v1/home/devices/${d.id}/bedtime/snooze`, { method: "POST" }); setNote(`${d.name} has one more hour.`); })}>One more hour</button>}
        </div>)}
      </section>}
      <section className="card ops-section" aria-label="Help button">
        <h2 className="ops-section-title">Help button for family</h2>
        <p className="ops-muted">A private page with one button, for a parent or child to bookmark. Pressing it alerts you. To look after a relative's computer elsewhere, add it above and install the agent on it.</p>
        <div className="ops-head-actions">
          {summary?.help_link_on && <button type="button" className="ops-button primary" onClick={() => copyLink()}>Copy help link</button>}
          <button type="button" className="ops-button" onClick={async () => { if (summary?.help_link_on && !await askConfirm("Make a new link? The old one stops working.")) return; setShown(false); run(async () => { await copyLink(await api("/v1/home/help-link", { method: "POST" })); }); }}>{summary?.help_link_on ? "Make a new help link" : "Make a help link"}</button>
        </div>
        {link && <p><input readOnly aria-label="Help link" value={shown ? link : `${link.split("#")[0]}#••••••••`} onFocus={(e) => e.target.select()} style={{ width: "100%" }} />
          <button type="button" className="ops-link" onClick={() => setShown(!shown)}>{shown ? "Hide" : "Show"}</button></p>}
      </section>
      {summary?.ages?.length > 0 && <section className="card ops-section" aria-label="Device age">
        <h2 className="ops-section-title">When to replace</h2>
        {forecast.replace_now.length > 0 && <p>Due now: {forecast.replace_now.map((d) => `${d.name} (${d.age} years)`).join(", ")}. About ${forecast.budget_now.toLocaleString()}.</p>}
        {forecast.next_year.length > 0 && <p>Due next year: {forecast.next_year.map((d) => d.name).join(", ")}.</p>}
        <p className="ops-muted">Computers are usually worth replacing after about 5 years.</p>
        <div className="inline-fields">{summary.ages.map((d) => <label key={d.id}>{d.name}: year bought<input type="number" min="1990" max={new Date().getFullYear()} defaultValue={d.purchase_year || ""}
          onBlur={(e) => { const year = Number(e.target.value) || 0; if (year !== d.purchase_year) run(() => api(`/v1/home/devices/${d.id}/age`, { method: "PUT", body: JSON.stringify({ purchase_year: year }) })); }} /></label>)}</div>
      </section>}
      <section className="card ops-section" aria-label="Family vault">
        <h2 className="ops-section-title">Family vault</h2>
        <p className="ops-muted">What your family would need to find in an emergency, and a list for home insurance. <strong>Never write passwords here.</strong></p>
        {settings && <form className="inline-fields" onSubmit={(e) => { e.preventDefault(); save({ emergency_contact: new FormData(e.target).get("contact") }); }}>
          <label>Emergency contact<input name="contact" maxLength={500} defaultValue={settings.emergency_contact} placeholder="Name and phone" /></label>
          <button className="ops-button" type="submit">Save contact</button>
        </form>}
        {items.length > 0 && <ul className="oncall-list">{items.map((i) => <li key={i.id}><span><strong>{i.title}</strong><small>{KINDS[i.kind]}{i.notes ? ` · ${i.notes}` : ""}</small></span>
          <button type="button" className="ops-link" onClick={async () => { if (await askConfirm(`Remove "${i.title}" from the vault?`)) run(() => api(`/v1/home/items/${i.id}`, { method: "DELETE" })); }}>Remove</button></li>)}</ul>}
        <form className="inline-fields" aria-label="Add to vault" onSubmit={(e) => { e.preventDefault(); run(async () => { await api("/v1/home/items", { method: "POST", body: JSON.stringify(form) }); setForm({ kind: form.kind, title: "", notes: "" }); }); }}>
          <label>Kind<select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value })}>{Object.entries(KINDS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
          <label>What it is<input required maxLength={200} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} placeholder="Home insurance policy" /></label>
          <label>Where to find it<input maxLength={1000} value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} placeholder="Blue folder in the desk" /></label>
          <button className="ops-button primary" type="submit">Add</button>
        </form>
        <button type="button" className="ops-button" onClick={download}>Download family inventory (PDF)</button>
      </section>
    </div>
  );
}
