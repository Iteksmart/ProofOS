import { askConfirm } from "./ConfirmDialog.jsx";
import React, { useEffect, useState } from "react";
import { DataTable, Empty, Metrics, PageHead, Status } from "./Operations";
import { relative } from "./shared";

const DUR = [[30, "30 seconds"], [300, "5 minutes"], [900, "15 minutes"], [3600, "1 hour"], [14400, "4 hours"], [86400, "1 day"], [259200, "3 days"]];
const dur = (s) => (s == null ? "—" : s >= 172800 ? `${Math.round(s / 86400)} days` : s >= 7200 ? `${Math.round(s / 3600)} h` : s >= 120 ? `${Math.round(s / 60)} min` : `${s} s`);
const TONE = { ready: "good", "at risk": "warn", "not ready": "bad", passed: "good", failed: "bad", running: "neutral" };

export function ContinuumPage({ api, canWrite, devices }) {
  const [data, setData] = useState(null);
  const [tab, setTab] = useState("services");
  const [error, setError] = useState("");
  const load = () => api("/v1/continuum").then(setData).catch((e) => setError(e.message));
  useEffect(() => { load(); const t = setInterval(load, 30000); return () => clearInterval(t); }, []);
  if (!data) return <div className="ops-page"><p className="ops-muted">{error || "Loading Continuum…"}</p></div>;
  const t = data.totals;
  return (
    <div className="ops-page">
      <PageHead eyebrow="Resilience" title="Continuum" description="Know how each business service comes back after a failure, and prove it. Every endpoint has a versioned blueprint (its Infrastructure DNA) that tracks drift. Each service has recovery targets: how long it may be down (RTO) and how much data may be lost (RPO). ProofOS checks readiness against them, shows what breaks if something fails, and runs real recovery drills, with the results sealed as proof." />
      {error && <p role="alert">{error}</p>}
      <Metrics items={[["Services", t.services, `${t.ready} ready`], ["At risk", t.at_risk, "Below their recovery targets"],
        ["Blueprints", t.blueprints, `of ${data.dna.length} endpoints`], ["Order of recovery", data.order.length ? "set" : "—", "Dependencies first"]]} />
      <div className="ops-toolbar" role="tablist">{[["services", "Services and readiness"], ["whatif", "What if…"], ["dna", "Infrastructure DNA"]].map(([k, l]) =>
        <button key={k} role="tab" aria-selected={tab === k} className={`ops-button ${tab === k ? "primary" : ""}`} onClick={() => setTab(k)}>{l}</button>)}</div>
      {tab === "services" && <Services api={api} data={data} canWrite={canWrite} devices={devices} reload={load} />}
      {tab === "whatif" && <WhatIf api={api} data={data} devices={devices} />}
      {tab === "dna" && <Dna api={api} data={data} />}
    </div>
  );
}

function Services({ api, data, canWrite, devices, reload }) {
  const [form, setForm] = useState(null);
  const [note, setNote] = useState("");
  const byId = Object.fromEntries(data.services.map((s) => [s.id, s]));
  const ordered = data.order.map((i) => byId[i]).filter(Boolean);
  return <div>
    {canWrite && <div className="ops-toolbar"><button className="ops-button primary" onClick={() => setForm(form ? null : { name: "", tier: "cold", rto_s: 3600, rpo_s: 86400, device_ids: [], standby_device_id: null, depends_on: [], runbook: "" })}>{form ? "Close" : "Add a service"}</button></div>}
    {form && <ServiceForm api={api} form={form} setForm={setForm} services={data.services} devices={devices} tiers={data.tiers} onDone={() => { setForm(null); reload(); }} />}
    {note && <p role="status" className="ops-muted">{note}</p>}
    {ordered.length ? ordered.map((s, i) => <section key={s.id} className="card ops-section" aria-label={s.name}>
      <div className="ops-toolbar"><div style={{ flex: 1 }}><p className="ops-eyebrow">Recover #{i + 1} · {s.tier} standby</p><h2 className="ops-section-title">{s.name}</h2>
        <p className="ops-muted">Down for at most <strong>{dur(s.rto_s)}</strong> · lose at most <strong>{dur(s.rpo_s)}</strong> of data · {s.devices.map((d) => d.hostname).join(", ") || "no endpoints"}{s.standby && ` · standby ${s.standby.hostname}`}{s.depends_on.length > 0 && ` · needs ${s.depends_on.map((d) => byId[d]?.name).filter(Boolean).join(", ")}`}</p></div>
        <div className="cx-score"><strong>{s.readiness.score}%</strong><Status tone={TONE[s.readiness.status]}>{s.readiness.status}</Status></div></div>
      <div className="bar" aria-hidden="true" style={{ maxWidth: "100%" }}><i style={{ width: `${s.readiness.score}%` }} /></div>
      {s.readiness.findings.length > 0 && <ul className="cx-findings">{s.readiness.findings.map((f, j) => <li key={j}>{f}</li>)}</ul>}
      {s.last_drill && <p className="ops-muted">Last drill {relative(s.last_drill.created_at)}: <Status tone={TONE[s.last_drill.status]}>{s.last_drill.status}</Status>
        {s.last_drill.detail.measured_rto_seconds != null && <> · restored in {dur(s.last_drill.detail.measured_rto_seconds)} · data {dur(s.last_drill.detail.measured_rpo_seconds)} old</>}
        {s.last_drill.detail.problems?.length > 0 && <> · {s.last_drill.detail.problems.join("; ")}</>}</p>}
      {s.runbook && <details><summary>Runbook</summary><pre className="ops-code">{s.runbook}</pre></details>}
      {canWrite && <div className="ops-toolbar">
        <button className="ops-button" disabled={s.last_drill?.status === "running"} onClick={async () => { setNote(""); try { const r = await api(`/v1/continuum/services/${s.id}/drill`, { method: "POST", body: "{}" }); setNote(r.note); reload(); } catch (e) { setNote(e.message); } }}>{s.last_drill?.status === "running" ? "Drill running…" : "Run a recovery drill"}</button>
        <button className="ops-link" onClick={() => setForm({ ...s, device_ids: s.devices.map((d) => d.id), standby_device_id: s.standby?.id || null })}>Edit</button>
        {s.standby && <button className="ops-button" onClick={async () => { setNote(""); try { const r = await api(`/v1/continuum/services/${s.id}/recover`, { method: "POST", body: "{}" }); setNote(r.note); } catch (e) { setNote(e.message); } }}>Recover to standby</button>}
        <button className="ops-link danger" onClick={async () => { if (await askConfirm(`Remove the recovery plan for ${s.name}? Drill history stays in the proof record.`)) { await api(`/v1/continuum/services/${s.id}`, { method: "DELETE" }); reload(); } }}>Remove</button>
      </div>}
    </section>) : <Empty title="No services yet">Add a business service (for example Payroll, Email, Website) with the endpoints it runs on and how fast it must come back.</Empty>}
  </div>;
}

