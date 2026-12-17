import { askConfirm } from "./ConfirmDialog.jsx";
import React, { useEffect, useState } from "react";
import PatchConfirmDialog from "./PatchConfirmDialog";
import { needsFollowUp, patchOutcome } from "./patchStatus";
import { DataTable, Empty, Metrics, Status } from "./Operations";
import { DEVICE_TYPES, LIVE_RUN_STATUSES as LIVE, SHELLS } from "./shared";

const DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const SEVERITIES = ["critical", "important", "moderate", "low"];
const pad = (h) => `${String(h).padStart(2, "0")}:00`;
const sevTone = (s) => (s === "critical" ? "bad" : s === "important" ? "warn" : "neutral");
const approvalTone = { approved: "good", rejected: "bad", deferred: "warn", unreviewed: "neutral" };

function windowLabel(p) {
  const days = p.window_days.length === 7 ? "Every day" : p.window_days.map((d) => DAYS[d]).join(", ");
  return p.window_start_hour === p.window_end_hour ? `${days}, all day (UTC)` : `${days}, ${pad(p.window_start_hour)}–${pad(p.window_end_hour)} UTC`;
}

const BLANK_POLICY = { name: "", enabled: true, auto_approve: ["critical", "important"], categories: [], device_types: [], customer_id: "", window_days: [0, 1, 2, 3, 4], window_start_hour: 22, window_end_hour: 4, defer_days: 0, reboot: "if_required" };

function toggle(list, value) {
  return list.includes(value) ? list.filter((v) => v !== value) : [...list, value];
}

function PolicyEditor({ initial, customers, onSave, onCancel }) {
  const [p, setP] = useState(initial);
  return (
    <form className="card policy-editor" onSubmit={(e) => { e.preventDefault(); onSave({ ...p, customer_id: p.customer_id ? Number(p.customer_id) : null, window_start_hour: Number(p.window_start_hour), window_end_hour: Number(p.window_end_hour), defer_days: Number(p.defer_days) }); }}>
      <div className="ops-toolbar"><h2>{initial.id ? "Edit patch policy" : "New patch policy"}</h2><label className="switch-label"><input type="checkbox" checked={p.enabled} onChange={(e) => setP({ ...p, enabled: e.target.checked })} /> Enabled</label></div>
      <label>Policy name<input required minLength={2} maxLength={255} value={p.name} onChange={(e) => setP({ ...p, name: e.target.value })} placeholder="e.g. Workstations — weeknights" /></label>
      <fieldset><legend>Approve automatically</legend><div className="chip-row">{SEVERITIES.map((s) => <button type="button" key={s} className={`chip-toggle ${p.auto_approve.includes(s) ? "on" : ""}`} aria-pressed={p.auto_approve.includes(s)} onClick={() => setP({ ...p, auto_approve: toggle(p.auto_approve, s) })}>{s}</button>)}</div><small>Other severities wait for a manual approval.</small></fieldset>
      <fieldset><legend>Device types</legend><div className="chip-row">{DEVICE_TYPES.map((t) => <button type="button" key={t} className={`chip-toggle ${p.device_types.includes(t) ? "on" : ""}`} aria-pressed={p.device_types.includes(t)} onClick={() => setP({ ...p, device_types: toggle(p.device_types, t) })}>{t.replace("_", " ")}</button>)}</div><small>{p.device_types.length ? "Only the selected types." : "All device types."}</small></fieldset>
      <label>Customer<select value={p.customer_id || ""} onChange={(e) => setP({ ...p, customer_id: e.target.value })}><option value="">All customers</option>{customers.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
      <fieldset><legend>Maintenance window (UTC)</legend><div className="chip-row">{DAYS.map((d, i) => <button type="button" key={d} className={`chip-toggle ${p.window_days.includes(i) ? "on" : ""}`} aria-pressed={p.window_days.includes(i)} onClick={() => setP({ ...p, window_days: toggle(p.window_days, i).sort() })}>{d}</button>)}</div>
        <div className="inline-fields"><label>From<select value={p.window_start_hour} onChange={(e) => setP({ ...p, window_start_hour: e.target.value })}>{Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{pad(h)}</option>)}</select></label><label>Until<select value={p.window_end_hour} onChange={(e) => setP({ ...p, window_end_hour: e.target.value })}>{Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{pad(h)}</option>)}</select></label></div>
        <small>{Number(p.window_start_hour) === Number(p.window_end_hour) ? "Same start and end means the whole day." : Number(p.window_start_hour) > Number(p.window_end_hour) ? "Runs overnight into the next day." : ""}</small></fieldset>
      <div className="inline-fields"><label>Wait before auto-approving<select value={p.defer_days} onChange={(e) => setP({ ...p, defer_days: e.target.value })}>{[0, 1, 3, 7, 14, 30].map((d) => <option key={d} value={d}>{d ? `${d} day${d > 1 ? "s" : ""}` : "No delay"}</option>)}</select></label>
        <label>Reboot<select value={p.reboot} onChange={(e) => setP({ ...p, reboot: e.target.value })}><option value="if_required">Only if the OS requires it</option><option value="always">Always, 5 minutes after patching</option><option value="never">Never</option></select></label></div>
      <div className="ops-head-actions"><button className="ops-button primary" type="submit" disabled={!p.window_days.length}>Save policy</button><button className="ops-button" type="button" onClick={onCancel}>Cancel</button></div>
    </form>
  );
}

