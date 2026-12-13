import PasswordInput from "./PasswordInput.jsx";
import { askConfirm } from "./ConfirmDialog.jsx";
import React, { useEffect, useState } from "react";
import { DataTable, Empty, Metrics, PageHead, Status } from "./Operations";
import { relative } from "./shared";

export function size(n, precision) {
  if (n == null) return "—";
  const u = ["B", "KB", "MB", "GB", "TB", "PB"]; let i = 0; let v = Number(n);
  while (Math.abs(v) >= 1024 && i < u.length - 1) { v /= 1024; i += 1; }
  return `${v.toFixed(i === 0 ? 0 : precision ?? (v >= 100 ? 0 : 1))} ${u[i]}`;
}
const TONE = { ok: "good", warning: "warn", critical: "bad", success: "good", failed: "bad", running: "neutral", queued: "neutral", never: "neutral" };

/* ------------------------------------------------------------------ Storage */
export function StoragePage({ api, canWrite }) {
  const [data, setData] = useState(null);
  const [endpointId, setEndpointId] = useState("");
  const [open, setOpen] = useState(null);
  const [error, setError] = useState("");
  const load = () => api("/v1/storage").then(setData).catch((e) => setError(e.message));
  useEffect(() => { load(); const t = setInterval(load, 60000); return () => clearInterval(t); }, []);
  if (!data) return <div className="ops-page"><p className="ops-muted">{error || "Loading storage…"}</p></div>;
  const endpoints = data.endpoint_totals ?? [];
  const endpoint = endpoints.find((entry) => String(entry.device_id) === endpointId);
  const volumes = endpoint ? data.volumes.filter((volume) => volume.device_id === endpoint.device_id) : data.volumes;
  const disks = endpoint ? data.disks.filter((disk) => disk.device_id === endpoint.device_id) : data.disks;
  const t = endpoint ?? data.totals;
  const critical = endpoint ? volumes.filter((volume) => volume.status === "critical").length : t.critical;
  const warnings = endpoint ? volumes.filter((volume) => volume.status === "warning").length : t.warning;
  const failing = endpoint ? disks.filter((disk) => ["unhealthy", "warning"].includes((disk.health || "").toLowerCase())).length : t.failing_disks;
  return (
    <div className="ops-page">
      <PageHead eyebrow="Operations" title="Storage" description={`Track volume capacity and disk health across your endpoints. Monitored volumes alert at ${data.thresholds.warning_percent}% and ${data.thresholds.critical_percent}% full, or when capacity is forecast to run out within ${data.thresholds.forecast_days} days.`} />
      {error && <p role="alert">{error}</p>}
      <div className="ops-toolbar">
        <label className="field"><span>Storage endpoint</span>
          <select className="field-input" value={endpoint ? endpointId : ""} onChange={(event) => { setEndpointId(event.target.value); setOpen(null); }}>
            <option value="">All endpoints</option>
            {endpoints.map((entry) => <option key={entry.device_id} value={entry.device_id}>{entry.hostname}</option>)}
          </select>
        </label>
      </div>
      <Metrics items={[
        ["Capacity", size(t.total_bytes, 1), `${volumes.length} ${volumes.length === 1 ? "volume" : "volumes"} · ${size(t.used_bytes, 1)} used · ${size(t.free_bytes, 1)} free`],
        ["Critical volumes", critical, `${data.thresholds.critical_percent}% full or more`],
        ["Warnings", warnings, "Nearly full or filling fast"],
        ["Failing disks", failing, "Reported by the drive or OS"],
      ]} />
      {volumes.length ? <DataTable columns={["Endpoint", "Device", "Filesystem UUID", "Mountpoints", "Capacity", "Used", "Free", "Growth", "Full in", ""]}>
        {volumes.map((v) => { const key = `${v.device_id}|${v.volume_key}`; return <React.Fragment key={key}>
          <tr>
            <td><strong>{v.hostname}</strong></td>
            <td className="font-mono">{v.device || "Not reported"}<small>{v.filesystem || "—"}{v.read_only && " · Read-only"}</small></td>
            <td>{v.fs_uuid ? <code className="break-all">{v.fs_uuid}</code> : <span className="ops-muted">Not reported</span>}</td>
            <td>{v.mountpoints.join(", ") || "—"}</td>
            <td>{size(v.total_bytes, 1)}</td>
            <td><Status tone={v.monitored ? TONE[v.status] : "neutral"}>{v.used_percent}%</Status><small>{size(v.used_bytes)}</small></td>
            <td>{size(v.free_bytes, 1)}</td>
            <td>{v.growth_bytes_per_day == null ? <span className="ops-muted">{v.monitored ? "learning" : "—"}</span> : `${v.growth_bytes_per_day >= 0 ? "+" : ""}${size(v.growth_bytes_per_day)}/day`}</td>
            <td>{v.days_to_full == null ? "—" : <Status tone={v.days_to_full < data.thresholds.forecast_days ? "warn" : "neutral"}>{v.days_to_full < 1 ? "under a day" : `${Math.round(v.days_to_full)} days`}</Status>}</td>
            <td><button className="ops-link" onClick={() => setOpen(open === key ? null : key)}>{open === key ? "Close" : "Investigate"}</button></td>
          </tr>
          {open === key && <tr><td colSpan={10}><VolumeTools api={api} v={v} canWrite={canWrite} /></td></tr>}
        </React.Fragment>; })}
      </DataTable> : <Empty title="No volumes yet">Volumes appear after an agent sends its hourly inventory.</Empty>}
      {disks.length > 0 && <section className="card ops-section" aria-label="Disk health"><h2 className="ops-section-title">Disk health</h2>
        <DataTable columns={["Endpoint", "Disk", "Size", "Health"]}>{disks.map((d, i) => <tr key={i}><td>{d.hostname}</td><td>{d.model || d.name}<small>{d.media}</small></td>
          <td>{size(d.size_bytes)}</td><td><Status tone={d.health === "healthy" ? "good" : d.health === "unknown" ? "neutral" : "bad"}>{d.health}</Status>{d.detail && <small>{d.detail}</small>}</td></tr>)}</DataTable></section>}
    </div>
  );
}