function ServiceForm({ api, form, setForm, services, devices, tiers, onDone }) {
  const [error, setError] = useState("");
  const eps = devices.filter((d) => d.status !== "retired");
  const toggle = (k, id) => setForm({ ...form, [k]: form[k].includes(id) ? form[k].filter((x) => x !== id) : [...form[k], id] });
  async function save(e) {
    e.preventDefault(); setError("");
    const body = { name: form.name, tier: form.tier, rto_s: Number(form.rto_s), rpo_s: Number(form.rpo_s), device_ids: form.device_ids, standby_device_id: form.standby_device_id || null, depends_on: form.depends_on, runbook: form.runbook };
    try { await api(form.id ? `/v1/continuum/services/${form.id}` : "/v1/continuum/services", { method: form.id ? "PUT" : "POST", body: JSON.stringify(body) }); onDone(); } catch (x) { setError(x.message); }
  }
  return <form className="card ops-section" onSubmit={save} aria-label="Recovery plan">
    <div className="ops-form-grid">
      <label className="field"><span>Service name</span><input className="field-input" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="Payroll" /></label>
      <label className="field"><span>Standby</span><select className="field-input" value={form.tier} onChange={(e) => setForm({ ...form, tier: e.target.value })}>{Object.entries(tiers).map(([k, v]) => <option key={k} value={k}>{k}: {v}</option>)}</select></label>
      <label className="field"><span>May be down for at most (RTO)</span><select className="field-input" value={form.rto_s} onChange={(e) => setForm({ ...form, rto_s: e.target.value })}>{DUR.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
      <label className="field"><span>May lose at most (RPO)</span><select className="field-input" value={form.rpo_s} onChange={(e) => setForm({ ...form, rpo_s: e.target.value })}>{DUR.map(([v, l]) => <option key={v} value={v}>{l} of data</option>)}</select></label>
      <label className="field"><span>Standby endpoint (warm or hot)</span><select className="field-input" value={form.standby_device_id || ""} onChange={(e) => setForm({ ...form, standby_device_id: e.target.value ? Number(e.target.value) : null })}><option value="">None</option>{eps.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}</select></label>
      <label className="field"><span>Runbook: the recovery steps, in order</span><textarea className="field-input" rows={5} value={form.runbook} onChange={(e) => setForm({ ...form, runbook: e.target.value })} placeholder={"1. Restore db-01 from the latest backup\n2. Start PostgreSQL and check it\n3. Point the app at the database"} /></label>
    </div>
    <fieldset className="rollout-devices"><legend>Runs on</legend>{eps.map((d) => <label key={d.id} className="check-inline"><input type="checkbox" checked={form.device_ids.includes(d.id)} onChange={() => toggle("device_ids", d.id)} />{d.hostname}</label>)}</fieldset>
    {services.filter((s) => s.id !== form.id).length > 0 && <fieldset className="rollout-devices"><legend>Needs these services first</legend>{services.filter((s) => s.id !== form.id).map((s) => <label key={s.id} className="check-inline"><input type="checkbox" checked={form.depends_on.includes(s.id)} onChange={() => toggle("depends_on", s.id)} />{s.name}</label>)}</fieldset>}
    {error && <p role="alert">{error}</p>}
    <button className="ops-button primary">Save</button>
  </form>;
}

function WhatIf({ api, data, devices }) {
  const [pick, setPick] = useState("");
  const [res, setRes] = useState(null);
  const [error, setError] = useState("");
  async function run(v) {
    setPick(v); setRes(null); setError(""); if (!v) return;
    const [kind, id] = v.split(":");
    try { setRes(await api("/v1/continuum/what-if", { method: "POST", body: JSON.stringify(kind === "d" ? { device_id: Number(id) } : { service_id: Number(id) }) })); } catch (e) { setError(e.message); }
  }
  return <section className="card ops-section" aria-label="What if">
    <p className="ops-muted">Pick something that could fail. ProofOS shows which services stop, whether they can meet their targets today, and the order to recover them in. Nothing is changed.</p>
    <select className="field-input" value={pick} onChange={(e) => run(e.target.value)} aria-label="What fails">
      <option value="">What if this fails…</option>
      <optgroup label="Endpoints">{devices.filter((d) => d.status !== "retired").map((d) => <option key={d.id} value={`d:${d.id}`}>{d.hostname}</option>)}</optgroup>
      <optgroup label="Services">{data.services.map((s) => <option key={s.id} value={`s:${s.id}`}>{s.name}</option>)}</optgroup>
    </select>
    {error && <p role="alert">{error}</p>}
    {res && <><p><strong>{res.summary}</strong></p>
      {res.impacted.length > 0 && <DataTable columns={["#", "Service", "Targets", "Readiness", "How it comes back"]}>{res.impacted.map((s, i) => <tr key={s.id}>
        <td>{i + 1}</td><td><strong>{s.name}</strong><small>{s.tier}</small></td><td><small>down ≤ {s.rto} · loss ≤ {s.rpo}</small></td>
        <td><Status tone={s.meets_targets ? "good" : "warn"}>{s.readiness}%</Status>{s.findings.map((f, j) => <small key={j}>{f}</small>)}</td><td>{s.recovery}</td></tr>)}</DataTable>}</>}
  </section>;
}

function Dna({ api, data }) {
  const [open, setOpen] = useState(null);
  const [view, setView] = useState(null);
  async function show(id) { if (open === id) { setOpen(null); return; } setOpen(id); setView(null); setView(await api(`/v1/continuum/dna/${id}`)); }
  async function download(id, host) {
    const m = await api(`/v1/continuum/dna/${id}`);
    const url = URL.createObjectURL(new Blob([JSON.stringify(m.manifest, null, 2)], { type: "application/json" }));
    const a = document.createElement("a"); a.href = url; a.download = `${host}-dna.json`; a.click(); URL.revokeObjectURL(url);
  }
  return <section className="card ops-section" aria-label="Infrastructure DNA">
    <p className="ops-muted">Each endpoint's blueprint: hardware, operating system, storage, network, software, security settings, monitoring and backups, in the <code>continuum.itechsmart.dev/v1alpha1</code> format. A new version is recorded only when something real changes; operating-system, security, backup and removed-software changes raise a drift alert.</p>
    <DataTable columns={["Endpoint", "Versions", "Last change", "Drift", ""]}>{data.dna.map((d) => <React.Fragment key={d.device_id}><tr>
      <td><strong>{d.hostname}</strong><small>{d.os}</small></td><td>{d.versions || "—"}</td><td>{d.captured ? <small>{relative(d.captured)}</small> : <small>waiting for inventory</small>}</td>
      <td><small>{d.drift && Object.keys(d.drift).length ? [d.drift.software_added && `+${d.drift.software_added.length}`, d.drift.software_removed && `−${d.drift.software_removed.length}`, d.drift.software_changed && `${d.drift.software_changed.length} updated`, ...(d.drift.sections_changed || [])].filter(Boolean).join(", ") : "—"}</small></td>
      <td>{d.versions > 0 && <><button className="ops-link" onClick={() => show(d.device_id)}>{open === d.device_id ? "Close" : "View"}</button> · <button className="ops-link" onClick={() => download(d.device_id, d.hostname)}>Export</button></>}</td></tr>
      {open === d.device_id && <tr><td colSpan={5}>{view ? <div className="lead-detail">
        <p className="font-mono"><small>sha256 {view.versions[0]?.sha256}</small></p>
        {view.versions.length > 1 && <DataTable columns={["When", "What changed"]}>{view.versions.slice(0, 10).map((v) => <tr key={v.id}><td><small>{relative(v.captured)}</small></td>
          <td><small>{Object.keys(v.drift).length ? Object.entries(v.drift).map(([k, x]) => `${k.replace("_", " ")}: ${x.slice(0, 6).join(", ")}${x.length > 6 ? "…" : ""}`).join(" · ") : "first blueprint"}</small></td></tr>)}</DataTable>}
        <details><summary>Blueprint</summary><pre className="ops-code">{JSON.stringify(view.manifest, null, 2)}</pre></details></div> : <p className="ops-muted">Loading…</p>}</td></tr>}
    </React.Fragment>)}</DataTable>
  </section>;
}