export function PatchCenter({ api, devices, customers, canWrite, patches, onChanged }) {
  const [compliance, setCompliance] = useState(null);
  const [policies, setPolicies] = useState([]);
  const [editing, setEditing] = useState(null);
  const [preview, setPreview] = useState(null);
  const [selected, setSelected] = useState(() => new Set());
  const [filter, setFilter] = useState("open");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [confirmAction, setConfirmAction] = useState(null);
  const [success, setSuccess] = useState([]);
  const [insights, setInsights] = useState(null);
  useEffect(() => { api("/v1/patching/insights").then(setInsights).catch(() => {}); }, [patches]);
  useEffect(() => { api("/v1/patching/success").then((r) => setSuccess(Array.isArray(r) ? r : [])).catch(() => {}); }, [patches]);

  async function load() {
    try {
      const [c, p] = await Promise.all([api("/v1/patching/compliance"), api("/v1/patching/policies")]);
      setCompliance(c); setPolicies(p);
    } catch (e) { setError(e.message); }
  }
  useEffect(() => { load(); }, [patches]);
  async function act(fn, message) {
    setError(""); setNotice("");
    try { const r = await fn(); if (message) setNotice(typeof message === "function" ? message(r) : message); await load(); onChanged(); } catch (e) { setError(e.message); }
  }
  const host = (id) => devices.find((d) => d.id === id)?.hostname || `#${id}`;
  const shown = patches.filter((p) => filter === "all" || (filter === "open" ? ["pending", "failed", "deploying"].includes(p.status) || needsFollowUp(p) : filter === "approval" ? p.approval === "unreviewed" && ["pending", "failed"].includes(p.status) : p.severity === "critical" && p.status !== "installed"));
  const rate = compliance?.compliance_rate;
  const activeScans = compliance?.devices.filter((d) => ["running", "queued"].includes(d.scan_state)) || [];
  const previousScans = compliance?.devices.filter((d) => d.scan_reason === "previous_endpoint_state") || [];
  async function runConfirmedAction() {
    if (!confirmAction) return;
    if (confirmAction.kind === "deploy") {
      const p = confirmAction.patch;
      await act(() => api(`/v1/patches/${p.id}/deploy`, { method: "POST", body: "{}" }), (r) => `Deployment queued as run #${r.run_id}. Status changes when the agent reports back.`);
      return;
    }
    const { kind, patches: targetPatches } = confirmAction;
    const ids = targetPatches.map((p) => p.id);
    const verb = kind === "approve" ? "approved" : kind === "defer" ? "deferred" : "rejected";
    await act(() => api("/v1/patching/approvals", { method: "POST", body: JSON.stringify({ patch_ids: ids, decision: kind }) }), `${ids.length} patch${ids.length === 1 ? "" : "es"} ${verb}.`);
    setSelected(new Set());
  }

  return (
    <div className="ops-section-stack">
      <section className="card ops-report-card" aria-label="Patch success by client">
        <h2>Patch success by client</h2>
        <p>Installed against failed, over all recorded patches.</p>
        {success.length ? <table className="ops-table"><thead><tr><th>Client</th><th>Installed</th><th>Failed</th><th>Waiting</th><th>Success</th></tr></thead>
          <tbody>{success.map((r) => <tr key={r.customer}><td>{r.customer}</td><td>{r.installed}</td><td>{r.failed}</td><td>{r.pending}</td><td>{r.success_percent == null ? "No data" : `${r.success_percent}%`}</td></tr>)}</tbody></table> : <p className="ops-muted">No data yet. Rates appear after patches are found and installed on your endpoints.</p>}
      </section>
      {insights && <>
        <section className="card ops-report-card" aria-label="Why installs failed">
          <h2>Why installs failed</h2>
          <p>{insights.failures.failed ? `${insights.failures.failed} of ${insights.failures.runs} patch jobs failed in the last ${insights.failures.days} days.` : insights.failures.runs ? `No failures in ${insights.failures.runs} patch jobs over the last ${insights.failures.days} days.` : "No patch jobs have finished yet."}</p>
          {insights.failures.reasons.length > 0 && <table className="ops-table"><thead><tr><th>Reason</th><th>Times</th><th>Endpoints</th><th>What to do</th></tr></thead>
            <tbody>{insights.failures.reasons.map((f) => <tr key={f.code}><td><strong>{f.reason}</strong></td><td>{f.count}</td><td>{f.endpoints.join(", ")}</td><td><small>{f.what_to_do}</small></td></tr>)}</tbody></table>}
        </section>
        <section className="card ops-report-card" aria-label="Agent check-ins">
          <h2>Agent check-ins</h2>
          <p>{insights.agents.installed ? `${insights.agents.checked_in_24h} of ${insights.agents.installed} agents checked in during the last 24 hours. Versions: ${insights.agents.versions.map((v) => `${v.version} (${v.count})`).join(", ")}.` : "No agents installed yet."}</p>
          {insights.agents.silent.length > 0 && <p className="ops-note">Not heard from in over a day: {insights.agents.silent.map((d) => d.hostname).join(", ")}. Patches cannot reach these until they check in.</p>}
        </section>
        {insights.catalog.length > 0 && <details className="card ops-report-card">
          <summary>Results by update ({insights.catalog.length})</summary>
          <table className="ops-table"><thead><tr><th>Update</th><th>Installed</th><th>Failed</th><th>Waiting</th><th>Success</th></tr></thead>
            <tbody>{insights.catalog.map((u) => <tr key={u.name}><td>{u.name}</td><td>{u.installed}</td><td>{u.failed}</td><td>{u.waiting}</td><td>{u.success_percent == null ? "Not tried yet" : `${u.success_percent}%`}</td></tr>)}</tbody></table>
        </details>}
      </>}
      {error && <p role="alert">{error}</p>}{notice && <p className="ops-note" role="status">{notice}</p>}
      {activeScans.length > 0 && <p className="ops-note" role="status">{activeScans.map((d) => `${d.hostname} · scan #${d.scan_run_id} ${d.scan_state}`).join(". ")}. Results refresh automatically.</p>}
      {previousScans.length > 0 && <p className="ops-note">Fresh scan required after a boot or enrollment change for {previousScans.map((d) => d.hostname).join(", ")}. Previous findings and installation records are shown for reference.</p>}
      {compliance?.devices.some((d) => d.scan_state === "partial") && <p className="ops-note">Partial patch inventory: {compliance.devices.filter((d) => d.scan_state === "partial").map((d) => d.hostname).join(", ")}. Available updates are listed, but a failed repository refresh prevents verified compliance. Review Scripts → Run history for the repository errors.</p>}
      {compliance && <Metrics items={[
        ["Patch compliance", rate == null ? "Not assessed" : `${Math.round(rate * 100)}%`, `${compliance.compliant_devices} of ${compliance.total_devices} verified clear · ${compliance.unassessed_devices || 0} need a fresh scan`],
        ["Critical outstanding", compliance.critical_patches, `${compliance.pending_patches} patches pending in total`],
        ["Awaiting approval", compliance.awaiting_approval, "Not covered by an auto-approve rule"],
        ["Reboot required", compliance.reboot_required, `${compliance.failed_patches} failed installs to review`],
      ]} />}

      <section className="card ops-report-card">
        <div className="ops-toolbar"><div><h2>Patch policies</h2><p>Approve by severity, deploy inside a maintenance window, and handle reboots automatically. Policies run every few minutes while their window is open.</p></div>{canWrite && !editing && <button className="ops-button primary" onClick={() => setEditing(BLANK_POLICY)}>New policy</button>}</div>
        {editing && <PolicyEditor initial={editing} customers={customers} onCancel={() => setEditing(null)} onSave={(body) => act(async () => { await api(editing.id ? `/v1/patching/policies/${editing.id}` : "/v1/patching/policies", { method: editing.id ? "PUT" : "POST", body: JSON.stringify(body) }); setEditing(null); }, "Policy saved.")} />}
        {policies.length ? <div className="policy-list">{policies.map((p) => <div key={p.id} className="policy-row">
          <div><strong>{p.name}</strong><small>{windowLabel(p)} · auto-approves {p.auto_approve.length ? p.auto_approve.join(", ") : "nothing"} · reboot {p.reboot.replace("_", " ")}{p.device_types.length ? ` · ${p.device_types.join(", ")}` : ""}{p.customer_id ? ` · ${customers.find((c) => c.id === p.customer_id)?.name || "customer"}` : ""}</small></div>
          <Status tone={!p.enabled ? "neutral" : p.window_open ? "good" : "neutral"}>{!p.enabled ? "Disabled" : p.window_open ? "Window open" : p.next_window ? `Next ${new Date(p.next_window).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" })}` : "No window"}</Status>
          <span className="ops-head-actions">
            <button className="ops-button" onClick={() => act(async () => setPreview(await api(`/v1/patching/policies/${p.id}/preview`)))}>Preview</button>
            {canWrite && <><button className="ops-button" onClick={() => setEditing({ ...p, customer_id: p.customer_id || "" })}>Edit</button>
              <button className="ops-button primary" onClick={async () => { if (await askConfirm(`Deploy "${p.name}" now, outside its maintenance window?`)) act(() => api(`/v1/patching/policies/${p.id}/run`, { method: "POST", body: JSON.stringify({ force: true }) }), (r) => r.ran ? `Queued ${r.runs.length} deployment${r.runs.length === 1 ? "" : "s"} covering ${r.runs.reduce((n, x) => n + x.patch_ids.length, 0)} patches.${r.skipped?.length ? ` Skipped ${r.skipped.length} with no exact package id or KB number; rescan those endpoints.` : ""}` : r.reason); }}>Run now</button></>}
          </span>
        </div>)}</div> : !editing && <Empty title="No patch policies yet">Create a policy to approve and deploy patches automatically inside a maintenance window. Until then, patches deploy only when you approve and run them.</Empty>}
        {preview && <div className="ops-note"><strong>{preview.name}: {preview.patch_count} patch{preview.patch_count === 1 ? "" : "es"} on {preview.devices.length} endpoint{preview.devices.length === 1 ? "" : "s"} would deploy {preview.window_open ? "now" : "in the next window"}.</strong>{preview.devices.map((d) => <p key={d.device_id}>{d.hostname}: {d.patches.map((x) => x.name).join(", ")}</p>)}<button className="ops-link" onClick={() => setPreview(null)}>Close preview</button></div>}
      </section>

      <div className="ops-toolbar">
        <div className="segmented" role="group" aria-label="Patch filter">{[["open", "Outstanding"], ["approval", "Awaiting approval"], ["critical", "Critical"], ["all", "All"]].map(([k, l]) => <button key={k} aria-pressed={filter === k} onClick={() => { setFilter(k); setSelected(new Set()); }}>{l}</button>)}</div>
        {canWrite && selected.size > 0 && <span className="ops-head-actions"><strong className="text-sm">{selected.size} selected</strong>{[["approve", "Approve"], ["defer", "Defer"], ["reject", "Reject"]].map(([d, l]) => <button key={d} className={`ops-button ${d === "approve" ? "primary" : ""}`} onClick={() => setConfirmAction({ kind: d, patches: shown.filter((p) => selected.has(p.id)) })}>{l}</button>)}</span>}
      </div>
      {shown.length ? <DataTable columns={[canWrite ? <input key="all" type="checkbox" aria-label="Select all matching patches" checked={shown.length > 0 && shown.every((p) => selected.has(p.id))} onChange={(e) => setSelected(e.target.checked ? new Set(shown.map((p) => p.id)) : new Set())} /> : "", "Patch", "Endpoint", "Severity", "Approval", "Status", ""]}>
        {shown.map((p) => <tr key={p.id} className={selected.has(p.id) ? "row-selected" : ""}>
          <td>{canWrite && <input type="checkbox" aria-label={`Select ${p.name}`} checked={selected.has(p.id)} onChange={(e) => { const n = new Set(selected); e.target.checked ? n.add(p.id) : n.delete(p.id); setSelected(n); }} />}</td>
          <td><strong>#{p.id} · {p.name}</strong><small>{p.category.replace("_", " ")}{p.available_version ? ` · ${p.current_version || "?"} → ${p.available_version}` : ""}</small></td>
          <td>{host(p.device_id)}</td>
          <td><Status tone={sevTone(p.severity)}>{p.severity}</Status></td>
          <td><Status tone={approvalTone[p.approval] || "neutral"}>{p.approval}</Status></td>
          <td><Status tone={patchOutcome(p).tone}>{patchOutcome(p).label}</Status></td>
          <td>{canWrite && ["pending", "failed"].includes(p.status) && p.approval !== "rejected" && (
            p.approval === "approved"
              ? <button className="ops-link" onClick={() => setConfirmAction({ kind: "deploy", patch: p })}>Deploy now</button>
              : <button className="ops-link" onClick={() => setConfirmAction({ kind: "approve", patches: [p] })}>Approve</button>
          )}</td>
        </tr>)}
      </DataTable> : <Empty title={patches.length ? "Nothing in this view" : "No patches reported yet"}>{patches.length ? "Try another filter." : "Run a patch scan from a device's Patches tab, or register patches below."}</Empty>}
      {confirmAction && <PatchConfirmDialog
        action={confirmAction.kind}
        patches={confirmAction.kind === "deploy" ? [confirmAction.patch] : confirmAction.patches}
        devices={devices}
        onConfirm={runConfirmedAction}
        onClose={() => setConfirmAction(null)}
      />}
    </div>
  );
}

