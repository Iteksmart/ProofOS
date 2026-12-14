import React, { useEffect, useState } from "react";
import { DataTable, Empty, Metrics, PageHead, Status } from "./Operations";
import { relative } from "./shared";

const SEV = { high: "bad", medium: "warn", low: "neutral", info: "neutral" };
const ST = { open: "bad", contained: "warn", closed: "good", false_positive: "neutral" };
const ACTION = { kill_process: "Stop the program", block_ip: "Block the internet address", disable_account: "Disable the account", isolate: "Isolate from the network",
  undo_block_ip: "Unblock the address", undo_disable_account: "Re-enable the account", undo_isolate: "Restore network access" };
const RSTATUS = { proposed: "proposed", awaiting_approval: "waiting for approval", queued: "sent to the agent", running: "running", success: "done", failed: "failed", denied: "denied", undone: "undone" };
const detail = (a, p) => ({ kill_process: () => `${p.name} (process ${p.pid})`, block_ip: () => p.ip, disable_account: () => p.user, isolate: () => `restores itself after ${Math.round((p.ttl_s || 3600) / 60)} minutes` }[a]?.() || "");

export function DefencePage({ api, canWrite, isAdmin }) {
  const [data, setData] = useState(null);
  const [open, setOpen] = useState(null);
  const [full, setFull] = useState(null);
  const [error, setError] = useState("");
  const load = () => api("/v1/defence").then(setData).catch((e) => setError(e.message));
  const loadOpen = (id) => api(`/v1/defence/incidents/${id}`).then(setFull).catch((e) => setError(e.message));
  useEffect(() => { load(); const t = setInterval(() => { load(); if (open) loadOpen(open); }, 15000); return () => clearInterval(t); }, [open]);
  if (!data) return <div className="ops-page"><p className="ops-muted">{error || "Loading…"}</p></div>;
  const t = data.totals;
  const toggle = (id) => { if (open === id) { setOpen(null); setFull(null); } else { setOpen(id); setFull(null); loadOpen(id); } };
  return (
    <div className="ops-page">
      <PageHead eyebrow="Governance" title="Threat defence" description="Agents report what runs, what connects and what changes on each endpoint. Fixed rules spot attack patterns without any AI; Nemotron then gives a second opinion and suggests how to stop it. Containment steps wait for a person's approval, except a few low-impact steps on ordinary workstations when the rules and Nemotron both agree it is very likely an attack and you have turned that on." />
      {error && <p role="alert">{error}</p>}
      <Metrics items={[["Open incidents", t.open, `${t.high} high severity`], ["Contained", t.contained, "Stopped by a response"], ["Events recorded", t.events, "Kept 30 days"],
        ["Automatic response", data.policy.auto_response ? "On" : "Off", data.policy.auto_response ? "Workstations only, guardrails on" : "Every step needs approval"]]} />
      <Policy api={api} policy={data.policy} isAdmin={isAdmin} onSaved={load} />
      {data.incidents.length ? <DataTable columns={["Endpoint", "What happened", "Severity", "Status", ""]}>{data.incidents.map((i) => <React.Fragment key={i.id}>
        <tr><td><strong>{i.hostname}</strong><small>{relative(i.last_event_at)}</small></td>
          <td>{i.title.replace(`${i.hostname}: `, "")}<small>{Math.round(i.confidence * 100)}% sure from the rules{i.analysis_engine ? " · Nemotron agrees: " + (i.analysis ? "see analysis" : "") : ""}</small></td>
          <td><Status tone={SEV[i.severity]}>{i.severity}</Status></td><td><Status tone={ST[i.status]}>{i.status.replace("_", " ")}</Status></td>
          <td><button className="ops-link" onClick={() => toggle(i.id)}>{open === i.id ? "Close" : "Investigate"}</button></td></tr>
        {open === i.id && <tr><td colSpan={5}>{full ? <Incident api={api} inc={full} canWrite={canWrite} reload={() => { loadOpen(i.id); load(); }} /> : <p className="ops-muted">Loading…</p>}</td></tr>}
      </React.Fragment>)}</DataTable> : <Empty title="No incidents">Nothing suspicious has been reported. Agents on version 2.7 or later send security telemetry.</Empty>}
    </div>
  );
}

