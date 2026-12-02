import React, { useEffect, useRef, useState } from "react";
import { DataTable, Empty, PageHead, Status } from "./Operations";

/* Minimal, safe markdown: headings, lists, code blocks, inline code, bold. Text is escaped by React. */
function Md({ text }) {
  const blocks = String(text || "").split(/```/);
  return <div className="vybe-md">{blocks.map((b, i) => i % 2 ? <pre key={i} className="ops-code">{b.replace(/^[a-z]*\n/i, "")}</pre>
    : b.split("\n").map((line, j) => {
      const k = `${i}-${j}`;
      const inline = (s) => s.split(/(`[^`]+`|\*\*[^*]+\*\*)/).map((p, n) => p.startsWith("`") && p.endsWith("`") ? <code key={n}>{p.slice(1, -1)}</code>
        : p.startsWith("**") && p.endsWith("**") ? <strong key={n}>{p.slice(2, -2)}</strong> : p);
      if (/^#{1,4} /.test(line)) return <h4 key={k}>{inline(line.replace(/^#+ /, ""))}</h4>;
      if (/^\s*([-*]|\d+\.) /.test(line)) return <div key={k} className="vybe-li">{inline(line.replace(/^\s*([-*]) /, "• "))}</div>;
      return line.trim() ? <p key={k}>{inline(line)}</p> : null;
    }))}</div>;
}

const STARTERS = ["What needs my attention right now?", "Write this week's IT report for management", "Which backups are failing and why?",
  "What changed in the last 24 hours that could explain the open alerts?", "Plan a safe rollout of this month's Windows updates with a rollback plan",
  "Audit admin access and security posture across our endpoints"];

export function VybePage({ api, devices, canWrite, onOpenTicket, orgId }) {
  const [tab, setTab] = useState("chat");
  return (
    <div className="ops-page">
      <PageHead eyebrow="Assistant" title="Vybe" description="Your IT assistant. Vybe answers from this workspace's live alerts, tickets, endpoints, changes, backups and knowledge, cites what it used, and suggests next steps as buttons. It never runs anything by itself: commands that change an endpoint go through approval, and everything is recorded as proof."><img src="/vybe-mascot.webp" alt="Vybe, the iTechSmart AI assistant" className="vybe-mascot" width="150" height="157" /></PageHead>
      <div className="ops-toolbar" role="tablist">{[["chat", "Ask Vybe"], ["vault", "Command vault"], ["scripts", "Script helper"], ["walk", "Walkthroughs"], ["kb", "Knowledge from tickets"]].map(([k, l]) =>
        <button key={k} role="tab" aria-selected={tab === k} className={`ops-button ${tab === k ? "primary" : ""}`} onClick={() => setTab(k)}>{l}</button>)}</div>
      {tab === "chat" && <Chat api={api} devices={devices} canWrite={canWrite} onOpenTicket={onOpenTicket} orgId={orgId} />}
      {tab === "vault" && <Vault api={api} devices={devices} canWrite={canWrite} />}
      {tab === "scripts" && <Scripts api={api} canWrite={canWrite} orgId={orgId} />}
      {tab === "walk" && <Walkthroughs api={api} />}
      {tab === "kb" && <Knowledge api={api} canWrite={canWrite} />}
    </div>
  );
}