export function ThresholdsPanel({ api, canWrite }) {
  const [rows, setRows] = useState([]);
  const [form, setForm] = useState({ metric: "cpu", limit: 90, samples: 3, severity: "warning", device_type: "" });
  const [error, setError] = useState("");
  async function load() { try { setRows(await api("/v1/thresholds")); } catch (e) { setError(e.message); } }
  useEffect(() => { load(); }, []);
  async function act(fn) { setError(""); try { await fn(); await load(); } catch (e) { setError(e.message); } }
  const label = { cpu: "CPU", mem: "Memory", disk: "Disk" };
  return (
    <section className="card ops-report-card" aria-label="Alert thresholds">
      <div className="ops-toolbar"><div><h2>Alert thresholds</h2><p>Every agent heartbeat is checked against these limits. Alerts open after the limit is held for the set number of samples and resolve themselves when the value recovers.</p></div>
        {canWrite && !rows.length && <button className="ops-button primary" onClick={() => act(() => api("/v1/thresholds/recommended", { method: "POST" }))}>Apply recommended</button>}</div>
      {error && <p role="alert">{error}</p>}
      {rows.length ? <div className="policy-list">{rows.map((t) => <div key={t.id} className="policy-row">
        <div><strong>{label[t.metric]} ≥ {t.limit}%</strong><small>for {t.samples} consecutive sample{t.samples > 1 ? "s" : ""} · {t.device_type ? t.device_type.replace("_", " ") + "s" : "all device types"}</small></div>
        <Status tone={t.severity === "critical" ? "bad" : t.severity === "warning" ? "warn" : "neutral"}>{t.severity}</Status>
        {canWrite ? <span className="ops-head-actions"><label className="switch-label"><input type="checkbox" checked={t.enabled} onChange={(e) => act(() => api(`/v1/thresholds/${t.id}`, { method: "PUT", body: JSON.stringify({ ...t, enabled: e.target.checked }) }))} /> On</label><button className="ops-link" onClick={() => act(() => api(`/v1/thresholds/${t.id}`, { method: "DELETE" }))}>Remove</button></span> : <span />}
      </div>)}</div> : <p className="ops-muted">No thresholds yet, so heartbeats never raise metric alerts.</p>}
      {canWrite && <form className="inline-fields threshold-form" onSubmit={(e) => { e.preventDefault(); act(() => api("/v1/thresholds", { method: "POST", body: JSON.stringify({ ...form, limit: Number(form.limit), samples: Number(form.samples) }) })); }}>
        <label>Metric<select value={form.metric} onChange={(e) => setForm({ ...form, metric: e.target.value })}><option value="cpu">CPU</option><option value="mem">Memory</option><option value="disk">Disk</option></select></label>
        <label>Limit (%)<input type="number" min={1} max={100} value={form.limit} onChange={(e) => setForm({ ...form, limit: e.target.value })} /></label>
        <label>Samples<input type="number" min={1} max={20} value={form.samples} onChange={(e) => setForm({ ...form, samples: e.target.value })} /></label>
        <label>Severity<select value={form.severity} onChange={(e) => setForm({ ...form, severity: e.target.value })}><option>info</option><option>warning</option><option>critical</option></select></label>
        <label>Applies to<select value={form.device_type} onChange={(e) => setForm({ ...form, device_type: e.target.value })}><option value="">All types</option>{DEVICE_TYPES.map((t) => <option key={t} value={t}>{t.replace("_", " ")}</option>)}</select></label>
        <button className="ops-button" type="submit">Add threshold</button>
      </form>}
    </section>
  );
}

