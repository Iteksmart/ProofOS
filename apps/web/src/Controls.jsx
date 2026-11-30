import React, { useEffect, useRef, useState } from "react";
import { DataTable, Empty, Metrics, PageHead, Status } from "./Operations";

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
          <Status tone={replay.recording_complete ? "good" : "warn"}>{replay.recording_complete ? "complete, hash matches" : "truncated"}</Status>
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
  const [mute, setMute] = useState({ device_id: "", reason: "", minutes: 60 });
  const [error, setError] = useState("");
  async function load() {
    try { setRows(await api("/v1/monitor/definitions")); setMutes(await api("/v1/monitor/mutes")); } catch (e) { setError(e.message); }
  }
  useEffect(() => { load(); const t = setInterval(load, 20000); return () => clearInterval(t); }, []);
  async function act(fn) { setError(""); try { await fn(); await load(); } catch (e) { setError(e.message); } }
  const host = (id) => devices.find((d) => d.id === id)?.hostname || "—";
  const target = (m) => (m.kind === "http" ? m.url : m.kind === "snmp" ? `${m.host} ${m.snmp_oid}` : `${m.host}${m.port ? `:${m.port}` : ""}`);
  const failing = rows.filter((m) => m.last_status === "critical").length;
  return (
    <section className="card ops-section" aria-label="Monitors">
      <div className="ops-toolbar"><div><h2>Monitors</h2><p className="ops-muted">ICMP ping, TCP ports, HTTP and SNMP polled on a schedule. One alert per monitor, counted on repeats, closed automatically on recovery. Cloud-metadata addresses are blocked.</p></div></div>
      {error && <p role="alert">{error}</p>}
      <Metrics items={[["Monitors", rows.length, `${rows.filter((m) => m.enabled).length} enabled`], ["Failing", failing, failing ? "See below" : "All passing or pending"],
        ["Active mutes", mutes.filter((m) => m.active).length, `${mutes.reduce((n, m) => n + m.suppressed, 0)} alerts suppressed`]]} />
      {rows.length ? <DataTable columns={["Monitor", "Target", "Status", "Last result", ""]}>
        {rows.map((m) => <tr key={m.id}>
          <td><strong>{m.name}</strong><small>{m.kind.toUpperCase()} · every {m.interval_s}s · {m.run_from === "agent" ? "from agent " : ""}{host(m.device_id)}</small></td>
          <td className="font-mono text-xs">{target(m)}</td>
          <td><Status tone={toneOf(m.last_status)}>{m.last_status}</Status>{m.consecutive_failures > 0 && <small>{m.consecutive_failures} consecutive failures</small>}</td>
          <td><small>{m.last_detail || "not run yet"}{m.last_latency_ms ? ` · ${m.last_latency_ms} ms` : ""}{m.last_value ? ` · value ${m.last_value}` : ""}</small><small>{when(m.last_run_at)}</small></td>
          <td className="text-xs">{canWrite && <>{m.run_from !== "agent" && <button className="ops-link" onClick={() => act(() => api(`/v1/monitor/definitions/${m.id}/run`, { method: "POST" }))}>Run now</button>}{" "}
            <button className="ops-link" onClick={() => { if (window.confirm(`Delete monitor ${m.name}?`)) act(() => api(`/v1/monitor/definitions/${m.id}`, { method: "DELETE" })); }}>Delete</button></>}</td>
        </tr>)}
      </DataTable> : <Empty title="No monitors yet">Add a ping, port, HTTP or SNMP monitor below.</Empty>}
      {canWrite && <form className="inline-fields monitor-form" onSubmit={(e) => { e.preventDefault(); act(async () => {
        const body = { ...form, device_id: form.device_id ? Number(form.device_id) : null, port: Number(form.port || 0), interval_s: Number(form.interval_s), threshold_ms: Number(form.threshold_ms || 0), failures_to_alert: Number(form.failures_to_alert) };
        await api("/v1/monitor/definitions", { method: "POST", body: JSON.stringify(body) }); setForm(BLANK_MONITOR); }); }}>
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
        <button className="ops-button primary" type="submit">Add monitor</button>
      </form>}
      <h3 className="ops-section-title mt-4">Maintenance windows</h3>
      {mutes.length ? <ul className="contact-list">{mutes.slice(0, 6).map((m) => <li key={m.id}><strong>{m.reason}</strong>
        <small>{host(m.device_id)}{m.kind ? ` · ${m.kind}` : " · all alerts"} · until {when(m.ends_at)} · {m.suppressed} suppressed</small>
        <Status tone={m.active ? "warn" : "neutral"}>{m.active ? "active" : "ended"}</Status>
        {canWrite && m.active && <button className="ops-link" onClick={() => act(() => api(`/v1/monitor/mutes/${m.id}/end`, { method: "POST" }))}>End now</button>}</li>)}</ul>
        : <p className="ops-muted">No maintenance windows.</p>}
      {canWrite && <form className="inline-fields" onSubmit={(e) => { e.preventDefault(); act(async () => {
        await api("/v1/monitor/mutes", { method: "POST", body: JSON.stringify({ device_id: mute.device_id ? Number(mute.device_id) : null, reason: mute.reason, minutes: Number(mute.minutes) }) });
        setMute({ device_id: "", reason: "", minutes: 60 }); }); }}>
        <label>Endpoint<select value={mute.device_id} onChange={(e) => setMute({ ...mute, device_id: e.target.value })}><option value="">All endpoints</option>{devices.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}</select></label>
        <label>Reason<input required minLength={3} value={mute.reason} onChange={(e) => setMute({ ...mute, reason: e.target.value })} placeholder="Firmware upgrade" /></label>
        <label>Minutes<input type="number" min="5" value={mute.minutes} onChange={(e) => setMute({ ...mute, minutes: e.target.value })} /></label>
        <button className="ops-button" type="submit">Start maintenance window</button>
      </form>}
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* Device security posture                                             */
/* ------------------------------------------------------------------ */

export function PosturePage({ api, canWrite, onOpenDevice }) {
  const [data, setData] = useState({ summary: {}, devices: [] });
  const [open, setOpen] = useState(null);
  const [error, setError] = useState("");
  async function load() { try { setData(await api("/v1/posture")); } catch (e) { setError(e.message); } }
  useEffect(() => { load(); }, []);
  const s = data.summary;
  return (
    <div className="ops-page">
      <PageHead eyebrow="Security posture" title="Which endpoints are safe to trust?" description="Disk encryption, firewall, antivirus, critical updates, reboots and agent currency, reported by the agent and evaluated on every inventory. Secure workspaces on a failing device are suspended automatically.">
        {canWrite && <button className="ops-button" onClick={async () => { setError(""); try { await api("/v1/posture/evaluate", { method: "POST" }); await load(); } catch (e) { setError(e.message); } }}>Re-evaluate all</button>}
      </PageHead>
      {error && <p role="alert">{error}</p>}
      <Metrics items={[["Compliant", s.compliant ?? 0, `of ${s.evaluated ?? 0} evaluated endpoints`], ["Non-compliant", s.non_compliant ?? 0, "Fail a required check"],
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
      </DataTable> : <Empty title="No endpoints yet">Posture appears once an agent reports its inventory.</Empty>}
    </div>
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

export function ChangesPage({ api, orgId, devices, tickets, claims }) {
  const [rows, setRows] = useState([]);
  const [form, setForm] = useState(BLANK_CHANGE);
  const [outcome, setOutcome] = useState({});
  const [error, setError] = useState("");
  const userId = Number(claims?.sub);
  const approver = ["admin", "manager"].includes(claims?.role);
  async function load() { try { setRows(await api(`/v1/changes?org_id=${orgId}`)); } catch (e) { setError(e.message); } }
  useEffect(() => { load(); }, []);
  async function move(c, status) {
    setError("");
    try { await api(`/v1/changes/${c.id}`, { method: "PATCH", body: JSON.stringify({ status, ...(outcome[c.id] ? { outcome_notes: outcome[c.id] } : {}) }) }); await load(); } catch (e) { setError(e.message); }
  }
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
            {c.conflicts?.length > 0 && <small className="text-warn">Conflicts with {c.conflicts.map((x) => `#${x.change_id}`).join(", ")}</small>}</td>
          <td><Status tone={c.risk === "high" ? "bad" : c.risk === "medium" ? "warn" : "neutral"}>{c.risk}</Status></td>
          <td><small>{c.window_start ? `${when(c.window_start)} → ${when(c.window_end)}` : "unscheduled"}</small></td>
          <td><Status tone={tone(c.status)}>{c.status.replace("_", " ")}</Status>{c.outcome_notes && <small>{c.outcome_notes}</small>}</td>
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
        <label>View<select value={query.kind} onChange={(e) => { setQuery({ ...query, kind: e.target.value }); setRun(null); }}><option value="events">Event log</option><option value="services">Services</option></select></label>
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