function Policy({ api, policy, isAdmin, onSaved }) {
  const [p, setP] = useState({ ...policy, confirm_notice: false });
  const [note, setNote] = useState("");
  const [show, setShow] = useState(false);
  useEffect(() => setP({ ...policy, confirm_notice: false }), [policy]);
  async function save(e) {
    e.preventDefault(); setNote("");
    try { await api("/v1/defence/policy", { method: "PUT", body: JSON.stringify(p) }); setNote("Saved."); onSaved(); } catch (x) { setNote(x.message); }
  }
  const needs = (p.detail && !policy.detail) || (p.auto_response && !policy.auto_response);
  return <section className="card ops-section" aria-label="Defence settings">
    <div className="ops-toolbar"><h2 className="ops-section-title" style={{ flex: 1 }}>Settings</h2><button className="ops-link" onClick={() => setShow(!show)}>{show ? "Hide" : "Show"}</button></div>
    {show && <form onSubmit={save}>
      <label className="check-inline"><input type="checkbox" disabled={!isAdmin} checked={p.enabled} onChange={(e) => setP({ ...p, enabled: e.target.checked })} />Collect security telemetry from agents</label>
      <label className="check-inline"><input type="checkbox" disabled={!isAdmin} checked={p.logins} onChange={(e) => setP({ ...p, logins: e.target.checked })} />Watch failed sign-ins</label>
      <label className="check-inline"><input type="checkbox" disabled={!isAdmin} checked={p.detail} onChange={(e) => setP({ ...p, detail: e.target.checked })} />Detailed capture: record the commands programs start with (passwords and keys masked first)</label>
      <label className="check-inline"><input type="checkbox" disabled={!isAdmin} checked={p.auto_response} onChange={(e) => setP({ ...p, auto_response: e.target.checked })} />Automatic response: stop a program, block an address or disable a new login, only on workstations, only when the rules and Nemotron both say attack. Servers and isolation always need a person.</label>
      <label className="field"><span>Extra files or folders to watch for changes (one per line)</span><textarea className="field-input" rows={2} disabled={!isAdmin} value={p.watch_paths.join("\n")} onChange={(e) => setP({ ...p, watch_paths: e.target.value.split("\n").map((x) => x.trim()).filter(Boolean) })} /></label>
      {needs && <div className="ops-note"><p>{policy.notice_text}</p><label className="check-inline"><input type="checkbox" checked={p.confirm_notice} onChange={(e) => setP({ ...p, confirm_notice: e.target.checked })} />I have told the people whose devices are monitored (have a lawyer check the wording for your country)</label></div>}
      {policy.notice_by && <small className="ops-muted">Staff notice confirmed by {policy.notice_by}.</small>}
      {isAdmin ? <button className="ops-button primary">Save</button> : <small className="ops-muted">Only admins can change these.</small>}{note && <small role="status"> {note}</small>}
    </form>}
  </section>;
}

function Incident({ api, inc, canWrite, reload }) {
  const [note, setNote] = useState("");
  const act = async (path, msg) => { setNote(""); try { await api(path, { method: "POST", body: "{}" }); setNote(msg); reload(); } catch (e) { setNote(e.message); } };
  return <div className="lead-detail">
    {inc.analysis ? <><p className="ops-eyebrow">Nemotron's reading (advice only)</p><p>{inc.analysis}</p></> : <p className="ops-muted">No second opinion yet: the rules alone raised this. {canWrite && <button className="ops-link" onClick={() => act(`/v1/defence/incidents/${inc.id}/analyse`, "Analysed.")}>Ask Nemotron now</button>}</p>}
    <p className="ops-muted">Signals: {inc.rules.map((r) => `${r.rule.replace(/_/g, " ")} (${Math.round(r.confidence * 100)}%)`).join(" · ")}</p>
    <h3 className="ops-section-title">Stopping it</h3>
    {inc.responses.length ? <DataTable columns={["Step", "Target", "State", ""]}>{inc.responses.map((r) => <tr key={r.id}>
      <td><strong>{ACTION[r.action] || r.action}</strong>{r.mode === "auto" && <small><Status tone="warn">done automatically</Status></small>}</td><td className="font-mono"><small>{detail(r.action, r.params)}</small></td>
      <td><Status tone={r.status === "success" ? "good" : ["failed", "denied"].includes(r.status) ? "bad" : "neutral"}>{RSTATUS[r.status] || r.status}</Status>{r.result && <small>{r.result}</small>}</td>
      <td>{canWrite && r.status === "proposed" && <button className="ops-button primary" onClick={() => act(`/v1/defence/responses/${r.id}/request`, "Approval requested: see Approvals.")}>Request approval</button>}
        {canWrite && r.status === "success" && ["block_ip", "disable_account", "isolate"].includes(r.action) && <button className="ops-link" onClick={() => act(`/v1/defence/responses/${r.id}/undo`, "Undo sent to the agent.")}>Undo</button>}</td></tr>)}</DataTable>
      : <p className="ops-muted">No steps proposed yet. {canWrite && <button className="ops-link" onClick={() => act(`/v1/defence/incidents/${inc.id}/propose`, "Steps worked out from the evidence.")}>Work out the steps</button>}</p>}
    <h3 className="ops-section-title">Evidence</h3>
    <DataTable columns={["When", "What", "Signal"]}>{inc.events.map((e) => <tr key={e.id}><td><small>{relative(e.at)}</small></td><td>{e.summary}{e.plain && <small>{e.plain}</small>}<small className="font-mono">{[e.data.exe, e.data.rip && `${e.data.rip}:${e.data.rport}`, e.data.path, e.data.cmdline].filter(Boolean).join(" · ").slice(0, 200)}</small></td>
      <td><Status tone={SEV[e.severity]}>{e.rule.replace(/_/g, " ") || e.kind}</Status></td></tr>)}</DataTable>
    {canWrite && inc.status === "open" && <div className="ops-toolbar"><button className="ops-link" onClick={async () => { await api(`/v1/defence/incidents/${inc.id}/close`, { method: "POST", body: JSON.stringify({ resolution: "false_positive" }) }); reload(); }}>Not an attack (false positive)</button>
      <button className="ops-link" onClick={async () => { await api(`/v1/defence/incidents/${inc.id}/close`, { method: "POST", body: JSON.stringify({ resolution: "closed" }) }); reload(); }}>Close: dealt with</button></div>}
    {note && <p role="status" className="ops-muted">{note}</p>}
  </div>;
}