export function AgentInstall({ apiBase, device }) {
  const consoleApi = apiBase || window.location.origin;
  const [agentUrl, setAgentUrl] = useState("");
  const api = agentUrl || consoleApi;  // remote machines use the server's public agent address when one is set
  const [key, setKey] = useState("");
  const [keyError, setKeyError] = useState("");
  useEffect(() => {
    fetch(`${consoleApi}/v1/agent/server-key`).then((r) => r.json()).then((j) => { setKey(j.public_key); setAgentUrl(j.agent_url || ""); })
      .catch(() => setKeyError("Could not read the server signing key; the agent will pin it on first contact instead."));
  }, [consoleApi]);
  const [os, setOs] = useState(/windows/i.test(device.os || "") ? "windows" : /mac/i.test(device.os || "") ? "macos" : "linux");
  const enroll = `enroll --api ${api} --device-id ${device.id} --token ${device.device_secret}${key ? ` --server-key ${key}` : ""}`;
  const deps = "httpx psutil websockets cryptography";
  // One-line installers: they ask for admin rights, check connectivity, set up a private Python for the agent,
  // enroll, start the background service and confirm it reports (public/install.ps1 and public/install.sh).
  void enroll; void deps;
  const posix = `curl -fsSL ${api}/install.sh | sudo --preserve-env=HTTP_PROXY,HTTPS_PROXY,ALL_PROXY,NO_PROXY,http_proxy,https_proxy,all_proxy,no_proxy sh -s -- --server ${api} --device-id ${device.id} --token ${device.device_secret}${key ? ` --server-key ${key}` : ""}`;
  const windows = `& ([scriptblock]::Create((irm ${api}/install.ps1))) -Server ${api} -DeviceId ${device.id} -Token ${device.device_secret}${key ? ` -ServerKey ${key}` : ""}`;
  const commands = { linux: posix, macos: posix, windows };
  const [copied, setCopied] = useState(false);
  return (
    <div className="agent-install">
      <div className="segmented" role="group" aria-label="Operating system">{[["windows", "Windows (PowerShell)"], ["linux", "Linux"], ["macos", "macOS"]].map(([k, l]) => <button key={k} type="button" aria-pressed={os === k} onClick={() => { setOs(k); setCopied(false); }}>{l}</button>)}</div>
      <pre aria-label="Install command">{commands[os]}</pre>
      <div className="ops-head-actions"><button className="ops-button primary" type="button" onClick={() => { navigator.clipboard?.writeText(commands[os]); setCopied(true); }}>{copied ? "Copied" : "Copy command"}</button>{os === "windows" && <button className="ops-button" type="button" onClick={() => {
        // A double-click version of the same command. It holds the one-time secret, so it removes itself once it has run.
        const file = ["@echo off", "title ProofOS setup", `powershell -NoProfile -ExecutionPolicy Bypass -Command "${windows}"`, "pause", `(goto) 2>nul & del "%~f0"`, ""].join("\r\n");
        const url = URL.createObjectURL(new Blob([file], { type: "application/octet-stream" }));
        const a = document.createElement("a"); a.href = url; a.download = `ProofOS-setup-${String(device.hostname || "computer").replace(/[^A-Za-z0-9_-]+/g, "-")}.cmd`; a.click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      }}>Download setup file</button>}<span className="ops-muted">Paste into PowerShell (Windows) or a terminal (Linux, macOS). It asks for administrator rights, checks it can reach ProofOS, installs everything the agent needs (its own private Python, nothing shared), starts it as a background service and confirms it reports. It runs only jobs signed by this server's key{key ? " (pinned in the command)" : ""}. The secret is shown once.</span></div>
      {keyError && <p className="ops-muted">{keyError}</p>}
    </div>
  );
}