function VolumeTools({ api, v, canWrite }) {
  const [folders, setFolders] = useState(null);
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");
  const [options, setOptions] = useState([]);
  useEffect(() => { api(`/v1/storage/devices/${v.device_id}/cleanups`).then((r) => setOptions(r.options)).catch(() => setOptions([])); }, [v.device_id]);
  async function poll(runId, onDone) {
    for (let i = 0; i < 120; i += 1) {
      const r = await api(`/v1/storage/runs/${runId}`);
      if (["completed", "failed", "cancelled", "expired"].includes(r.status)) return onDone(r);
      await new Promise((ok) => setTimeout(ok, 3000));
    }
    setNote("The endpoint has not answered yet; check Scripts → run history later.");
  }
  async function measure() {
    setBusy("folders"); setNote(""); setFolders(null);
    try { const { run_id: id } = await api(`/v1/storage/devices/${v.device_id}/largest-folders`, { method: "POST", body: JSON.stringify({ path: v.mountpoint }) }); await poll(id, (r) => setFolders(r.folders)); }
    catch (e) { setNote(e.message); } finally { setBusy(""); }
  }
  async function clean(o) {
    if (!await askConfirm(`Run "${o.label}" on ${v.hostname}? It deletes only what is described and is recorded.`)) return;
    setBusy(o.key); setNote("");
    try { const { run_id: id } = await api(`/v1/storage/devices/${v.device_id}/cleanup`, { method: "POST", body: JSON.stringify({ action: o.key }) }); await poll(id, (r) => setNote(r.freed_bytes != null ? `${o.label}: freed ${size(r.freed_bytes)}.` : `${o.label}: finished (exit ${r.exit_code}).`)); }
    catch (e) { setNote(e.message); } finally { setBusy(""); }
  }
  return (
    <div className="lead-detail">
      <div className="ops-toolbar"><button className="ops-button" disabled={!!busy} onClick={measure}>{busy === "folders" ? "Measuring folders…" : `Largest folders on ${v.mountpoint}`}</button>
        {canWrite && options.map((o) => <button key={o.key} className="ops-link" disabled={!!busy} onClick={() => clean(o)}>{busy === o.key ? "Cleaning…" : `Clean up: ${o.label}`}</button>)}</div>
      {note && <p role="status" className="ops-muted">{note}</p>}
      {folders && (folders.length ? <DataTable columns={["Folder", "Size"]}>{folders.map((f) => <tr key={f.path}><td className="font-mono">{f.path}</td><td>{size(f.bytes)}</td></tr>)}</DataTable> : <p className="ops-muted">No folders measured.</p>)}
    </div>
  );
}

