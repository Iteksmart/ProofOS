import DeviceImpact from "./DeviceImpact.jsx";
import { askConfirm } from "./ConfirmDialog.jsx";
import React, { useEffect, useRef, useState } from "react";
import { DataTable, Empty, Metrics, PageHead, Status } from "./Operations";
import { relative } from "./shared";

const when = (v) => (v ? new Date(v).toLocaleString() : "—");
const toneOf = (s) => ({ ok: "good", pass: "good", warning: "warn", critical: "bad", fail: "bad" }[s] || "neutral");

/* ------------------------------------------------------------------ */
/* Interactive terminal (recorded, signed per session)                 */
/* ------------------------------------------------------------------ */

export function RemoteTerminal({ api, apiBase, authToken, device, canWrite }) {
  const host = useRef(null);
  const [state, setState] = useState("idle"); // idle | connecting | open | closed
  const [note, setNote] = useState("");
  const [recordings, setRecordings] = useState([]);
  const [replay, setReplay] = useState(null);
  const [needsGrant, setNeedsGrant] = useState(false);
  const [reason, setReason] = useState("");
  const sessionRef = useRef(null);

  async function requestAccess(e) {
    e.preventDefault();
    try {
      await api("/v1/access", { method: "POST", body: JSON.stringify({ capability: "terminal", target_id: device.id, reason, minutes: 30 }) });
      setNeedsGrant(false); setReason("");
      setNote("Access requested. A second admin or manager approves it on the Access page, then open the terminal.");
    } catch (err) { setNote(err.message); }
  }

  async function loadRecordings() {
    try {
      const all = await api(`/v1/remote?org_id=${device.org_id}`);
      setRecordings(all.filter((s) => s.device_id === device.id && s.kind === "console").slice(0, 5));
    } catch { setRecordings([]); }
  }
  useEffect(() => { loadRecordings(); return () => sessionRef.current?.dispose(); }, [device.id]);

  async function open() {
    setNote(""); setState("connecting"); setReplay(null);
    const [{ Terminal }, { FitAddon }] = await Promise.all([import("@xterm/xterm"), import("@xterm/addon-fit")]);
    await import("@xterm/xterm/css/xterm.css");
    let session;
    try {
      session = await api(`/v1/remote/devices/${device.id}/remote-session`, { method: "POST", body: JSON.stringify({ kind: "console" }) });
    } catch (e) { setNote(e.message); setNeedsGrant(/second admin or manager/.test(e.message)); setState("idle"); return; }
    setNeedsGrant(false);
    const term = new Terminal({ cursorBlink: true, fontSize: 13, theme: { background: "#0b0d12" }, convertEol: false });
    const fit = new FitAddon();
    term.loadAddon(fit);
    host.current.innerHTML = "";
    term.open(host.current);
    fit.fit();
    const base = new URL(apiBase || window.location.origin);
    const url = new URL(session.ws_url, base);
    url.protocol = base.protocol === "https:" ? "wss:" : "ws:";
    url.searchParams.set("token", authToken);
    url.searchParams.set("cols", String(term.cols));
    url.searchParams.set("rows", String(term.rows));
    const ws = new WebSocket(url);
    const onResize = () => { fit.fit(); if (ws.readyState === 1) ws.send(JSON.stringify({ type: "resize", cols: term.cols, rows: term.rows })); };
    window.addEventListener("resize", onResize);
    ws.onopen = () => { setState("open"); term.focus(); };
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.type === "output") term.write(msg.data);
      if (msg.type === "exit") { term.write(`\r\n\x1b[33m[session ended: ${msg.reason}]\x1b[0m\r\n`); setNote(msg.reason); }
    };
    ws.onclose = () => { setState("closed"); window.removeEventListener("resize", onResize); loadRecordings(); };
    term.onData((data) => { if (ws.readyState === 1) ws.send(JSON.stringify({ type: "input", data })); });
    sessionRef.current = { dispose: () => { try { ws.send(JSON.stringify({ type: "close" })); } catch { /* closed */ } ws.close(); term.dispose(); window.removeEventListener("resize", onResize); } };
  }

  function close() { sessionRef.current?.dispose(); sessionRef.current = null; setState("closed"); }

  async function showRecording(id) {
    try { setReplay(await api(`/v1/remote/${id}/recording`)); } catch (e) { setNote(e.message); }
  }

  return (
    <section className="remote-terminal" aria-label="Interactive terminal">
      <div className="ops-toolbar">
        <div><h3 className="ops-section-title">Interactive terminal</h3>
          <p className="ops-muted">Opened through the agent with a server-signed request. Keystrokes and output are recorded and the recording's SHA-256 is sealed in a proof receipt when the session ends.</p></div>
        {canWrite && (state === "open" || state === "connecting"
          ? <button className="ops-button" onClick={close}>End session</button>
          : <button className="ops-button primary" onClick={open}>Open terminal</button>)}
      </div>
      {note && <p className="ops-muted" role="status">{note}</p>}
      {needsGrant && <form className="ops-toolbar" onSubmit={requestAccess}>
        <label>Why do you need this terminal?<input required minLength={10} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} /></label>
        <button className="ops-button" type="submit">Request 30-minute access</button></form>}
      <div ref={host} className={`terminal-host ${state === "idle" ? "hidden" : ""}`} aria-label="Terminal output" />
      {recordings.length > 0 && <div className="terminal-recordings"><h4 className="ops-section-title">Recent sessions</h4>
        <ul className="contact-list">{recordings.map((r) => <li key={r.id}><strong>Session #{r.id}</strong><small>{when(r.created_at)} · {r.status}</small>
          {r.status === "ended" && <button className="ops-link" onClick={() => showRecording(r.id)}>View recording</button>}</li>)}</ul></div>}
      {replay && <div className="card terminal-replay" aria-label="Session recording">
        <div className="ops-toolbar"><strong>Recording · session #{replay.session_id}</strong>
          <Status tone={replay.deleted ? "neutral" : replay.recording_complete ? "good" : "warn"}>{replay.deleted ? "deleted after your retention period; the signed hash is kept" : replay.recording_complete ? "complete, hash matches" : "truncated"}</Status>
          <button className="ops-link" onClick={() => setReplay(null)}>Close</button></div>
        <small className="ops-muted">SHA-256 {replay.transcript_sha256.slice(0, 24)}… · {replay.bytes_in} bytes typed · {replay.bytes_out} bytes output</small>
        <pre>{replay.events.map((e) => (e.d === "in" ? `⟩ ${JSON.stringify(e.data)}\n` : e.data)).join("")}</pre>
      </div>}
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* Monitors and maintenance windows                                    */
/* ------------------------------------------------------------------ */

const BLANK_MONITOR = { name: "", kind: "ping", device_id: "", host: "", port: "", url: "", snmp_oid: "1.3.6.1.2.1.1.3.0", snmp_community: "public", interval_s: 60, threshold_ms: "", failures_to_alert: 2 };