export function CommandConsole({ api, device, canWrite }) {
  const windows = /windows/i.test(device.os || "");
  const [body, setBody] = useState("");
  const [shell, setShell] = useState(windows ? "powershell" : "");
  const [runs, setRuns] = useState([]);
  const [error, setError] = useState("");
  const active = runs.filter((r) => LIVE.has(r.status)).map((r) => r.id).join(",");
  useEffect(() => {
    if (!active) return undefined;
    const timer = setInterval(async () => {
      const ids = active.split(",").map(Number);
      const fresh = (await Promise.all(ids.map((id) => api(`/v1/scripts/runs/${id}`).catch(() => null)))).filter(Boolean);
      setRuns((prev) => prev.map((r) => { const f = fresh.find((x) => x.id === r.id); return f ? { ...r, ...f } : r; }));
    }, 700);
    return () => clearInterval(timer);
  }, [active]);

  async function submit(e) {
    e.preventDefault();
    if (!body.trim()) return;
    setError("");
    try {
      const text = shell ? `#proofos:shell=${shell}\n${body}` : body;
      const queued = await api(`/v1/devices/${device.id}/command`, { method: "POST", body: JSON.stringify({ body: text, description: "console" }) });
      if (!queued.run_id) { setError(queued.detail || "The command needs approval before it can run; see Admin → Approvals."); return; }
      setRuns((prev) => [{ id: queued.run_id, command: body, shell: shell || "default", status: "pending", output: "", exit_code: null }, ...prev].slice(0, 8));
      setBody("");
    } catch (err) { setError(err.message); }
  }

  async function cancel(id) {
    try {
      const j = await api(`/v1/scripts/runs/${id}/cancel`, { method: "POST" });
      setRuns((prev) => prev.map((x) => (x.id === id ? { ...x, status: j.status } : x)));
    } catch (err) { setError(err.message); }
  }

  const tone = (r) => (r.status === "completed" ? (r.exit_code === 0 ? "good" : "bad") : ["cancelled", "expired"].includes(r.status) ? "warn" : "neutral");
  const label = (r) => (r.status === "pending" ? "waiting for agent" : r.status === "completed" ? `exit ${r.exit_code}` : r.status);
  return (
    <section className="command-console" aria-label="Command console">
      <form onSubmit={submit} className="command-input">
        <label className="sr-only" htmlFor={`shell-${device.id}`}>Interpreter</label>
        <select id={`shell-${device.id}`} value={shell} onChange={(e) => setShell(e.target.value)}>{SHELLS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
        <textarea aria-label="Command" rows={body.includes("\n") ? 4 : 1} placeholder={windows ? "Get-Service | Where Status -eq Running" : "df -h"} value={body}
          onChange={(e) => setBody(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) submit(e); }} />
        <button className="ops-button primary" type="submit" disabled={!canWrite || !body.trim()}>Run</button>
      </form>
      <p className="ops-muted">Enter runs, Shift+Enter adds a line. Jobs are signed by the server and verified by the agent before they run; output streams live and every run is proof-logged.</p>
      {error && <p role="alert">{error}</p>}
      {runs.map((r) => (
        <article key={r.id} className="command-run" aria-label={`Run ${r.id}`}>
          <header>
            <code>{r.shell !== "default" ? `${r.shell}> ` : "$ "}{r.command.split("\n")[0]}{r.command.includes("\n") ? " …" : ""}</code>
            <span className="command-meta">
              <Status tone={tone(r)}>{label(r)}</Status>
              {r.started_at && r.completed_at && <small>{((new Date(r.completed_at) - new Date(r.started_at)) / 1000).toFixed(1)}s</small>}
              {canWrite && ["pending", "running"].includes(r.status) && <button className="ops-link" onClick={() => cancel(r.id)}>Cancel</button>}
            </span>
          </header>
          <pre aria-live="polite">{r.output || (r.status === "pending" ? "Queued. A connected agent is notified instantly." : "")}</pre>
        </article>
      ))}
    </section>
  );
}