/* ------------------------------------------------------------------ Backups */
const REPO_FIELDS = {
  s3: { label: "S3-compatible (Amazon S3, Wasabi, Backblaze S3, MinIO)", settings: [["endpoint", "Endpoint URL", "https://s3.us-east-1.amazonaws.com"], ["bucket", "Bucket", ""], ["prefix", "Folder in the bucket (optional)", "proofos"], ["region", "Region (optional)", "us-east-1"]], keys: [["access_key_id", "Access key ID"], ["secret_access_key", "Secret access key"]] },
  b2: { label: "Backblaze B2", settings: [["bucket", "Bucket", ""], ["prefix", "Folder (optional)", "proofos"]], keys: [["account_id", "Application key ID"], ["account_key", "Application key"]] },
  azure: { label: "Azure Blob Storage", settings: [["container", "Container", ""], ["prefix", "Folder (optional)", "proofos"]], keys: [["account_name", "Storage account name"], ["account_key", "Account key"]] },
  local: { label: "Folder or NAS share (on the endpoint's network)", settings: [["path", "Path", "\\\\nas01\\backups or D:\\Backups"]], keys: [] },
};

export function BackupsPage({ api, canWrite, devices }) {
  const [data, setData] = useState(null);
  const [panel, setPanel] = useState("");
  const [error, setError] = useState("");
  const [shown, setShown] = useState(null);
  const [restoreTarget, setRestoreTarget] = useState(null);
  const [restoring, setRestoring] = useState(false);
  const load = () => api("/v1/backups").then(setData).catch((e) => setError(e.message));
  useEffect(() => { load(); const t = setInterval(load, 30000); return () => clearInterval(t); }, []);
  if (!data) return <div className="ops-page"><p className="ops-muted">{error || "Loading backups…"}</p></div>;
  const t = data.totals;
  const act = async (path, msg) => { try { await api(path, { method: "POST", body: "{}" }); setError(msg); load(); } catch (e) { setError(e.message); } };
  async function queueRestore(event) {
    event.preventDefault();
    const include = String(new FormData(event.currentTarget).get("include") || "").trim();
    setRestoring(true);
    try {
      const result = await api(`/v1/backups/assignments/${restoreTarget.id}/restore`, {
        method: "POST", body: JSON.stringify({ include: include ? [include] : [] }),
      });
      setError(`Restore #${result.run_id} queued on ${restoreTarget.hostname}.`);
      setRestoreTarget(null);
      load();
    } catch (err) {
      setError(err.message);
    } finally {
      setRestoring(false);
    }
  }
  return (
    <div className="ops-page">
      <PageHead eyebrow="Operations" title="Backups" description="Encrypted, deduplicated backups of endpoints with restic, to storage you choose. ProofOS schedules them, alerts on failures and missed backups, and regularly restores a sample to prove the backups can be read back. Restores go to a new folder, never over the originals.">
        {canWrite && <><button className="ops-button" onClick={() => setPanel(panel === "repo" ? "" : "repo")}>Add storage</button>
          <button className="ops-button primary" disabled={!data.repositories.length} onClick={() => setPanel(panel === "policy" ? "" : "policy")}>New backup policy</button></>}
      </PageHead>
      {error && <p role="status" className="ops-note">{error}</p>}
      {shown && <div className="ops-note" role="alert"><strong>Save this encryption password now; it is shown once.</strong> Without it the backups cannot be read, by you or anyone else.
        <pre className="ops-code">{shown}</pre><button className="ops-button" onClick={() => setShown(null)}>I have saved it</button></div>}
      <Metrics items={[["Endpoints covered", t.endpoints, `${t.protected} protected right now`], ["Failing", t.failing, "Last backup failed"],
        ["Restore tests passed", t.restore_tests_passed, "Data proven readable"], ["Storage locations", data.repositories.length, data.repositories.map((r) => r.name).join(", ") || "none yet"]]} />
      {panel === "repo" && <><RepoForm api={api} onDone={(pw) => { setPanel(""); setShown(pw); load(); }} /><button type="button" className="ops-button" onClick={() => setPanel("")}>Cancel</button></>}
      {panel === "policy" && <PolicyForm api={api} repos={data.repositories} devices={devices} onDone={() => { setPanel(""); load(); }} />}
      {restoreTarget && <form key={restoreTarget.id} className="card ops-section" aria-label="Queue restore" onSubmit={queueRestore}>
        <h2 className="ops-section-title">Restore to {restoreTarget.hostname}</h2>
        <p>ProofOS restores the latest backup into a separate folder and preserves the original files.</p>
        <div className="inline-fields">
          <label>Path to restore (optional)<input name="include" placeholder="Leave blank to restore all paths in this policy" /></label>
          <button type="submit" className="ops-button primary" disabled={restoring}>{restoring ? "Queueing…" : "Queue restore"}</button>
          <button type="button" className="ops-button" disabled={restoring} onClick={() => setRestoreTarget(null)}>Cancel</button>
        </div>
      </form>}
      {data.policies.length ? data.policies.map((p) => <section key={p.id} className="card ops-section" aria-label={`Policy ${p.name}`}>
        <div className="ops-toolbar"><div><h2 className="ops-section-title">{p.name}</h2><p className="ops-muted">{p.paths.join(", ")} · every {p.interval_hours} h · keeps {p.keep_daily} daily, {p.keep_weekly} weekly, {p.keep_monthly} monthly · restore test every {p.restore_test_days || "—"} days · to {data.repositories.find((r) => r.id === p.repository_id)?.name}</p></div></div>
        {p.endpoints.length ? <DataTable columns={["Endpoint", "Last backup", "Restore test", ""]}>
          {p.endpoints.map((e) => <tr key={e.id}>
            <td><strong>{e.hostname}</strong>{e.protected ? <small><Status tone="good">protected</Status></small> : <small><Status tone="warn">not protected</Status></small>}</td>
            <td><Status tone={TONE[e.last_status] || "neutral"}>{e.last_status}</Status>{e.last_success_at && <small>last good {relative(e.last_success_at)}</small>}</td>
            <td><Status tone={TONE[e.last_restore_test_status] || "neutral"}>{e.last_restore_test_status}</Status>{e.last_restore_test_at && <small>{relative(e.last_restore_test_at)}</small>}</td>
            <td><button className="ops-link" onClick={() => act(`/v1/backups/assignments/${e.id}/run-now`, `Backup of ${e.hostname} starts within a minute.`)}>Back up now</button>
              {e.last_success_at && <> · <button className="ops-link" onClick={() => act(`/v1/backups/assignments/${e.id}/restore-test-now`, `Restore test on ${e.hostname} starts within a minute.`)}>Test restore</button></>}
              {canWrite && e.last_success_at && <> · <button className="ops-link" disabled={restoring} onClick={() => setRestoreTarget(e)}>Restore…</button></>}</td>
          </tr>)}
        </DataTable> : <p className="ops-muted">No endpoints assigned.</p>}
      </section>) : <Empty title="No backups yet">Add a storage location, then create a policy: which folders, how often, how long to keep them, and which endpoints.</Empty>}
      {data.runs.length > 0 && <section className="card ops-section" aria-label="Recent backup activity"><h2 className="ops-section-title">Recent activity</h2>
        <DataTable columns={["When", "Endpoint", "What", "Result", "Details"]}>{data.runs.slice(0, 30).map((r) => <tr key={r.id}>
          <td><small>{relative(r.created_at)}</small></td><td>{r.hostname}</td><td>{r.kind.replace("_", " ")}</td>
          <td><Status tone={TONE[r.status] || "neutral"}>{r.status}</Status></td>
          <td><small>{[r.duration_seconds != null && `${r.duration_seconds}s from dispatch to result`, r.error || [r.stats.files_total != null && `${r.stats.files_total} files`, r.stats.bytes_added != null && `${size(r.stats.bytes_added)} new`, r.stats.files_verified != null && `${r.stats.files_verified}/${r.stats.files_sampled} files verified, repository check ${r.stats.repository_check}`, r.stats.files_restored != null && `${r.stats.files_restored} files to ${r.stats.target}`].filter(Boolean).join(" · ")].filter(Boolean).join(" · ")}</small></td>
        </tr>)}</DataTable></section>}
    </div>
  );
}