export function MonitorsPanel({ api, devices, canWrite }) {
  const [rows, setRows] = useState([]);
  const [mutes, setMutes] = useState([]);
  const [form, setForm] = useState(BLANK_MONITOR);
  const [editing, setEditing] = useState(null);
  const [loaded, setLoaded] = useState(false);
  const [saved, setSaved] = useState("");
  const [mute, setMute] = useState({ device_id: "", kind: "", reason: "", minutes: 60 });
  const [muteKinds, setMuteKinds] = useState([]);
  const [held, setHeld] = useState([]);
  const [error, setError] = useState("");
  async function load() {
    try {
      const [defs, muteRows, heldRows] = await Promise.all([api("/v1/monitor/definitions"), api("/v1/monitor/mutes"), api("/v1/monitor/held")]);
      setHeld(heldRows);
      setRows(defs);
      setMutes(muteRows);
      setLoaded(true);
      setError("");
    } catch (e) { setError(e.message); }
  }
  useEffect(() => { api("/v1/monitor/mutes/kinds").then(setMuteKinds).catch((e) => setError(e.message)); }, []);
  useEffect(() => { load(); const t = setInterval(load, 20000); return () => clearInterval(t); }, []);
  async function act(fn) { setError(""); try { await fn(); await load(); } catch (e) { setError(e.message); } }
  const host = (id) => devices.find((d) => d.id === id)?.hostname || "—";
  const target = (m) => (m.kind === "http" ? m.url : m.kind === "snmp" ? `${m.host} ${m.snmp_oid}` : `${m.host}${m.port ? `:${m.port}` : ""}`);
  const failing = rows.filter((m) => m.enabled && m.last_status === "critical").length;
  return (
    <section className="card ops-section" aria-label="Monitors">
      <div className="ops-toolbar"><div><h2>Monitors</h2><p className="ops-muted">ICMP ping, TCP ports, HTTP and SNMP polled on a schedule. One alert per monitor, counted on repeats, closed automatically on recovery. Cloud-metadata addresses are blocked.</p></div></div>
      {error && <p role="alert">{error}</p>}
      {saved && <p role="status" className="ops-muted">{saved}</p>}
      <Metrics loading={!loaded} items={[["Monitors", rows.length, `${rows.filter((m) => m.enabled).length} enabled`], ["Failing", failing, failing ? "See below" : "All passing or pending"],
        ["Active mutes", mutes.filter((m) => m.active).length, `${mutes.reduce((n, m) => n + m.suppressed, 0)} alerts suppressed`]]} />
      {rows.length ? <DataTable columns={["Monitor", "Target", "Status", "Last result", ""]}>
        {rows.map((m) => <tr key={m.id}>
          <td><strong>{m.name}</strong><small>{m.kind.toUpperCase()} · every {m.interval_s}s · {m.run_from === "agent" ? "from agent " : ""}{host(m.device_id)}</small></td>
          <td className="font-mono text-xs">{target(m)}</td>
          <td><Status tone={toneOf(m.last_status)}>{m.last_status}</Status>{m.consecutive_failures > 0 && <small>{m.consecutive_failures} consecutive failures</small>}</td>
          <td><small>{m.last_detail || "not run yet"}{m.last_latency_ms ? ` · ${m.last_latency_ms} ms` : ""}{m.last_value ? ` · value ${m.last_value}` : ""}</small><small>{when(m.last_run_at)}</small></td>
          <td className="text-xs">{canWrite && <>{m.run_from !== "agent" && <button className="ops-link" onClick={() => act(() => api(`/v1/monitor/definitions/${m.id}/run`, { method: "POST" }))}>Run now</button>}{" "}
            <button className="ops-link" onClick={() => { setSaved(""); setEditing(m.id); setForm(Object.fromEntries(Object.entries({ ...BLANK_MONITOR, ...m }).map(([k, v]) => [k, v ?? ""]))); }}>Edit</button>{" "}
            <button className="ops-link" onClick={async () => { if (await askConfirm(`Delete monitor ${m.name}?`)) act(() => api(`/v1/monitor/definitions/${m.id}`, { method: "DELETE" })); }}>Delete</button></>}</td>
        </tr>)}
      </DataTable> : !loaded ? <p role="status" className="ops-muted">Loading monitors…</p> : <Empty title="No monitors yet">Add a ping, port, HTTP or SNMP monitor below.</Empty>}
      {canWrite && <form className="inline-fields monitor-form" onSubmit={(e) => { e.preventDefault(); act(async () => {
        const body = { ...form, device_id: form.device_id ? Number(form.device_id) : null, port: Number(form.port || 0), interval_s: Number(form.interval_s), threshold_ms: Number(form.threshold_ms || 0), failures_to_alert: Number(form.failures_to_alert) };
        setSaved(""); await api(editing ? `/v1/monitor/definitions/${editing}` : "/v1/monitor/definitions", { method: editing ? "PUT" : "POST", body: JSON.stringify(body) }); setSaved(editing ? `Saved ${body.name}.` : `Added ${body.name}.`); setEditing(null); setForm(BLANK_MONITOR); }); }}>
        <label>Name<input required minLength={2} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="Core switch uptime" /></label>
        <label>Type<select value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value, ...(e.target.value === "service" ? { run_from: "agent", host: "" } : {}) })}>{[["ping", "Ping"], ["tcp", "TCP port"], ["http", "HTTP"], ["snmp", "SNMP GET"], ["service", "Service running"]].map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <label>Run from<select value={form.run_from || "server"} disabled={form.kind === "service"} onChange={(e) => setForm({ ...form, run_from: e.target.value })}><option value="server">ProofOS server</option><option value="agent">An endpoint's agent (its LAN)</option></select></label>
        <label>Endpoint<select required={form.run_from === "agent"} value={form.device_id} onChange={(e) => { const d = devices.find((x) => String(x.id) === e.target.value); setForm({ ...form, device_id: e.target.value, host: form.host || d?.ip || "" }); }}><option value="">None</option>{devices.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}</select></label>
        {form.kind === "http" ? <label>URL<input required value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })} placeholder="https://app.example.com/health" /></label>
          : <label>{form.kind === "service" ? "Service name" : "Host"}<input required value={form.host} onChange={(e) => setForm({ ...form, host: e.target.value })} placeholder={form.kind === "service" ? "Spooler or nginx" : "10.0.0.1"} /></label>}
        {(form.kind === "tcp" || form.kind === "snmp") && <label>Port<input type="number" value={form.port} onChange={(e) => setForm({ ...form, port: e.target.value })} placeholder={form.kind === "snmp" ? "161" : "443"} /></label>}
        {form.kind === "snmp" && <><label>OID<input required value={form.snmp_oid} onChange={(e) => setForm({ ...form, snmp_oid: e.target.value })} /></label>
          <label>Community<input value={form.snmp_community} onChange={(e) => setForm({ ...form, snmp_community: e.target.value })} /></label></>}
        <label>Every (s)<input type="number" min="30" value={form.interval_s} onChange={(e) => setForm({ ...form, interval_s: e.target.value })} /></label>
        <label>Max latency ms<input type="number" min="0" value={form.threshold_ms} onChange={(e) => setForm({ ...form, threshold_ms: e.target.value })} placeholder="optional" /></label>
        <label>Alert after<input type="number" min="1" max="20" value={form.failures_to_alert} onChange={(e) => setForm({ ...form, failures_to_alert: e.target.value })} /></label>
        <button className="ops-button primary" type="submit">{editing ? "Save monitor" : "Add monitor"}</button>
        {editing && <button type="button" className="ops-button" onClick={() => { setEditing(null); setForm(BLANK_MONITOR); }}>Cancel</button>}
      </form>}
      <h3 className="ops-section-title mt-4">Maintenance windows</h3>
      {mutes.length ? <ul className="contact-list">{mutes.slice(0, 6).map((m) => <li key={m.id}><strong>{m.reason}</strong>
        <small>{m.device_id ? host(m.device_id) : "All endpoints"} · {m.kind_label || "all alerts"} · until {when(m.ends_at)} · {m.suppressed} suppressed{m.held ? ` · ${m.held} waiting` : ""}</small>
        <Status tone={m.active ? "warn" : "neutral"}>{m.active ? "active" : "ended"}</Status>
        {canWrite && m.active && <button className="ops-link" onClick={() => act(() => api(`/v1/monitor/mutes/${m.id}/end`, { method: "POST" }))}>End now</button>}</li>)}</ul>
        : <p className="ops-muted">No maintenance windows.</p>}
      {held.length > 0 && <><h4 className="ops-section-title mt-4">Waiting for the window to end</h4>
        <ul className="contact-list" aria-label="Alerts waiting">{held.map((h) => <li key={h.id}><strong>{h.message}</strong>
          <small>{h.device_id ? host(h.device_id) : "No endpoint"} · {when(h.first_seen_at)}{h.occurrences > 1 ? ` · ${h.occurrences} times` : ""}</small>
          <Status tone={h.severity === "critical" ? "bad" : "warn"}>{h.severity}</Status></li>)}</ul></>}
      {canWrite && <form className="inline-fields" onSubmit={(e) => { e.preventDefault(); act(async () => {
        await api("/v1/monitor/mutes", { method: "POST", body: JSON.stringify({ device_id: mute.device_id ? Number(mute.device_id) : null, kind: mute.kind, reason: mute.reason, minutes: Number(mute.minutes) }) });
        setMute({ device_id: "", kind: "", reason: "", minutes: 60 }); }); }}>
        <label>Endpoint<select value={mute.device_id} onChange={(e) => setMute({ ...mute, device_id: e.target.value })}><option value="">All endpoints</option>{devices.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}</select></label>
        <label>Alerts to hold<select value={mute.kind} onChange={(e) => setMute({ ...mute, kind: e.target.value })}><option value="">All alerts</option>{muteKinds.map((k) => <option key={k.kind} value={k.kind}>{k.label}</option>)}</select></label>
        <label>Reason<input required minLength={3} value={mute.reason} onChange={(e) => setMute({ ...mute, reason: e.target.value })} placeholder="Firmware upgrade" /></label>
        <label>Minutes<input type="number" min="5" value={mute.minutes} onChange={(e) => setMute({ ...mute, minutes: e.target.value })} /></label>
        <button className="ops-button" type="submit">Start maintenance window</button>
      </form>}
      {canWrite && <p className="ops-muted">Problems that are still there when the window ends are raised then. Security incidents come through unless you choose them by name, and calls for help always do. Grafana, Alertmanager and service objective alerts belong to no endpoint, so only a window for all endpoints holds them.</p>}
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* Device security posture                                             */
/* ------------------------------------------------------------------ */