export function NetworkDiscovery({ api, devices, canWrite, onRegister }) {
  const [data, setData] = useState(null);
  const [scanner, setScanner] = useState("");
  const [cidr, setCidr] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  async function load() { try { setData(await api("/v1/fleet/discovered")); } catch (e) { setError(e.message); } }
  useEffect(() => { load(); }, []);
  const agents = devices.filter((d) => d.agent_version);
  return (
    <section className="card ops-report-card" aria-label="Network discovery">
      <div className="ops-toolbar"><div><h2>Network discovery</h2><p>An agent reports the devices it can see on its local network, or actively sweeps a subnet for common ports. Anything without a matching managed endpoint is listed as unmanaged.</p></div>
        <span className="ops-head-actions">{canWrite && <><select aria-label="Agent to scan from" value={scanner} onChange={(e) => setScanner(e.target.value)}><option value="">Scan from…</option>{(agents.length ? agents : devices).map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}</select>
          <input aria-label="Subnet to sweep" placeholder="Subnet, e.g. 192.168.1.0/24 (optional)" value={cidr} onChange={(e) => setCidr(e.target.value)} title="Leave blank to read the agent's neighbour table. A private subnet of up to 1,024 addresses is actively swept for common ports." />
          <button className="ops-button primary" disabled={!scanner} onClick={async () => { setError(""); try { const r = await api("/v1/fleet/discover", { method: "POST", body: JSON.stringify({ device_id: Number(scanner), ...(cidr.trim() ? { cidr: cidr.trim() } : {}) }) }); setNotice(`${cidr.trim() ? `Sweep of ${cidr.trim()}` : "Discovery"} queued as run #${r.run_id}. Results appear when the agent reports back.`); } catch (e) { setError(e.message); } }}>Scan network</button></>}
          <button className="ops-button" onClick={load}>Refresh</button></span></div>
      {error && <p role="alert">{error}</p>}{notice && <p className="ops-note" role="status">{notice}</p>}
      {data && data.devices.length ? <>
        <p className="ops-muted">{data.unmanaged} unmanaged of {data.devices.length} devices seen by {data.scans} agent{data.scans === 1 ? "" : "s"}.</p>
        <DataTable columns={["Address", "MAC", "Type and services", "Seen by", "Status", ""]}>{data.devices.map((r) => <tr key={r.ip}><td><strong>{r.ip}</strong>{r.hostname && <small>{r.hostname}</small>}</td><td><code>{r.mac || "—"}</code></td><td>{r.kind && r.kind !== "unknown" ? r.kind : "—"}{r.services?.length > 0 && <small>{r.services.join(", ")}</small>}</td><td>{r.seen_by.join(", ")}</td><td>{r.managed_device_id ? <Status tone="good">Managed · {r.managed_hostname}</Status> : <Status tone="warn">Unmanaged</Status>}</td><td>{!r.managed_device_id && canWrite && <button className="ops-link" onClick={() => onRegister(r)}>Register →</button>}</td></tr>)}</DataTable>
      </> : <p className="ops-muted">No discovery results yet. Choose an endpoint with an agent and scan its network.</p>}
    </section>
  );
}