function Chat({ api, devices, canWrite, onOpenTicket, orgId }) {
  const [msgs, setMsgs] = useState(() => { try { return JSON.parse(sessionStorage.getItem("vybe.chat") || "[]"); } catch { return []; } });
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const end = useRef(null);
  useEffect(() => { try { sessionStorage.setItem("vybe.chat", JSON.stringify(msgs.slice(-30))); } catch { /* private mode */ } end.current?.scrollIntoView({ block: "end" }); }, [msgs]);
  async function send(text) {
    const question = (text ?? q).trim(); if (!question || busy) return;
    setQ(""); setBusy(true);
    const history = msgs.map((m) => ({ role: m.role, content: m.content }));
    setMsgs((m) => [...m, { role: "user", content: question }]);
    try { const r = await api("/v1/vybe/ask", { method: "POST", body: JSON.stringify({ question, history }) });
      setMsgs((m) => [...m, { role: "assistant", content: r.answer, actions: r.actions, engine: r.engine, facts: r.facts }]); }
    catch (e) { setMsgs((m) => [...m, { role: "assistant", content: `Sorry, that failed: ${e.message}`, actions: [] }]); }
    finally { setBusy(false); }
  }
  return (
    <section className="card ops-section vybe-chat" aria-label="Chat with Vybe">
      {!msgs.length && <div><p className="ops-muted">Ask about an outage, an endpoint, a report, an audit, a change or rollback, backups, tickets or a script. Try:</p>
        <div className="ops-toolbar">{STARTERS.map((s) => <button key={s} className="ops-link" onClick={() => send(s)}>{s}</button>)}</div></div>}
      {msgs.map((m, i) => <div key={i} className={`vybe-msg ${m.role}`}>
        <div className="vybe-who">{m.role === "assistant" && <img src="/vybe-avatar.webp" alt="" className="vybe-avatar" width="28" height="28" />}{m.role === "user" ? "You" : "Vybe"}{m.engine && m.engine !== "nemotron" && <small> · {m.engine}</small>}</div>
        <Md text={m.content} />
        {m.engine === "facts-only" && m.facts && <pre className="ops-code">{JSON.stringify({ alerts: m.facts.open_alerts?.length, tickets: m.facts.open_tickets?.length, offline: m.facts.endpoints?.not_online }, null, 1)}</pre>}
        {m.actions?.length > 0 && <div className="ops-toolbar">{m.actions.map((a, j) => <ActionButton key={j} a={a} api={api} devices={devices} canWrite={canWrite} onOpenTicket={onOpenTicket} orgId={orgId} />)}</div>}
      </div>)}
      {busy && <p className="ops-muted vybe-who" role="status"><img src="/vybe-avatar.webp" alt="" className="vybe-avatar vybe-thinking" width="28" height="28" />Vybe is looking at your workspace…</p>}
      <div ref={end} />
      <form className="ops-toolbar" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <textarea className="field-input" rows={2} value={q} placeholder="Ask Vybe… (Enter to send, Shift+Enter for a new line)" aria-label="Message to Vybe"
          onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} style={{ flex: 1 }} />
        <button className="ops-button primary" disabled={busy || !q.trim()}>Send</button>
        {msgs.length > 0 && <button type="button" className="ops-link" onClick={() => setMsgs([])}>New chat</button>}
      </form>
    </section>
  );
}

function ActionButton({ a, api, devices, canWrite, onOpenTicket, orgId }) {
  const [note, setNote] = useState("");
  const [deviceId, setDeviceId] = useState(a.device_id || "");
  if (a.type === "walkthrough") return <span className="ops-muted">See walkthrough: <strong>{a.title}</strong></span>;
  if (a.type === "ticket") return <span><button className="ops-button" disabled={!!note} onClick={async () => {
    try { const t = await api("/v1/tickets", { method: "POST", body: JSON.stringify({ org_id: orgId, title: a.title, priority: a.priority, body: "Opened from a Vybe suggestion." }) }); setNote(`Ticket #${t.id} opened`); onOpenTicket && onOpenTicket(t.id); }
    catch (e) { setNote(e.message); } }}>Open ticket: {a.title}</button>{note && <small> {note}</small>}</span>;
  const matching = devices.filter((d) => d.agent_version && (a.id.startsWith("win.") ? /^win/i.test(d.os || "") : a.id.startsWith("mac.") ? /mac|darwin/i.test(d.os || "") : !/^win|mac|darwin/i.test(d.os || "")));
  return <span className="vybe-action"><code title={a.command}>{a.id}</code>
    {!a.device_id && <select className="field-input" aria-label="Endpoint" value={deviceId} onChange={(e) => setDeviceId(Number(e.target.value))}><option value="">Endpoint…</option>{matching.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}</select>}
    {canWrite ? <button className="ops-button" disabled={!deviceId || !!note} onClick={async () => {
      try { const r = await api("/v1/vybe/commands/run", { method: "POST", body: JSON.stringify({ command_id: a.id, device_id: Number(deviceId) }) });
        setNote(r.run_id ? `Running (run #${r.run_id}); see the endpoint's command history` : `Approval #${r.approval_id} requested`); } catch (e) { setNote(e.message); } }}>
      {a.risk === "read" ? `Run ${a.title}${a.device ? ` on ${a.device}` : ""}` : `Request approval: ${a.title}${a.device ? ` on ${a.device}` : ""}`}</button> : <small>Ask an admin or manager to run this.</small>}
    {note && <small> {note}</small>}</span>;
}