export function PosturePage({ api, canWrite, onOpenDevice }) {
  const [data, setData] = useState({ summary: {}, devices: [] });
  const [loaded, setLoaded] = useState(false);
  const [open, setOpen] = useState(null);
  const [error, setError] = useState("");
  async function load() { try { setData(await api("/v1/posture")); setLoaded(true); } catch (e) { setError(e.message); } }
  useEffect(() => { load(); }, []);
  const s = data.summary;
  return (
    <div className="ops-page">
      <PageHead eyebrow="Security posture" title="Which endpoints are safe to trust?" description="Disk encryption, firewall, antivirus, critical updates, reboots and agent currency, reported by the agent and evaluated on every inventory. Secure workspaces on a failing device are suspended automatically.">
        {canWrite && <button className="ops-button" onClick={async () => { setError(""); try { await api("/v1/posture/evaluate", { method: "POST" }); await load(); } catch (e) { setError(e.message); } }}>Re-evaluate all</button>}
      </PageHead>
      {error && <p role="alert">{error}</p>}
      <Metrics loading={!loaded} items={[["Compliant", s.compliant ?? 0, `of ${s.evaluated ?? 0} evaluated endpoints`], ["Non-compliant", s.non_compliant ?? 0, "Fail a required check"],
        ["Average score", s.average_score != null ? `${s.average_score}%` : "—", "Passed of applicable checks"],
        ["Top failure", s.top_failures?.[0]?.[0] || "None", s.top_failures?.[0] ? `${s.top_failures[0][1]} endpoint(s)` : "Nothing failing"]]} />
      {data.devices.length ? <DataTable columns={["Endpoint", "Compliance", "Score", "Failing checks", ""]}>
        {data.devices.map((d) => <React.Fragment key={d.device_id}>
          <tr>
            <td><strong>{d.hostname}</strong></td>
            <td>{d.evaluated ? <Status tone={d.compliant ? "good" : "bad"}>{d.compliant ? "compliant" : "non-compliant"}</Status> : <small>awaiting agent inventory</small>}</td>
            <td>{d.score != null ? `${d.score}%` : "—"}</td>
            <td><small>{d.checks.filter((c) => c.status === "fail").map((c) => c.label).join(", ") || (d.evaluated ? "none" : "—")}</small></td>
            <td className="text-xs"><button className="ops-link" onClick={() => setOpen(open === d.device_id ? null : d.device_id)}>{open === d.device_id ? "Hide" : "Details"}</button>{" "}<button className="ops-link" onClick={() => onOpenDevice(d.device_id)}>Device →</button></td>
          </tr>
          {open === d.device_id && <tr><td colSpan={5}><ul className="check-list">{d.checks.map((c) => <li key={c.check}><Status tone={toneOf(c.status)}>{c.status.replace("_", " ")}</Status> {c.label}{c.required ? "" : " (advisory)"}{c.detail ? <small> — {c.detail}</small> : null}</li>)}</ul></td></tr>}
        </React.Fragment>)}
      </DataTable> : !loaded ? <p role="status" className="ops-muted">Loading posture…</p> : <Empty title="No endpoints yet">Posture appears once an agent reports its inventory.</Empty>}
      <SecurityReview api={api} />
    </div>
  );
}