function RepoForm({ api, onDone }) {
  const [kind, setKind] = useState("s3");
  const [form, setForm] = useState({ name: "" });
  const [error, setError] = useState("");
  const spec = REPO_FIELDS[kind];
  async function submit(e) {
    e.preventDefault(); setError("");
    const settings = Object.fromEntries(spec.settings.map(([k]) => [k, form[k] || ""])); const keys = Object.fromEntries(spec.keys.map(([k]) => [k, form[k] || ""]));
    try { const r = await api("/v1/backups/repositories", { method: "POST", body: JSON.stringify({ name: form.name, kind, settings, keys, password: form.password || "" }) }); onDone(r.password); }
    catch (err) { setError(err.message); }
  }
  return (
    <form className="card ops-section" onSubmit={submit} aria-label="Add backup storage">
      <div className="ops-form-grid">
        <label className="field"><span>Name</span><input className="field-input" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="Wasabi, office NAS…" /></label>
        <label className="field"><span>Type</span><select className="field-input" value={kind} onChange={(e) => setKind(e.target.value)}>{Object.entries(REPO_FIELDS).map(([k, v]) => <option key={k} value={k}>{v.label}</option>)}</select></label>
        {spec.settings.map(([k, label, ph]) => <label key={k} className="field"><span>{label}</span><input className="field-input" value={form[k] || ""} placeholder={ph} onChange={(e) => setForm({ ...form, [k]: e.target.value })} /></label>)}
        {spec.keys.map(([k, label]) => <label key={k} className="field"><span>{label}</span><PasswordInput className="field-input" type="password" autoComplete="new-password" value={form[k] || ""} onChange={(e) => setForm({ ...form, [k]: e.target.value })} /></label>)}
        <label className="field"><span>Encryption password (optional; leave empty and ProofOS creates a strong one)</span><PasswordInput className="field-input" type="password" autoComplete="new-password" value={form.password || ""} onChange={(e) => setForm({ ...form, password: e.target.value })} /></label>
      </div>
      <p className="ops-muted">Keys are stored encrypted and sent only to the endpoint running the backup. Backups are encrypted on the endpoint before they leave it.</p>
      {error && <p role="alert">{error}</p>}
      <button className="ops-button primary">Add storage</button>
    </form>
  );
}

