import { askConfirm } from "./ConfirmDialog.jsx";
import React, { useEffect, useMemo, useState } from "react";
import { DataTable, Empty, Metrics, PageHead, Status } from "./Operations";
import { relative, when } from "./shared";

const PRESETS = [["10,50,100", "Pilot 10% → 50% → everyone"], ["25,100", "Pilot 25% → everyone"], ["5,25,50,100", "Careful: 5% → 25% → 50% → everyone"], ["100", "Everyone at once"]];
const statusTone = (s) => ({ running: "warn", completed: "good", paused: "bad", cancelled: "neutral", draft: "neutral" }[s] || "neutral");
const ACTION_LABEL = { install: "Install", update: "Update", uninstall: "Remove" };

function RolloutForm({ api, devices, patches, preset, onDone, onCancel }) {
  const agents = devices.filter((d) => d.agent_version);
  const [form, setForm] = useState({
    kind: preset.kind, app_key: preset.app_key || "", patch_name: preset.patch_name || "", action: preset.action || "update",
    name: preset.name || "", scope: preset.device_ids ? "chosen" : "all", device_ids: preset.device_ids || [], rings: "10,50,100",
    failure_threshold: 5, soak_minutes: 60, reboot: "if_required",
  });
  const [error, setError] = useState("");
  const pool = form.scope === "all" ? agents.map((d) => d.id) : form.device_ids;
  const patchNames = useMemo(() => [...new Set(patches.filter((p) => ["pending", "failed"].includes(p.status)).map((p) => p.name))].sort(), [patches]);

  async function submit(e) {
    e.preventDefault();
    setError("");
    const rings = form.rings.split(",").map(Number);
    const first = Math.min(pool.length, Math.max(1, Math.ceil((pool.length * rings[0]) / 100)));
    if (pool.length && !await askConfirm(`Start now on ${first} of ${pool.length} endpoint${pool.length === 1 ? "" : "s"}? ${first < pool.length ? "The rest follow ring by ring if this one stays under the failure limit." : "That is all of them at once."}`)) return;
    try {
      await api("/v1/software/rollouts", { method: "POST", body: JSON.stringify({
        name: form.name || `${ACTION_LABEL[form.action]} ${form.kind === "app" ? preset.title || form.app_key : form.patch_name}`,
        kind: form.kind, app_key: form.kind === "app" ? form.app_key : null, patch_name: form.kind === "patch" ? form.patch_name : null,
        action: form.action, reboot: form.reboot, device_ids: pool, ring_percents: form.rings.split(",").map(Number),
        failure_threshold: Number(form.failure_threshold), soak_minutes: Number(form.soak_minutes) }) });
      onDone();
    } catch (err) { setError(err.message); }
  }

  return (
    <form className="card ops-section rollout-form" aria-label="Staged rollout" onSubmit={submit}>
      <div className="ops-toolbar"><h2 className="ops-section-title">Staged rollout{preset.title ? `: ${preset.title}` : ""}</h2>
        <button type="button" className="ops-button" onClick={onCancel}>Cancel</button></div>
      <p className="ops-muted">Changes go out in rings. Each ring must finish under the failure limit and wait out the soak time before the next starts. Too many failures pause the rollout.</p>
      {error && <p role="alert">{error}</p>}
      <div className="form-row grid md:grid-cols-3 gap-2">
        {form.kind === "app" ? <label className="field"><span>Change</span>
          <select className="field-input" value={form.action} onChange={(e) => setForm({ ...form, action: e.target.value })}>
            {Object.entries(ACTION_LABEL).map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
          : <label className="field"><span>Patch</span>
            <select className="field-input" required value={form.patch_name} onChange={(e) => setForm({ ...form, patch_name: e.target.value })}>
              <option value="">Choose a patch…</option>{patchNames.map((n) => <option key={n} value={n}>{n}</option>)}</select></label>}
        <label className="field"><span>Endpoints</span>
          <select className="field-input" value={form.scope} onChange={(e) => setForm({ ...form, scope: e.target.value })}>
            <option value="all">All endpoints with an agent ({agents.length})</option><option value="chosen">Choose endpoints</option></select></label>
        <label className="field"><span>Rings</span>
          <select className="field-input" value={form.rings} onChange={(e) => setForm({ ...form, rings: e.target.value })}>
            {PRESETS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <label className="field"><span>Pause if failures exceed (%)</span>
          <input className="field-input" type="number" min="0" max="100" value={form.failure_threshold} onChange={(e) => setForm({ ...form, failure_threshold: e.target.value })} /></label>
        <label className="field"><span>Soak time between rings (minutes)</span>
          <input className="field-input" type="number" min="0" max="10080" value={form.soak_minutes} onChange={(e) => setForm({ ...form, soak_minutes: e.target.value })} /></label>
        {form.kind === "patch" && <label className="field"><span>Reboot</span>
          <select className="field-input" value={form.reboot} onChange={(e) => setForm({ ...form, reboot: e.target.value })}>
            <option value="if_required">Only if required</option><option value="never">Never</option><option value="always">Always</option></select></label>}
      </div>
      {form.scope === "chosen" && <fieldset className="rollout-devices"><legend>Endpoints (the first ticked become the pilot ring)</legend>
        {agents.map((d) => <label key={d.id} className="check-inline"><input type="checkbox" checked={form.device_ids.includes(d.id)}
          onChange={(e) => setForm({ ...form, device_ids: e.target.checked ? [...form.device_ids, d.id] : form.device_ids.filter((x) => x !== d.id) })} />{d.hostname}</label>)}
      </fieldset>}
      <div className="ops-toolbar"><small className="ops-muted">{pool.length} endpoint{pool.length === 1 ? "" : "s"} · rings of {form.rings.split(",").join("% → ")}%</small>
        <button className="ops-button primary" type="submit" disabled={!pool.length}>Start rollout</button></div>
    </form>
  );
}

function RolloutCard({ api, r, canWrite, onChange }) {
  const act = async (action) => { try { await api(`/v1/software/rollouts/${r.id}/${action}`, { method: "POST" }); onChange(); } catch (e) { alert(e.message); } };
  return (
    <article className="card ops-section rollout-card" aria-label={`Rollout ${r.name}`}>
      <div className="ops-toolbar">
        <div><strong>{r.name}</strong><small className="ops-muted"> · {r.action === "rollback" ? `Reverses rollout #${r.rollback_of}` : r.kind === "app" ? `${ACTION_LABEL[r.action]} ${r.target}` : `Patch ${r.target}`} · started {relative(r.created_at)}{r.rolled_back_by ? ` · rolled back by rollout #${r.rolled_back_by}` : ""}</small></div>
        <span className="ops-head-actions"><Status tone={statusTone(r.status)}>{r.status}</Status>
          {canWrite && r.status === "running" && <button className="ops-button" onClick={() => act("pause")}>Pause</button>}
          {canWrite && ["running", "paused"].includes(r.status) && r.rings[r.current_ring - 1]?.finished && <button className="ops-button" onClick={() => act("promote")}>Promote now</button>}
          {canWrite && r.status === "paused" && <button className="ops-button" onClick={() => act("resume")}>Resume</button>}
          {canWrite && !["completed", "cancelled"].includes(r.status) && <button className="ops-link danger" onClick={async () => { if (await askConfirm("Cancel this rollout? Rings not yet started will not run.")) act("cancel"); }}>Cancel</button>}
          {canWrite && r.can_roll_back && !r.rolled_back_by && <button className="ops-button danger" onClick={async () => { if (await askConfirm(`Roll back "${r.name}"? This stops the rollout and reverses the change on every endpoint where it succeeded: app updates go back to the previous version, installs are removed, and Windows updates are uninstalled. Endpoints where it cannot be reversed automatically are listed in the proof record.`)) act("rollback"); }}>Roll back</button>}
        </span>
      </div>
      {r.note && <p className="ops-note">{r.note}</p>}
      {r.failures?.length > 0 && <ul className="contact-list" aria-label="Why it paused">{r.failures.map((f) => <li key={f.run_id}><strong>{f.hostname}: {f.reason}</strong><small>{f.what_to_do}</small></li>)}</ul>}
      <ol className="ring-list">{r.rings.map((ring, i) => {
        const done = ring.succeeded + ring.failed;
        const state = i + 1 < r.current_ring || r.status === "completed" ? "done" : i + 1 === r.current_ring && r.status !== "draft" ? "active" : "waiting";
        return <li key={i} className={state}>
          <span className="ring-name">Ring {i + 1}<small>{ring.size} endpoint{ring.size === 1 ? "" : "s"}</small></span>
          <span className="ring-bar" aria-label={`Ring ${i + 1}: ${ring.succeeded} succeeded, ${ring.failed} failed of ${ring.size}`}>
            <i className="ok" style={{ width: `${(ring.succeeded / Math.max(1, ring.size)) * 100}%` }} />
            <i className="bad" style={{ width: `${(ring.failed / Math.max(1, ring.size)) * 100}%` }} /></span>
          <small>{state === "waiting" ? "Not started" : `${done}/${ring.size} finished${ring.failed ? ` · ${ring.failed} failed (${ring.failure_rate}%)` : ""}${ring.skipped ? ` · ${ring.skipped} skipped` : ""}`}</small>
        </li>;
      })}</ol>
      {r.status === "running" && r.soak_ends_at && <small className="ops-muted">Next ring can start {relative(r.soak_ends_at)} if this ring stays under {r.failure_threshold}% failures.</small>}
    </article>
  );
}

export function SoftwarePage({ api, devices, canWrite }) {
  const [apps, setApps] = useState([]);
  const [rollouts, setRollouts] = useState([]);
  const [patches, setPatches] = useState([]);
  const [form, setForm] = useState(null);
  const [category, setCategory] = useState("all");
  const [search, setSearch] = useState("");
  const [error, setError] = useState("");
  async function load() {
    try {
      const [c, r] = await Promise.all([api("/v1/software/catalog"), api("/v1/software/rollouts")]);
      setApps(c.apps); setRollouts(r);
      const orgId = devices[0]?.org_id;
      if (orgId) setPatches(await api(`/v1/patches?org_id=${orgId}`).catch(() => []));
    } catch (e) { setError(e.message); }
  }
  useEffect(() => { load(); const t = setInterval(load, 20000); return () => clearInterval(t); }, [devices.length]);
  const categories = [...new Set(apps.map((a) => a.category))].sort();
  const shown = apps.filter((a) => (category === "all" || a.category === category)
    && (!search.trim() || `${a.name} ${a.vendor}`.toLowerCase().includes(search.trim().toLowerCase())));
  const active = rollouts.filter((r) => ["running", "paused"].includes(r.status)).length;
  const behind = apps.reduce((n, a) => n + a.behind_count, 0);

  return (
    <div className="ops-page">
      <PageHead eyebrow="Software" title="Apps and staged rollouts" description="Install, update and remove common business apps on Windows, macOS and Linux, and send any change out in rings so a bad update stops at the pilot group.">
        {canWrite && <button className="ops-button" onClick={() => setForm({ kind: "patch", title: "" })}>Roll out a patch</button>}
      </PageHead>
      {error && <p role="alert">{error}</p>}
      <Metrics items={[["Apps in the catalogue", apps.length, "winget, Homebrew and apt"], ["Apps found on endpoints", apps.filter((a) => a.installed_count).length, "From agent inventory"],
        ["Out-of-date installs", behind, "Behind the newest version in your fleet"], ["Active rollouts", active, active ? "See below" : "None running"]]} />
      {form && <RolloutForm api={api} devices={devices} patches={patches} preset={form} onCancel={() => setForm(null)} onDone={() => { setForm(null); load(); }} />}
      {rollouts.length > 0 && <section aria-label="Rollouts"><h2 className="ops-section-title">Rollouts</h2>
        <div className="rollout-list">{rollouts.slice(0, 10).map((r) => <RolloutCard key={r.id} api={api} r={r} canWrite={canWrite} onChange={load} />)}</div></section>}
      <div className="ops-toolbar">
        <div className="segmented" role="group" aria-label="App category">{["all", ...categories].map((c) => <button key={c} aria-pressed={category === c} onClick={() => setCategory(c)}>{c === "all" ? "All" : c}</button>)}</div>
        <input aria-label="Search apps" placeholder="Search apps" value={search} onChange={(e) => setSearch(e.target.value)} />
      </div>
      {shown.length ? <DataTable columns={["App", "Platforms", "Installed on", "Out of date", ""]}>
        {shown.map((a) => <tr key={a.key}>
          <td><strong>{a.name}</strong><small>{a.vendor} · {a.category}</small></td>
          <td><small>{a.platforms.join(", ")}</small></td>
          <td>{a.installed_count ? <span title={a.installed.map((i) => `${i.hostname} ${i.version}`).join("\n")}>{a.installed_count} endpoint{a.installed_count === 1 ? "" : "s"}{a.newest_version && <small>newest {a.newest_version}</small>}</span> : <span className="ops-muted">Not installed</span>}</td>
          <td>{a.behind_count ? <Status tone="warn">{a.behind_count} behind</Status> : a.installed_count ? <Status tone="good">current</Status> : "—"}</td>
          <td className="row-actions">{canWrite && <>
            <button className="ops-link" onClick={() => setForm({ kind: "app", app_key: a.key, action: a.installed_count ? "update" : "install", title: a.name })}>{a.installed_count ? "Roll out update" : "Roll out install"}</button>
            {a.installed_count > 0 && <button className="ops-link danger" onClick={() => setForm({ kind: "app", app_key: a.key, action: "uninstall", title: a.name, device_ids: a.installed.map((i) => i.device_id) })}>Remove</button>}
          </>}</td>
        </tr>)}
      </DataTable> : <Empty title="No apps match">Change the category or search.</Empty>}
      <p className="ops-muted">Installed versions come from each agent's software inventory (collected hourly). "Out of date" compares against the newest version found across your endpoints.</p>
    </div>
  );
}