const RISK_TONE = { critical: "bad", high: "bad", medium: "warn", low: "good" };

function SecurityReview({ api }) {
  const [result, setResult] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [monitor, setMonitor] = useState(null);
  const loadMonitor = () => api("/v1/ai/security/monitor").then((m) => { setMonitor(m); setResult((cur) => cur || m.latest); }).catch(() => setMonitor(null));
  useEffect(() => { loadMonitor(); }, []);
  async function run() {
    setBusy(true); setError("");
    try { setResult(await api("/v1/ai/security/assess", { method: "POST", body: JSON.stringify({}) })); loadMonitor(); } catch (e) { setError(e.message); } finally { setBusy(false); }
  }
  const fresh = result?.new_signals || [];
  return (
    <section className="card ops-section security-review" aria-label="AI security review">
      <div className="ops-toolbar"><div><h2 className="ops-section-title">AI security review</h2>
        <p className="ops-muted">Nemotron reads posture, vulnerabilities, open alerts, missing patches, exposed services and Active Directory hygiene, then ranks what to fix first. It changes nothing.</p>
        {monitor && (monitor.enabled
          ? <p className="ops-muted"><Status tone="good">Monitored 24/7</Status> Checked every {monitor.interval_minutes} minutes; a full review runs when anything changes and at least daily. New risks raise an alert through your alert channels.{monitor.history[0] ? ` Last review ${relative(monitor.history[0].created_at)}.` : ""}</p>
          : <p className="ops-muted"><Status tone="neutral">24/7 monitoring off</Status> Round-the-clock monitoring comes with the {monitor.plan_needed} plan.</p>)}</div>
        <button className="ops-button primary" disabled={busy} onClick={run}>{busy ? "Reviewing…" : result ? "Run again" : "Review my environment"}</button></div>
      {error && <p role="alert">{error}</p>}
      {result && <>
        <p><Status tone={RISK_TONE[result.risk_level]}>{result.risk_level} risk</Status> {result.summary}</p>
        <small className="ops-muted">Engine: {result.engine}{result.model ? ` (${result.model})` : ""}{result.created_at ? ` · ${result.trigger} review ${relative(result.created_at)}` : ""}{result.counts ? ` · ${result.counts.endpoints} endpoints, ${result.counts.vulnerabilities} vulnerabilities (${result.counts.actively_exploited || 0} actively exploited), ${result.counts.posture_failures} posture failures, ${result.counts.open_alerts} open alerts` : ""}</small>
        {fresh.length > 0 && <div className="ops-note"><strong>New since the previous review:</strong><ul>{fresh.map((s) => <li key={s.key}><Status tone={s.severity === "critical" ? "bad" : "warn"}>{s.severity}</Status> {s.title}</li>)}</ul></div>}
        {result.findings.length ? <DataTable columns={["Severity", "Finding", "Evidence", "Recommendation"]}>{result.findings.map((f, i) => <tr key={i}>
          <td><Status tone={RISK_TONE[f.severity]}>{f.severity}</Status></td>
          <td><strong>{f.title}</strong>{f.endpoints.length > 0 && <small>{f.endpoints.join(", ")}</small>}</td>
          <td><small>{f.evidence}</small></td><td><small>{f.recommendation}</small></td></tr>)}</DataTable> : <Empty title="Nothing to fix">No open security issues in the data ProofOS holds.</Empty>}
      </>}
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* Change management                                                   */
/* ------------------------------------------------------------------ */

const BLANK_CHANGE = { title: "", description: "", risk: "medium", impact: "medium", plan: "", rollback_plan: "", ticket_id: "", device_ids: [], window_start: "", window_end: "" };

function ChangeCalendar({ rows, host, tone }) {
  const upcoming = rows.filter((c) => c.window_start && ["submitted", "approved"].includes(c.status))
    .sort((a, b) => new Date(a.window_start) - new Date(b.window_start));
  if (!upcoming.length) return null;
  const days = {};
  for (const c of upcoming) (days[new Date(c.window_start).toDateString()] ||= []).push(c);
  return (
    <section className="card ops-section" aria-label="Change calendar">
      <h3 className="ops-section-title">Change calendar (CAB agenda)</h3>
      {Object.entries(days).map(([day, items]) => <div key={day}><h4>{day}</h4><ul className="contact-list">
        {items.map((c) => <li key={c.id}><strong>CHG-{c.id} {c.title}</strong>
          <small>{new Date(c.window_start).toLocaleTimeString()} – {c.window_end ? new Date(c.window_end).toLocaleTimeString() : "open"} · {c.risk} risk{c.device_ids?.length ? ` · ${c.device_ids.map(host).join(", ")}` : ""}</small>
          <Status tone={tone(c.status)}>{c.status}</Status>{c.conflicts?.length > 0 && <Status tone="bad">conflict</Status>}</li>)}
      </ul></div>)}
    </section>
  );
}

function PostCheck({ c, onRun, staff }) {
  if (c.status !== "implemented") return null;
  const p = c.postcheck;
  if (!p) return <div className="ops-note" aria-label={`Check after change ${c.id}`}>
    <small>Not checked yet. The computers are looked at again {c.postcheck_due_at ? `at ${when(c.postcheck_due_at)}` : "ten minutes after the change"}.</small>
    {staff && <button type="button" className="ops-link" onClick={() => onRun(c)}>Check now</button>}
  </div>;
  return <div className="ops-note" aria-label={`Check after change ${c.id}`}>
    <strong>{{ passed: "Checked afterwards: healthy", failed: "Checked afterwards: a problem", unchecked: "Not confirmed" }[p.status]}</strong>
    <small>{p.summary} Checked {when(p.at)}.</small>
    <ul className="contact-list">{p.computers.map((x) => <li key={x.device_id}><strong>{x.hostname}</strong><small>{[...x.problems, ...x.good, ...x.unchecked].join("; ")}</small></li>)}</ul>
    {staff && <button type="button" className="ops-link" onClick={() => onRun(c)}>Check again</button>}
  </div>;
}

export function ChangesPage({ api, orgId, devices, tickets, claims }) {
  const [rows, setRows] = useState([]);
  const [form, setForm] = useState(BLANK_CHANGE);
  const [outcome, setOutcome] = useState({});
  const [affects, setAffects] = useState(null);
  const [error, setError] = useState("");
  const userId = Number(claims?.sub);
  const approver = ["admin", "manager"].includes(claims?.role);
  async function load() { try { setRows(await api(`/v1/changes?org_id=${orgId}`)); } catch (e) { setError(e.message); } }
  useEffect(() => { load(); }, []);
  async function move(c, status) {
    setError("");
    try { await api(`/v1/changes/${c.id}`, { method: "PATCH", body: JSON.stringify({ status, ...(outcome[c.id] ? { outcome_notes: outcome[c.id] } : {}) }) }); await load(); } catch (e) { setError(e.message); }
  }
  async function runCheck(c) {
    setError("");
    try { await api(`/v1/changes/${c.id}/postcheck`, { method: "POST" }); await load(); } catch (e) { setError(e.message); }
  }
  const staff = ["admin", "manager", "engineer"].includes(claims?.role);
  const iso = (v) => (v ? new Date(v).toISOString() : null);
  const host = (id) => devices.find((d) => d.id === id)?.hostname || `#${id}`;
  const tone = (s) => ({ implemented: "good", approved: "good", submitted: "warn", failed: "bad", rejected: "bad", rolled_back: "warn" }[s] || "neutral");
  return (
    <div className="ops-page">
      <PageHead eyebrow="Change management" title="Every change planned, approved and proven." description="Draft → submit → approve (by someone other than the requester) → implement inside the window. High-risk changes need a rollback plan; overlapping windows on the same endpoint are flagged; outcomes post to the linked ticket." />
      {error && <p role="alert">{error}</p>}
      <Metrics items={[["Awaiting approval", rows.filter((c) => c.status === "submitted").length, approver ? "You can approve others' changes" : "Needs an admin or manager"],
        ["Scheduled", rows.filter((c) => c.status === "approved").length, "Approved, not yet implemented"],
        ["Conflicts", rows.filter((c) => c.conflicts?.length).length, "Overlapping windows on shared endpoints"],
        ["Failed / rolled back", rows.filter((c) => ["failed", "rolled_back"].includes(c.status)).length, "Last 200 changes"]]} />
      <ChangeCalendar rows={rows} host={host} tone={tone} />
      {rows.length ? <DataTable columns={["Change", "Risk", "Window", "Status", "Next step"]}>
        {rows.map((c) => <tr key={c.id}>
          <td><strong>#{c.id} · {c.title}</strong><small>{c.device_ids.map(host).join(", ") || "no endpoints"}{c.ticket_id ? ` · ticket #${c.ticket_id}` : ""}</small>
            {c.device_ids.length > 0 && <button type="button" className="ops-link" aria-expanded={affects === c.id} onClick={() => setAffects(affects === c.id ? null : c.id)}>{affects === c.id ? "Hide impact" : "What this affects"}</button>}
            {affects === c.id && <DeviceImpact api={api} deviceIds={c.device_ids} title="If this change goes wrong" />}
            {c.conflicts?.length > 0 && <small className="text-warn">Conflicts with {c.conflicts.map((x) => `#${x.change_id}`).join(", ")}</small>}</td>
          <td><Status tone={c.risk === "high" ? "bad" : c.risk === "medium" ? "warn" : "neutral"}>{c.risk}</Status></td>
          <td><small>{c.window_start ? `${when(c.window_start)} → ${when(c.window_end)}` : "unscheduled"}</small></td>
          <td><Status tone={tone(c.status)}>{c.status.replace("_", " ")}</Status>{c.outcome_notes && <small>{c.outcome_notes}</small>}<PostCheck c={c} onRun={runCheck} staff={staff} /></td>
          <td className="change-actions">
            {c.allowed_transitions.includes("submitted") && <button className="ops-link" onClick={() => move(c, "submitted")}>Submit</button>}
            {c.allowed_transitions.includes("approved") && approver && c.requester_id !== userId && <><button className="ops-link" onClick={() => move(c, "approved")}>Approve</button><button className="ops-link" onClick={() => move(c, "rejected")}>Reject</button></>}
            {c.status === "submitted" && c.requester_id === userId && <small>Waiting for another approver</small>}
            {c.status === "approved" && <><input aria-label={`Outcome for change ${c.id}`} placeholder="Outcome notes" value={outcome[c.id] || ""} onChange={(e) => setOutcome({ ...outcome, [c.id]: e.target.value })} />
              <button className="ops-link" onClick={() => move(c, "implemented")}>Implemented</button><button className="ops-link" onClick={() => move(c, "failed")}>Failed</button></>}
            {c.status === "failed" && <button className="ops-link" onClick={() => move(c, "rolled_back")}>Rolled back</button>}
            {c.status === "rejected" && <button className="ops-link" onClick={() => move(c, "draft")}>Back to draft</button>}
          </td>
        </tr>)}
      </DataTable> : <Empty title="No changes yet">Plan your first change below.</Empty>}
      <form className="card ops-connect-form change-form" onSubmit={async (e) => { e.preventDefault(); setError("");
        try { await api("/v1/changes", { method: "POST", body: JSON.stringify({ org_id: orgId, ...form, ticket_id: form.ticket_id ? Number(form.ticket_id) : null, window_start: iso(form.window_start), window_end: iso(form.window_end) }) }); setForm(BLANK_CHANGE); await load(); } catch (err) { setError(err.message); } }}>
        <div><h2>Plan a change</h2><p>Link the ticket and endpoints it touches, and the window it may run in.</p></div>
        <label>Title<input required minLength={2} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></label>
        <label>Risk<select value={form.risk} onChange={(e) => setForm({ ...form, risk: e.target.value })}>{["low", "medium", "high"].map((r) => <option key={r}>{r}</option>)}</select></label>
        <label>Impact<select value={form.impact} onChange={(e) => setForm({ ...form, impact: e.target.value })}>{["low", "medium", "high"].map((r) => <option key={r}>{r}</option>)}</select></label>
        <label>Implementation plan<textarea rows={2} value={form.plan} onChange={(e) => setForm({ ...form, plan: e.target.value })} /></label>
        <label>Rollback plan{form.risk === "high" ? " (required for high risk)" : ""}<textarea rows={2} value={form.rollback_plan} onChange={(e) => setForm({ ...form, rollback_plan: e.target.value })} /></label>
        <label>Linked ticket<select value={form.ticket_id} onChange={(e) => setForm({ ...form, ticket_id: e.target.value })}><option value="">None</option>{tickets.slice(0, 100).map((t) => <option key={t.id} value={t.id}>#{t.id} {t.title}</option>)}</select></label>
        <label>Endpoints<select multiple value={form.device_ids.map(String)} onChange={(e) => setForm({ ...form, device_ids: [...e.target.selectedOptions].map((o) => Number(o.value)) })}>{devices.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}</select></label>
        {form.device_ids.length > 0 && <DeviceImpact api={api} deviceIds={form.device_ids} title="Before you plan this" />}
        <label>Window start<input type="datetime-local" value={form.window_start} onChange={(e) => setForm({ ...form, window_start: e.target.value })} /></label>
        <label>Window end<input type="datetime-local" value={form.window_end} onChange={(e) => setForm({ ...form, window_end: e.target.value })} /></label>
        <button className="ops-button primary" type="submit">Create change</button>
      </form>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Knowledge suggestions on a ticket                                   */
/* ------------------------------------------------------------------ */

export function KnowledgeSuggestions({ api, ticketId, canEdit }) {
  const [items, setItems] = useState([]);
  async function load() { try { setItems(await api(`/v1/knowledge/suggest?ticket_id=${ticketId}`)); } catch { setItems([]); } }
  useEffect(() => { load(); }, [ticketId]);
  if (!items.length) return null;
  return (
    <div className="kb-suggestions" aria-label="Suggested articles">
      <h3 className="text-xs text-slate-400 mb-1">Suggested knowledge</h3>
      <ul className="contact-list">{items.map((a) => <li key={a.id}><strong>{a.title}</strong><small>matches: {a.matched.join(", ")}</small>
        {a.linked ? <Status tone="good">linked</Status> : canEdit && <button className="ops-link" onClick={async () => { await api(`/v1/knowledge/tickets/${ticketId}/links/${a.id}`, { method: "POST" }); load(); }}>Link to ticket</button>}</li>)}</ul>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Event log and services viewer                                       */
/* ------------------------------------------------------------------ */

function rowsFrom(output) {
  const start = output.indexOf("[");
  if (start < 0) return null;
  try { const data = JSON.parse(output.slice(start, output.lastIndexOf("]") + 1)); return Array.isArray(data) ? data : null; } catch { return null; }
}

export function Diagnostics({ api, device, canWrite }) {
  const [query, setQuery] = useState({ kind: "events", log: "System", level: "error", count: 50 });
  const [run, setRun] = useState(null);
  const [filter, setFilter] = useState("");
  const [error, setError] = useState("");
  const alive = useRef(true);
  useEffect(() => { alive.current = true; setRun(null); return () => { alive.current = false; }; }, [device.id]);

  async function fetchNow(e) {
    e.preventDefault(); setError(""); setRun({ status: "pending" });
    try {
      const { run_id } = await api(`/v1/devices/${device.id}/diagnostics`, { method: "POST", body: JSON.stringify({ ...query, count: Number(query.count) }) });
      for (let i = 0; i < 90 && alive.current; i++) {
        const r = await api(`/v1/scripts/runs/${run_id}`);
        if (alive.current) setRun(r);
        if (!["pending", "running", "cancelling"].includes(r.status)) return;
        await new Promise((resolve) => setTimeout(resolve, 2000));
      }
    } catch (err) { setError(err.message); setRun(null); }
  }

  const done = run && !["pending", "running", "cancelling"].includes(run.status);
  const rows = done ? rowsFrom(run.output || "") : null;
  const shown = rows?.filter((r) => !filter || JSON.stringify(r).toLowerCase().includes(filter.toLowerCase()));
  const isEvents = query.kind === "events";
  return (
    <section className="card ops-section" aria-label="Event log and services">
      <h3 className="ops-section-title">Event log and services</h3>
      <p className="ops-muted">Read through a signed, recorded job. Event logs can hold sensitive data, so only admins and managers can read them.</p>
      {error && <p role="alert">{error}</p>}
      {canWrite && <form className="inline-fields" onSubmit={fetchNow}>
        <label>View<select value={query.kind} onChange={(e) => { setQuery({ ...query, kind: e.target.value }); setRun(null); }}><option value="events">Event log</option><option value="services">Services</option>{(device.os || "").toLowerCase().startsWith("windows") && <option value="gpo">Group Policy applied</option>}</select></label>
        {isEvents && <><label>Log<select value={query.log} onChange={(e) => setQuery({ ...query, log: e.target.value })}>{["System", "Application", "Security"].map((v) => <option key={v}>{v}</option>)}</select></label>
          <label>Level<select value={query.level} onChange={(e) => setQuery({ ...query, level: e.target.value })}><option value="critical">Critical only</option><option value="error">Errors and worse</option><option value="warning">Warnings and worse</option></select></label>
          <label>Entries<input type="number" min="1" max="200" value={query.count} onChange={(e) => setQuery({ ...query, count: e.target.value })} /></label></>}
        <button className="ops-button primary" type="submit">Read from endpoint</button>
      </form>}
      {run && !done && <p className="ops-muted" role="status">Waiting for the agent ({run.status})…</p>}
      {done && !rows && <pre className="terminal-replay">{run.output || "No output."}</pre>}
      {rows && <><label>Filter results<input value={filter} onChange={(e) => setFilter(e.target.value)} /></label>
        {shown.length ? <DataTable columns={isEvents ? ["Time", "Level", "Source", "Message"] : ["Service", "State", "Start type"]}>
          {shown.slice(0, 300).map((r, i) => isEvents
            ? <tr key={i}><td><small>{when(r.time)}</small></td><td>{r.level}</td><td>{r.source}<small>ID {r.id}</small></td><td><small>{r.message}</small></td></tr>
            : <tr key={i}><td><strong>{r.display}</strong><small>{r.name}</small></td><td><Status tone={r.state === "Running" ? "good" : "neutral"}>{r.state}</Status></td><td>{r.start}</td></tr>)}
        </DataTable> : <Empty title="Nothing matched">No entries for this selection.</Empty>}</>}
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* Embedded remote desktop (MeshCentral)                               */
/* ------------------------------------------------------------------ */

export function FileChecksums({ api, sessionId }) {
  const [rows, setRows] = useState([]);
  const [path, setPath] = useState("");
  const [error, setError] = useState("");
  const waiting = rows.some((r) => r.status === "waiting");
  useEffect(() => {
    if (!waiting) return;
    const timer = setInterval(() => { api(`/v1/remote/${sessionId}/checksums`).then(setRows).catch(() => {}); }, 4000);
    return () => clearInterval(timer);
  }, [api, sessionId, waiting]);
  async function add(e) {
    e.preventDefault();
    setError("");
    try { setRows(await api(`/v1/remote/${sessionId}/checksums`, { method: "POST", body: JSON.stringify({ path }) })); setPath(""); }
    catch (err) { setError(err.message); }
  }
  return <div aria-label="File checksums" style={{ display: "grid", gap: 8 }}>
    <form className="inline-fields" onSubmit={add}>
      <label>Record a checksum for a file you moved<input value={path} required maxLength={500} placeholder="Full path on the computer, e.g. C:\Temp\setup.msi" onChange={(e) => setPath(e.target.value)} /></label>
      <button className="ops-button" type="submit">Get SHA-256</button>
    </form>
    {rows.map((r, n) => <p key={n} className="ops-muted" style={{ overflowWrap: "anywhere" }}>{r.path}: {r.status === "done" ? <code>{r.sha256}</code> : r.status === "failed" ? "the computer could not read this file" : "waiting for the computer…"}</p>)}
    {error && <p className="ops-muted" role="alert">{error}</p>}
  </div>;
}

export function RemoteDesktop({ api, device, canWrite, isAdmin }) {
  const [session, setSession] = useState(null);
  const [node, setNode] = useState(device.remote_node_id || "");
  const [note, setNote] = useState("");
  const [big, setBig] = useState(false);
  useEffect(() => { setSession(null); setNode(device.remote_node_id || ""); }, [device.id]);
  async function open(kind = "kvm") {
    setNote("");
    try { setSession(await api(`/v1/remote/devices/${device.id}/remote-session`, { method: "POST", body: JSON.stringify({ kind, provider: "meshcentral" }) })); }
    catch (e) { setNote(e.message); }
  }
  async function end() {
    try { if (session) await api(`/v1/remote/${session.session_id}/end`, { method: "POST" }); }
    catch (e) { if (session?.new_tab) { setNote(e.message); return; } }
    setSession(null);
  }
  return (
    <section className="card ops-section" aria-label="Remote desktop">
      <div className="ops-toolbar"><div><h3 className="ops-section-title">Remote desktop</h3>
        <p className="ops-muted">The endpoint's screen inside ProofOS through MeshCentral. Needs the same approval as the terminal; MeshCentral records the session.</p></div>
        {canWrite && (session ? <span className="ops-head-actions">{!session.new_tab && <button className="ops-button" onClick={() => setBig(!big)}>{big ? "Smaller" : "Larger"}</button>}<button className="ops-button" onClick={end}>End session</button></span>
          : <span className="ops-head-actions"><button className="ops-button primary" onClick={() => open("kvm")}>Open desktop</button><button className="ops-button" onClick={() => open("files")}>Files</button></span>)}
      </div>
      {note && <p className="ops-muted" role="status">{note}</p>}
      {session?.note && <p className="ops-muted">{session.note}</p>}
      {session?.new_tab && session.kind === "files" && <FileChecksums api={api} sessionId={session.session_id} />}
      {session?.connect_url && session.new_tab && <p><a className="ops-button primary" href={session.connect_url} target="_blank" rel="noopener noreferrer">{session.kind === "files" ? "Open files" : "Open the screen"}</a></p>}
      {session?.connect_url && !session.new_tab && <iframe title={`Remote desktop of ${device.hostname}`} src={session.connect_url} className={`remote-desktop ${big ? "large" : ""}`} allow="clipboard-read; clipboard-write; fullscreen" referrerPolicy="no-referrer" />}
      {isAdmin && <form className="inline-fields" onSubmit={async (e) => { e.preventDefault(); try { await api(`/v1/remote/devices/${device.id}/node`, { method: "PUT", body: JSON.stringify({ remote_node_id: node.trim() }) }); setNote("MeshCentral node linked."); } catch (err) { setNote(err.message); } }}>
        <label>MeshCentral node id<input value={node} onChange={(e) => setNode(e.target.value)} placeholder="node//…" /></label>
        <button className="ops-button" type="submit">Link node</button></form>}
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* Custom dashboards                                                   */
/* ------------------------------------------------------------------ */

const PANEL_TYPES = [["fleet", "Fleet count"], ["query_count", "Log/trace search count"], ["metric", "Metric chart"], ["monitors", "Monitor status"]];
const FLEET_STATS = [["online", "Endpoints online"], ["offline", "Endpoints offline"], ["open_alerts", "Open alerts"], ["critical_alerts", "Critical alerts"], ["non_compliant", "Non-compliant endpoints"], ["reboot_required", "Reboot required"]];
const BLANK_PANEL = { type: "fleet", title: "", stat: "online", query: "severity:error", name: "", service: "", minutes: 60 };

function PanelView({ panel }) {
  const d = panel.data || {};
  if (d.error) return <p role="alert">{d.error}</p>;
  if (panel.type === "fleet" || panel.type === "query_count") return <p className="dash-number">{d.count}</p>;
  if (panel.type === "monitors") {
    const s = d.by_status || {};
    return <p className="dash-split">{["ok", "warning", "critical", "unknown"].map((k) => <span key={k}><Status tone={toneOf(k)}>{k}</Status> {s[k] || 0}</span>)}</p>;
  }
  const pts = d.points || [];
  if (!pts.length) return <p className="ops-muted">No samples yet.</p>;
  const max = Math.max(1, ...pts.map((p) => p.max));
  const path = pts.map((p, i) => `${i ? "L" : "M"}${(i / Math.max(1, pts.length - 1)) * 300},${90 - (p.avg / max) * 80}`).join(" ");
  return <><svg viewBox="0 0 300 95" className="metric-chart" role="img" aria-label={`${panel.title} over time`}><path d={path} fill="none" stroke="currentColor" strokeWidth="2" /></svg><small>latest {pts[pts.length - 1].avg}</small></>;
}

export function DashboardsPage({ api, canWrite }) {
  const [boards, setBoards] = useState([]);
  const [current, setCurrent] = useState(null);
  const [view, setView] = useState(null);
  const [draft, setDraft] = useState(BLANK_PANEL);
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  async function loadBoards(select) {
    try { const rows = await api("/v1/dashboards"); setBoards(rows); const pick = rows.find((b) => b.id === select) || rows[0] || null; setCurrent(pick); } catch (e) { setError(e.message); }
  }
  async function loadData() { if (!current) { setView(null); return; } try { setView(await api(`/v1/dashboards/${current.id}/data`)); } catch (e) { setError(e.message); } }
  useEffect(() => { loadBoards(); }, []);
  useEffect(() => { loadData(); const t = setInterval(loadData, 30000); return () => clearInterval(t); }, [current?.id, current?.panels?.length]);
  async function save(panels, label = current.name) {
    setError("");
    try { const b = await api(`/v1/dashboards/${current.id}`, { method: "PUT", body: JSON.stringify({ name: label, panels }) }); await loadBoards(b.id); } catch (e) { setError(e.message); }
  }
  function panelFrom(d) {
    const base = { type: d.type, title: d.title || PANEL_TYPES.find(([k]) => k === d.type)[1] };
    if (d.type === "fleet") return { ...base, stat: d.stat };
    if (d.type === "query_count") return { ...base, query: d.query, minutes: Number(d.minutes) };
    if (d.type === "metric") return { ...base, name: d.name, service: d.service, minutes: Number(d.minutes) };
    return base;
  }
  return (
    <div className="ops-page">
      <PageHead eyebrow="Dashboards" title="Build the view your team watches." description="Combine fleet counts, log and trace searches, metric charts and monitor status. Panels refresh every 30 seconds." />
      {error && <p role="alert">{error}</p>}
      <div className="ops-toolbar">
        <div className="segmented" role="group" aria-label="Dashboards">{boards.map((b) => <button key={b.id} aria-pressed={current?.id === b.id} onClick={() => setCurrent(b)}>{b.name}</button>)}</div>
        {canWrite && <form className="ops-head-actions" onSubmit={async (e) => { e.preventDefault(); try { const b = await api("/v1/dashboards", { method: "POST", body: JSON.stringify({ name, panels: [] }) }); setName(""); await loadBoards(b.id); } catch (err) { setError(err.message); } }}>
          <input aria-label="New dashboard name" required value={name} onChange={(e) => setName(e.target.value)} placeholder="New dashboard name" /><button className="ops-button" type="submit">Create dashboard</button></form>}
      </div>
      {!boards.length && <Empty title="No dashboards yet">Create one, then add panels.</Empty>}
      {view && <div className="dash-grid">{view.panels.map((p, i) => <div key={i} className="card dash-panel" aria-label={p.title}>
        <div className="ops-toolbar"><strong>{p.title}</strong>{canWrite && <button className="ops-link" onClick={() => save(current.panels.filter((_, j) => j !== i))}>Remove</button>}</div>
        <PanelView panel={p} /></div>)}</div>}
      {current && canWrite && <form className="card inline-fields" aria-label="Add panel" onSubmit={(e) => { e.preventDefault(); save([...current.panels, panelFrom(draft)]); setDraft(BLANK_PANEL); }}>
        <label>Panel<select value={draft.type} onChange={(e) => setDraft({ ...draft, type: e.target.value })}>{PANEL_TYPES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>
        <label>Title<input value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} placeholder="optional" /></label>
        {draft.type === "fleet" && <label>Count<select value={draft.stat} onChange={(e) => setDraft({ ...draft, stat: e.target.value })}>{FLEET_STATS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select></label>}
        {draft.type === "query_count" && <label>Search<input value={draft.query} onChange={(e) => setDraft({ ...draft, query: e.target.value })} /></label>}
        {draft.type === "metric" && <><label>Metric name<input required value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} placeholder="http.server.duration" /></label>
          <label>Service<input value={draft.service} onChange={(e) => setDraft({ ...draft, service: e.target.value })} placeholder="optional" /></label></>}
        {(draft.type === "metric" || draft.type === "query_count") && <label>Minutes<input type="number" min="5" value={draft.minutes} onChange={(e) => setDraft({ ...draft, minutes: e.target.value })} /></label>}
        <button className="ops-button primary" type="submit">Add panel</button>
      </form>}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* First-run setup guide                                               */
/* ------------------------------------------------------------------ */

export function SetupGuide({ api, orgId, features, devices, customers, tickets, users, onNavigate, standalone = false, dataPhase = "ready", onRetry }) {
  const [extra, setExtra] = useState(null);
  const [extraError, setExtraError] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const hideKey = `proofos_setup_hidden_${orgId}`;
  const [hidden, setHidden] = useState(() => { try { return localStorage.getItem(hideKey) === "1"; } catch { return false; } });
  const [showAll, setShowAll] = useState(false);
  useEffect(() => {
    let active = true;
    async function refresh() {
      const [monitors, connections] = await Promise.allSettled([
        api("/v1/monitor/definitions", { signal: AbortSignal.timeout(12000) }),
        api(`/v1/integrations/connections?org_id=${orgId}`, { signal: AbortSignal.timeout(12000) }),
      ]);
      if (!active) return;
      if (monitors.status === "fulfilled" && Array.isArray(monitors.value) && connections.status === "fulfilled" && Array.isArray(connections.value)) {
        setExtra({ monitors: monitors.value.length > 0, connections: connections.value.some((connection) => connection.enabled) });
        setExtraError(false);
      } else {
        setExtraError(true);
      }
    }
    refresh();
    const timer = setInterval(refresh, 30000);
    return () => { active = false; clearInterval(timer); };
  }, [api, orgId, attempt]);
  if (hidden && !standalone) return null;
  if (dataPhase !== "ready" || !extra) {
    const failed = dataPhase === "error" || extraError;
    return <section className="card setup-guide" aria-label="Setup guide">
      <h2>Set up ProofOS</h2>
      {failed ? <p role="alert">Could not load setup progress. <button className="ops-button" type="button" onClick={() => {
        setExtraError(false);
        setAttempt((n) => n + 1);
        onRetry?.();
      }}>Retry setup progress</button></p> : <p className="ops-muted" role="status">Loading setup progress…</p>}
    </section>;
  }
  const steps = [
    ["devices", "Register your first endpoint", "Give a server or laptop an identity in ProofOS.", devices.length > 0],
    ["devices", "Install the agent", "Open the endpoint and choose Get install command.", devices.some((d) => d.agent_version)],
    ["monitor", "Add a monitor", "Ping, port, HTTP or SNMP check, with alerts on failure.", extra.monitors],
    ["integrations", "Connect alerts and data", "Use an included inbound connection such as Grafana, a metrics webhook or OpenTelemetry.", extra.connections],
    ["tickets", "Create your first ticket", "Track an incident or a maintenance task.", tickets.length > 0],
    ...(features?.psa ? [["customers", "Add your first customer", "Group endpoints, tickets and billing by client.", (customers || []).length > 0]] : []),
  ];
  const done = steps.filter((s) => s[3]).length;
  const next = steps.find((s) => !s[3]);
  const invited = users.length > 1;
  const allSteps = [...steps, ["admin", "Invite a teammate", "Optional. Add someone when you’re ready to share this workspace.", invited]];
  // On the Overview only the next step shows, so the dashboard stays on the first screen.
  const compact = !standalone && !showAll;
  const visibleSteps = allSteps.map((step, i) => [...step, i + 1]).filter((step) => !compact || (next ? step[1] === next[1] : !step[3]));
  return (
    <section className="card setup-guide" aria-label="Setup guide">
      <div className="ops-toolbar">
        <div><h2>{next ? "Set up ProofOS" : "Workspace setup complete"}</h2>
          <p className="ops-muted">{done} of {steps.length} done.{next && ` Next: ${next[1].toLowerCase()}.`}</p></div>
        {!standalone && <button className="ops-link" onClick={() => { setHidden(true); try { localStorage.setItem(hideKey, "1"); } catch { /* private mode */ } }}>Hide guide</button>}
      </div>
      <div className="setup-progress" role="progressbar" aria-valuemin={0} aria-valuemax={steps.length} aria-valuenow={done}><i style={{ width: `${(done / steps.length) * 100}%` }} /></div>
      <ol className="setup-steps">{visibleSteps.map(([view, title, hint, ok, number]) => <li key={title} className={ok ? "done" : next?.[1] === title ? "next" : ""}>
        <span className="setup-mark" aria-hidden="true">{ok ? "✓" : number}</span>
        <span><strong>{title}</strong><small>{hint}</small></span>
        {!ok && <button className={next?.[1] === title ? "ops-button primary" : "ops-button"} onClick={() => onNavigate(view)}>{next?.[1] === title ? "Start" : title === "Invite a teammate" ? "Invite" : "Go"}</button>}
      </li>)}</ol>
      {!standalone && <button type="button" className="ops-link" aria-expanded={showAll} onClick={() => setShowAll(!showAll)}>{showAll ? "Show only the next step" : `Show all ${allSteps.length} steps`}</button>}
    </section>
  );
}