function PolicyForm({ api, repos, devices, onDone }) {
  const agents = devices.filter((d) => d.agent_version && d.device_type !== "network");
  const [form, setForm] = useState({ name: "", repository_id: repos[0]?.id, paths: "", excludes: "", interval_hours: 24, keep_daily: 7, keep_weekly: 4, keep_monthly: 6, restore_test_days: 7, device_ids: [] });
  const [error, setError] = useState("");
  const f = (k, num) => (e) => setForm({ ...form, [k]: num ? Number(e.target.value) : e.target.value });
  async function submit(e) {
    e.preventDefault(); setError("");
    const body = { ...form, repository_id: Number(form.repository_id), paths: form.paths.split("\n").map((x) => x.trim()).filter(Boolean), excludes: form.excludes.split("\n").map((x) => x.trim()).filter(Boolean) };
    try { await api("/v1/backups/policies", { method: "POST", body: JSON.stringify(body) }); onDone(); } catch (err) { setError(err.message); }
  }
  return (
    <form className="card ops-section" onSubmit={submit} aria-label="New backup policy">
      <div className="ops-form-grid">
        <label className="field"><span>Name</span><input className="field-input" required value={form.name} onChange={f("name")} placeholder="File servers, nightly" /></label>
        <label className="field"><span>Storage</span><select className="field-input" value={form.repository_id} onChange={f("repository_id")}>{repos.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}</select></label>
        <label className="field"><span>Folders to back up (one per line)</span><textarea className="field-input" rows={3} required value={form.paths} onChange={f("paths")} placeholder={"C:\\Users\nD:\\Shares\n/srv/data"} /></label>
        <label className="field"><span>Leave out (patterns, one per line)</span><textarea className="field-input" rows={3} value={form.excludes} onChange={f("excludes")} placeholder={"*.tmp\n**/node_modules"} /></label>
        <label className="field"><span>Every (hours)</span><input className="field-input" type="number" min="1" max="168" value={form.interval_hours} onChange={f("interval_hours", true)} /></label>
        <label className="field"><span>Keep daily / weekly / monthly</span><span className="ops-toolbar"><input className="field-input" type="number" min="0" value={form.keep_daily} onChange={f("keep_daily", true)} /><input className="field-input" type="number" min="0" value={form.keep_weekly} onChange={f("keep_weekly", true)} /><input className="field-input" type="number" min="0" value={form.keep_monthly} onChange={f("keep_monthly", true)} /></span></label>
        <label className="field"><span>Restore test every (days, 0 = never)</span><input className="field-input" type="number" min="0" max="90" value={form.restore_test_days} onChange={f("restore_test_days", true)} /></label>
      </div>
      <fieldset className="rollout-devices"><legend>Endpoints</legend>{agents.map((d) => <label key={d.id} className="check-inline"><input type="checkbox" checked={form.device_ids.includes(d.id)}
        onChange={(e) => setForm({ ...form, device_ids: e.target.checked ? [...form.device_ids, d.id] : form.device_ids.filter((x) => x !== d.id) })} />{d.hostname}</label>)}</fieldset>
      {error && <p role="alert">{error}</p>}
      <button className="ops-button primary">Create policy</button>
    </form>
  );
}