function Vault({ api, devices, canWrite }) {
  const [os, setOs] = useState("windows");
  const [q, setQ] = useState("");
  const [list, setList] = useState([]);
  const [copied, setCopied] = useState("");
  useEffect(() => { const t = setTimeout(() => api(`/v1/vybe/commands?os=${os}&q=${encodeURIComponent(q)}`).then((r) => setList(r.commands)).catch(() => setList([])), 200); return () => clearTimeout(t); }, [os, q]);
  return (
    <section className="card ops-section" aria-label="Command vault">
      <p className="ops-muted">Reviewed commands. <Status tone="good">read</Status> only looks and runs straight away; <Status tone="warn">change</Status> alters the endpoint and needs an approval. Commands with &lt;placeholders&gt; are for the command console.</p>
      <div className="ops-toolbar"><select className="field-input" value={os} onChange={(e) => setOs(e.target.value)} aria-label="Operating system"><option value="windows">Windows</option><option value="linux">Linux</option><option value="macos">macOS</option></select>
        <input className="field-input" placeholder="Search: dns, disk, service, update…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search commands" /></div>
      {list.length ? <DataTable columns={["Command", "", ""]}>{list.map((c) => <tr key={c.id}>
        <td><strong>{c.title}</strong> <small>{c.category}</small><pre className="ops-code">{c.command.replace(/^#proofos:shell=powershell\n/, "")}</pre>{c.note && <small>{c.note}</small>}</td>
        <td><Status tone={c.risk === "read" ? "good" : "warn"}>{c.risk}</Status></td>
        <td><button className="ops-link" onClick={() => { navigator.clipboard?.writeText(c.command.replace(/^#proofos:shell=powershell\n/, "")); setCopied(c.id); }}>{copied === c.id ? "Copied" : "Copy"}</button>
          {!c.command.includes("<") && <ActionButton a={{ type: "command", id: c.id, title: "", risk: c.risk, command: c.command }} api={api} devices={devices} canWrite={canWrite} />}</td></tr>)}</DataTable>
        : <Empty title="No matching commands">Try another word, or ask Vybe.</Empty>}
    </section>
  );
}

function Scripts({ api, canWrite, orgId }) {
  const [goal, setGoal] = useState("");
  const [os, setOs] = useState("windows");
  const [out, setOut] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState("");
  async function write(e) {
    e.preventDefault(); setBusy(true); setError(""); setOut(null); setSaved("");
    try { setOut(await api("/v1/vybe/scripts/write", { method: "POST", body: JSON.stringify({ goal, os }) })); } catch (x) { setError(x.message); } finally { setBusy(false); }
  }
  return (
    <section className="card ops-section" aria-label="Script helper">
      <form onSubmit={write} className="ops-form-grid">
        <label className="field"><span>What should the script do?</span><textarea className="field-input" rows={3} required value={goal} onChange={(e) => setGoal(e.target.value)} placeholder="Find user profiles not used for 90 days and report their size" /></label>
        <label className="field"><span>For</span><select className="field-input" value={os} onChange={(e) => setOs(e.target.value)}><option value="windows">Windows (PowerShell)</option><option value="linux">Linux (bash)</option><option value="macos">macOS (zsh/bash)</option></select></label>
        <button className="ops-button primary" disabled={busy}>{busy ? "Writing…" : "Write script"}</button>
      </form>
      {error && <p role="alert">{error}</p>}
      {out && <div>
        {out.warnings.length > 0 && <p role="alert" className="ops-note"><strong>Check before running:</strong> this script {out.warnings.join(", ")}.</p>}
        <p className="ops-muted">A draft written by AI: read it, test it on one endpoint, then save it to the Scripts library. Nothing has run.</p>
        <textarea className="field-input font-mono" rows={18} value={out.script} onChange={(e) => setOut({ ...out, script: e.target.value })} aria-label="Script" />
        {out.notes && <Md text={out.notes} />}
        {canWrite && <button className="ops-button" disabled={!!saved} onClick={async () => { try { const s = await api("/v1/scripts", { method: "POST", body: JSON.stringify({ org_id: orgId, name: goal.slice(0, 80), body: out.script, version: "1.0.0" }) }); setSaved(`Saved as script #${s.id}`); } catch (x) { setSaved(x.message); } }}>Save to Scripts library</button>}
        {saved && <small> {saved}</small>}
      </div>}
    </section>
  );
}

function Walkthroughs({ api }) {
  const [list, setList] = useState([]);
  useEffect(() => { api("/v1/vybe/commands?os=none").then((r) => setList(r.walkthroughs)).catch(() => setList([])); }, []);
  return <div>{list.map((w) => <section key={w.id} className="card ops-section" aria-label={w.title}><h2 className="ops-section-title">{w.title}</h2>
    <ol>{w.steps.map((s, i) => <li key={i}>{s}</li>)}</ol></section>)}</div>;
}

function Knowledge({ api, canWrite }) {
  const [tickets, setTickets] = useState([]);
  const [draft, setDraft] = useState(null);
  const [busy, setBusy] = useState(0);
  const [error, setError] = useState("");
  useEffect(() => { api("/v1/tickets").then((r) => setTickets(r.filter((t) => ["closed", "resolved"].includes(t.status)).slice(0, 50))).catch((e) => setError(e.message)); }, []);
  async function make(t) {
    setBusy(t.id); setError(""); setDraft(null);
    try { setDraft(await api(`/v1/vybe/tickets/${t.id}/article`, { method: "POST", body: "{}" })); } catch (e) { setError(e.message); } finally { setBusy(0); }
  }
  return (
    <section className="card ops-section" aria-label="Knowledge from tickets">
      <p className="ops-muted">Turn a resolved ticket into an internal article. Vybe writes it from the ticket, its notes and the signed proof records of what was done, and attaches that evidence. It is saved unpublished: review it under Knowledge and publish.</p>
      {error && <p role="alert">{error}</p>}
      {draft && <div className="lead-detail"><h3>{draft.title} <Status tone="neutral">draft</Status></h3><Md text={draft.body} />
        <details><summary>{draft.proof.length} proof records attached</summary><DataTable columns={["When", "What", "Digest"]}>{draft.proof.map((p) => <tr key={p.id}><td><small>{p.when}</small></td><td>{p.what}</td><td className="font-mono"><small>{p.digest.slice(0, 16)}…</small></td></tr>)}</DataTable></details></div>}
      {tickets.length ? <DataTable columns={["Ticket", ""]}>{tickets.map((t) => <tr key={t.id}><td>#{t.id} {t.title}</td>
        <td>{canWrite && <button className="ops-link" disabled={!!busy} onClick={() => make(t)}>{busy === t.id ? "Writing…" : "Write article"}</button>}</td></tr>)}</DataTable>
        : <Empty title="No resolved tickets yet">Closed tickets appear here.</Empty>}
    </section>
  );
}

/* ---------------------------------------------------------------- Admin: the workspace's AI model */
export function AiModelSettings({ api, isAdmin }) {
  const [v, setV] = useState(null);
  const [form, setForm] = useState({ provider: "nemotron", model: "", base_url: "", api_key: "" });
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  useEffect(() => { api("/v1/vybe/ai-provider").then((r) => { setV(r); setForm({ provider: r.provider, model: r.model, base_url: r.base_url, api_key: "" }); }).catch((e) => setMsg(e.message)); }, []);
  if (!v) return null;
  const spec = v.providers.find((p) => p.key === form.provider) || {};
  async function save(e) {
    e.preventDefault(); setBusy(true); setMsg("");
    try { const r = await api("/v1/vybe/ai-provider", { method: "PUT", body: JSON.stringify(form) }); setV(r); setForm({ ...form, api_key: "" }); setMsg(r.provider === "nemotron" ? "Using Nemotron." : `Saved and tested: ${r.last_test_detail}`); }
    catch (x) { setMsg(x.message); } finally { setBusy(false); }
  }
  return (
    <section className="card ops-section" aria-label="AI model">
      <h2 className="ops-section-title">AI model</h2>
      <p className="ops-muted">Vybe, investigations, auto-fix, security reviews and reports use Nemotron unless you choose another model. With another provider, this workspace's questions and the facts sent with them (alerts, hostnames, ticket text) go to that provider under your account with them. The key is tested, stored encrypted and never shown again.</p>
      <p>Now: <strong>{v.providers.find((p) => p.key === v.provider)?.label}</strong>{v.model && <> · {v.model}</>}{v.key_hint && <> · key {v.key_hint}</>}{v.last_test_ok === true && <> · <Status tone="good">working</Status></>}{v.last_test_ok === false && <> · <Status tone="bad">failing</Status></>}</p>
      {isAdmin ? <form onSubmit={save} className="ops-form-grid">
        <label className="field"><span>Provider</span><select className="field-input" value={form.provider} onChange={(e) => { const p = v.providers.find((x) => x.key === e.target.value); setForm({ provider: e.target.value, model: p.model, base_url: "", api_key: "" }); }}>{v.providers.map((p) => <option key={p.key} value={p.key}>{p.label}</option>)}</select></label>
        {form.provider !== "nemotron" && <>
          <label className="field"><span>Model</span><input className="field-input" required value={form.model} onChange={(e) => setForm({ ...form, model: e.target.value })} placeholder={spec.model || "model name from the provider"} /></label>
          {(form.provider === "custom" || form.base_url) && <label className="field"><span>Endpoint (https, OpenAI-compatible)</span><input className="field-input" required={form.provider === "custom"} value={form.base_url} onChange={(e) => setForm({ ...form, base_url: e.target.value })} placeholder={spec.base_url || "https://…/v1"} /></label>}
          <label className="field"><span>API key{v.has_key && v.provider === form.provider ? ` (leave empty to keep ${v.key_hint})` : ""}</span><input className="field-input" type="password" autoComplete="off" value={form.api_key} onChange={(e) => setForm({ ...form, api_key: e.target.value })} /></label>
        </>}
        <div className="ops-toolbar"><button className="ops-button primary" disabled={busy}>{busy ? "Testing…" : form.provider === "nemotron" ? "Use Nemotron" : "Test and save"}</button>
          <button type="button" className="ops-link" disabled={busy} onClick={async () => { setBusy(true); try { const r = await api("/v1/vybe/ai-provider/test", { method: "POST", body: "{}" }); setMsg(r.ok ? `Working: ${r.detail}` : `Not working: ${r.detail}`); } catch (x) { setMsg(x.message); } finally { setBusy(false); } }}>Test current</button></div>
      </form> : <p className="ops-muted">Only admins can change the AI model.</p>}
      {msg && <p role="status">{msg}</p>}
    </section>
  );
}
