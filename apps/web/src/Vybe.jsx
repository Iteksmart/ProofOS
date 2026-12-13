import PasswordInput from "./PasswordInput.jsx";
import React, { useEffect, useRef, useState } from "react";
import { DataTable, Empty, PageHead, Status } from "./Operations";
import { Icon } from "./icons";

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
    <div className="ops-page vybe-page">
      <div className="vybe-sticky">
      <PageHead eyebrow="Assistant" title="Vybe" description="Your IT assistant. Vybe answers from this workspace's live alerts, tickets, endpoints, changes, backups and knowledge, cites what it used, and suggests next steps as buttons. It never runs anything by itself: commands that change an endpoint go through approval, and everything is recorded as proof."><img src="/vybe-mascot.webp" alt="Vybe, the iTechSmart AI assistant" className="vybe-mascot" width="150" height="157" /></PageHead>
      <div className="ops-toolbar" role="tablist">{[["chat", "Ask Vybe", "vybe"], ["vault", "Command vault", "vault"], ["scripts", "Script helper", "scripts"], ["tools", "Network tools", "network"], ["walk", "Walkthroughs", "knowledge"], ["kb", "Knowledge from tickets", "proof"]].map(([k, l, ic]) =>
        <button key={k} role="tab" aria-selected={tab === k} className={`ops-button tab-ico ${tab === k ? "primary" : ""}`} onClick={() => setTab(k)}><Icon name={ic} size={15} />{l}</button>)}</div>
      </div>
      {tab === "chat" && <Chat api={api} devices={devices} canWrite={canWrite} onOpenTicket={onOpenTicket} orgId={orgId} />}
      {tab === "vault" && <Vault api={api} devices={devices} canWrite={canWrite} />}
      {tab === "scripts" && <Scripts api={api} canWrite={canWrite} orgId={orgId} />}
      {tab === "tools" && <NetTools />}
      {tab === "walk" && <Walkthroughs api={api} />}
      {tab === "kb" && <Knowledge key={orgId} api={api} canWrite={canWrite} orgId={orgId} />}
    </div>
  );
}

function useRoles(api) {
  const [roles, setRoles] = useState([]);
  const [role, setRoleState] = useState(() => { try { return localStorage.getItem("vybe.role") || ""; } catch { return ""; } });
  useEffect(() => { api("/v1/vybe/commands?os=none").then((r) => setRoles(r.roles || [])).catch(() => setRoles([])); }, []);
  const setRole = (r) => { setRoleState(r); try { localStorage.setItem("vybe.role", r); } catch { /* private mode */ } };
  return [roles, role, setRole];
}

const PAGE_HINTS = {
  devices: ["What is wrong with this endpoint?", "What changed on this endpoint in the last 24 hours?", "Is this endpoint backed up and patched?"],
  tickets: ["Summarise this ticket and suggest next steps", "Draft a reply to the requester", "What is the likely cause, and how do I fix it?"],
  network: ["Which network devices or ports are down?", "Why would SNMP stop answering on a switch?"],
  storage: ["Which volumes will fill up first, and what can I clean safely?"],
  backups: ["Which endpoints are not protected, and why?", "Explain the last backup failure"],
  patches: ["Plan a safe rollout of this month's updates with a rollback plan"],
  monitor: ["What needs my attention right now?", "Which alerts are related to each other?"],
  vulnerabilities: ["Which vulnerabilities should we fix first, and how?"],
  accessmap: ["Who has more access than they need?"],
};

export function Chat({ api, devices, canWrite, onOpenTicket, orgId, context, compact, storageKey = "vybe.chat" }) {
  const [msgs, setMsgs] = useState(() => { try { return JSON.parse(sessionStorage.getItem(storageKey) || "[]"); } catch { return []; } });
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [roles, role, setRole] = useRoles(api);
  const stopRef = useRef(null);
  const end = useRef(null);
  useEffect(() => { try { sessionStorage.setItem(storageKey, JSON.stringify(msgs.filter((m) => !m.streaming).slice(-30))); } catch { /* private mode */ } end.current?.scrollIntoView({ block: "end" }); }, [msgs]);
  const starters = (context?.page && PAGE_HINTS[context.page]) || roles.find((r) => r.key === role)?.starters || STARTERS;
  async function send(text) {
    const question = (text ?? q).trim(); if (!question || busy) return;
    setQ(""); setBusy(true); setStatus("Looking at your workspace…");
    const history = msgs.filter((m) => !m.streaming).map((m) => ({ role: m.role, content: m.content }));
    const roleLabel = roles.find((r) => r.key === role)?.label;
    const body = { question: roleLabel ? `(I am a ${roleLabel.toLowerCase()}.) ${question}` : question, history, context: context || {} };
    setMsgs((m) => [...m, { role: "user", content: question }, { role: "assistant", content: "", streaming: true, actions: [] }]);
    const patch = (f) => setMsgs((m) => { const c = [...m]; c[c.length - 1] = f(c[c.length - 1]); return c; });
    try {
      await api.stream("/v1/vybe/ask/stream", body, (ev) => {
        if (ev.type === "status") setStatus(ev.text);
        else if (ev.type === "delta") { setStatus(""); patch((last) => ({ ...last, content: last.content + ev.text })); }
        else if (ev.type === "done") patch(() => ({ role: "assistant", content: ev.answer, actions: ev.actions || [], engine: ev.engine, facts: ev.facts }));
      }, (stop) => { stopRef.current = stop; });
    } catch (e) {
      if (e.name === "AbortError") patch((last) => ({ ...last, streaming: false, content: (last.content || "") + "\n\n_(stopped)_" }));
      else patch(() => ({ role: "assistant", content: `Sorry, that failed: ${e.message}`, actions: [] }));
    } finally { setBusy(false); setStatus(""); stopRef.current = null; }
  }
  return (
    <section className={`card ops-section vybe-chat ${compact ? "compact" : ""}`} aria-label="Chat with Vybe">
      {!compact && roles.length > 0 && <label className="ops-muted vybe-role">I work as <select className="field-input" value={role} onChange={(e) => setRole(e.target.value)}><option value="">anyone in IT</option>{roles.map((r) => <option key={r.key} value={r.key}>{r.label}</option>)}</select></label>}
      {!msgs.length && <div><p className="ops-muted">{context?.page ? "Ask about what you are looking at, or anything else in IT. Try:" : "Ask about an outage, an endpoint, a report, an audit, a change or rollback, backups, tickets, the network or a script. Try:"}</p>
        <div className="ops-toolbar">{starters.map((s) => <button key={s} className="ops-link" onClick={() => send(s)}>{s}</button>)}</div></div>}
      <div className="vybe-log" aria-live="polite">{msgs.map((m, i) => <div key={i} className={`vybe-msg ${m.role}`}>
        <div className="vybe-who">{m.role === "assistant" && <img src="/vybe-avatar.webp" alt="" className={`vybe-avatar ${m.streaming ? "vybe-thinking" : ""}`} width="28" height="28" />}{m.role === "user" ? "You" : "Vybe"}{m.engine && !["nemotron", "stream"].includes(m.engine) && <small> · {m.engine}</small>}</div>
        {m.streaming && !m.content ? <p className="ops-muted">{status || "Thinking…"}</p> : <Md text={m.content} />}
        {m.engine === "facts-only" && m.facts && <pre className="ops-code">{JSON.stringify({ alerts: m.facts.open_alerts?.length, tickets: m.facts.open_tickets?.length, offline: m.facts.endpoints?.not_online }, null, 1)}</pre>}
        {m.actions?.length > 0 && <div className="ops-toolbar">{m.actions.map((a, j) => <ActionButton key={j} a={a} api={api} devices={devices} canWrite={canWrite} onOpenTicket={onOpenTicket} orgId={orgId} />)}</div>}
      </div>)}</div>
      <div ref={end} />
      <form className="ops-toolbar vybe-input" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <textarea className="field-input" rows={2} value={q} placeholder="Ask Vybe… (Enter to send, Shift+Enter for a new line)" aria-label="Message to Vybe"
          onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} style={{ flex: 1 }} />
        {busy ? <button type="button" className="ops-button" onClick={() => stopRef.current && stopRef.current()}>Stop</button>
          : <button className="ops-button primary" disabled={!q.trim()}>Send</button>}
        {msgs.length > 0 && !busy && <button type="button" className="ops-link" onClick={() => setMsgs([])}>New chat</button>}
      </form>
    </section>
  );
}

/* The floating "Ask Vybe" button and drawer, on every page. Knows which page, endpoint or ticket is open. */
export function VybeDock({ api, devices, canWrite, onOpenTicket, orgId, context, pageLabel }) {
  const [open, setOpen] = useState(false);
  const [mini, setMiniState] = useState(() => { try { return localStorage.getItem("vybe.fab.mini") === "1"; } catch { return false; } });
  const setMini = (v) => { setMiniState(v); try { localStorage.setItem("vybe.fab.mini", v ? "1" : "0"); } catch { /* private mode */ } };
  useEffect(() => {
    const onKey = (e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "j") { e.preventDefault(); setOpen((o) => !o); } if (e.key === "Escape") setOpen(false); };
    window.addEventListener("keydown", onKey); return () => window.removeEventListener("keydown", onKey);
  }, []);
  return <>
    {!open && <div className={`vybe-fab-wrap ${mini ? "mini" : ""}`}>
      <button className="vybe-fab" onClick={() => setOpen(true)} aria-label="Ask Vybe (Ctrl+J)" title="Ask Vybe (Ctrl+J)"><img src="/vybe-avatar.webp" alt="" width="40" height="40" />{!mini && <span>Ask Vybe</span>}</button>
      <button className="vybe-fab-toggle" onClick={() => setMini(!mini)} aria-label={mini ? "Show the Ask Vybe label" : "Minimise Ask Vybe to Vybe's face"} title={mini ? "Expand" : "Minimise"}>{mini ? "‹" : "›"}</button>
    </div>}
    {open && <aside className="vybe-drawer" role="dialog" aria-label="Ask Vybe">
      <div className="vybe-drawer-head"><img src="/vybe-avatar.webp" alt="" width="32" height="32" className="vybe-avatar" /><div><strong>Vybe</strong><small className="ops-muted">{pageLabel ? `Looking at: ${pageLabel}` : "Your IT assistant"}</small></div>
        <button className="ops-link" onClick={() => setOpen(false)} aria-label="Close Vybe">✕</button></div>
      <Chat api={api} devices={devices} canWrite={canWrite} onOpenTicket={onOpenTicket} orgId={orgId} context={context} compact storageKey="vybe.dock" />
    </aside>}
  </>;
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
    {!a.device_id && !matching.length && <small>No enrolled endpoints match this command's OS. Choose the endpoint's operating system above.</small>}
    {canWrite ? <button className="ops-button" disabled={!deviceId || !!note} onClick={async () => {
      try { const r = await api("/v1/vybe/commands/run", { method: "POST", body: JSON.stringify({ command_id: a.id, device_id: Number(deviceId) }) });
        setNote(r.run_id ? `Running (run #${r.run_id}); see the endpoint's command history` : `Approval #${r.approval_id} requested`); } catch (e) { setNote(e.message); } }}>
      {a.risk === "read" ? `Run ${a.title}${a.device ? ` on ${a.device}` : ""}` : `Request approval: ${a.title}${a.device ? ` on ${a.device}` : ""}`}</button> : <small>Ask an admin or manager to run this.</small>}
    {note && <small> {note}</small>}</span>;
}

const PLACEHOLDER = /<[a-z][a-z0-9_-]*>/;

function Vault({ api, devices, canWrite }) {
  const [os, setOs] = useState(() => { const d = devices.find((d) => d.agent_version); return d ? /^win/i.test(d.os || "") ? "windows" : /mac|darwin/i.test(d.os || "") ? "macos" : "linux" : "windows"; });
  const [chosenOs, setChosenOs] = useState(false);
  useEffect(() => { const d = devices.find((d) => d.agent_version); if (!chosenOs && d) setOs(/^win/i.test(d.os || "") ? "windows" : /mac|darwin/i.test(d.os || "") ? "macos" : "linux"); }, [devices, chosenOs]);
  const [roles, role, setRole] = useRoles(api);
  const [q, setQ] = useState("");
  const [list, setList] = useState([]);
  const [copied, setCopied] = useState("");
  useEffect(() => { const t = setTimeout(() => api(`/v1/vybe/commands?os=${os}&q=${encodeURIComponent(q)}&role=${role}`).then((r) => setList(r.commands)).catch(() => setList([])), 200); return () => clearTimeout(t); }, [os, q, role]);
  return (
    <section className="card ops-section" aria-label="Command vault">
      <p className="ops-muted">Reviewed commands. <Status tone="good">read</Status> only looks and runs straight away; <Status tone="warn">change</Status> alters the endpoint and needs an approval. Commands with &lt;placeholders&gt; are for the command console.</p>
      <p className="ops-muted">The endpoint picker lists enrolled devices that match the selected operating system. Install the agent from Devices to make another endpoint available.</p>
      <div className="ops-toolbar"><select className="field-input" value={os} onChange={(e) => { setChosenOs(true); setOs(e.target.value); }} aria-label="Operating system"><option value="windows">Windows</option><option value="linux">Linux</option><option value="macos">macOS</option></select>
        <select className="field-input" value={role} onChange={(e) => setRole(e.target.value)} aria-label="Role"><option value="">All roles</option>{roles.map((r) => <option key={r.key} value={r.key}>{r.label}</option>)}</select>
        <input className="field-input" placeholder="Search: dns, trace, docker, certificate, service…" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Search commands" /></div>
      {list.length ? <DataTable columns={["Command", "", ""]}>{list.map((c) => <tr key={c.id}>
        <td><strong>{c.title}</strong> <small>{c.category}</small><pre className="ops-code">{c.command.replace(/^#proofos:shell=powershell\n/, "")}</pre>{c.note && <small>{c.note}</small>}</td>
        <td><Status tone={c.risk === "read" ? "good" : "warn"}>{c.risk}</Status></td>
        <td><button className="ops-link" onClick={() => { navigator.clipboard?.writeText(c.command.replace(/^#proofos:shell=powershell\n/, "")); setCopied(c.id); }}>{copied === c.id ? "Copied" : "Copy"}</button>
          {!PLACEHOLDER.test(c.command) && <ActionButton a={{ type: "command", id: c.id, title: "", risk: c.risk, command: c.command }} api={api} devices={devices} canWrite={canWrite} />}</td></tr>)}</DataTable>
        : <Empty title="No matching commands">Try another word, or ask Vybe.</Empty>}
    </section>
  );
}

function Scripts(props) {
  const [mode, setMode] = useState("write");
  return <div>
    <div className="ops-toolbar">{[["write", "Write a script"], ["explain", "Explain a script or error"], ["convert", "Convert to another OS"], ["review", "Review for bugs and risks"]].map(([k, l]) =>
      <button key={k} className={`ops-link ${mode === k ? "active" : ""}`} aria-pressed={mode === k} onClick={() => setMode(k)}>{l}</button>)}</div>
    {mode === "write" ? <WriteScript {...props} /> : <Transform {...props} mode={mode} />}
  </div>;
}

function Transform({ api, canWrite, orgId, mode }) {
  const [text, setText] = useState("");
  const [to, setTo] = useState("linux");
  const [out, setOut] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function go(e) {
    e.preventDefault(); setBusy(true); setError(""); setOut(null);
    try { setOut(await api("/v1/vybe/scripts/transform", { method: "POST", body: JSON.stringify({ script: text, mode, to_os: to }) })); } catch (x) { setError(x.message); } finally { setBusy(false); }
  }
  return (
    <section className="card ops-section" aria-label="Script tools">
      <form onSubmit={go} className="ops-form-grid">
        <label className="field"><span>{mode === "explain" ? "Paste a script, command, log or error message" : "Paste the script"}</span><textarea className="field-input font-mono" rows={10} required value={text} onChange={(e) => setText(e.target.value)} /></label>
        {mode === "convert" && <label className="field"><span>Convert to</span><select className="field-input" value={to} onChange={(e) => setTo(e.target.value)}><option value="windows">Windows (PowerShell)</option><option value="linux">Linux (bash)</option><option value="macos">macOS (zsh/bash)</option></select></label>}
        <button className="ops-button primary" disabled={busy}>{busy ? "Working…" : mode === "explain" ? "Explain" : mode === "convert" ? "Convert" : "Review"}</button>
      </form>
      {error && <p role="alert">{error}</p>}
      {out && <div>{out.warnings?.length > 0 && <p role="alert" className="ops-note"><strong>Check before running:</strong> this script {out.warnings.join(", ")}.</p>}
        <Md text={out.text.replace(/```[a-zA-Z0-9]*\n[\s\S]*?```/, out.script ? "(script below)" : "")} />
        {out.script && <textarea className="field-input font-mono" rows={16} value={out.script} onChange={(e) => setOut({ ...out, script: e.target.value })} aria-label="Result script" />}</div>}
    </section>
  );
}

function WriteScript({ api, canWrite, orgId }) {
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

function Knowledge({ api, canWrite, orgId }) {
  const [tickets, setTickets] = useState(null);
  const [draft, setDraft] = useState(null);
  const [busy, setBusy] = useState(0);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    const query = `/v1/tickets?org_id=${orgId}&limit=50`;
    Promise.all([api(`${query}&status=resolved`), api(`${query}&status=closed`)])
      .then(([resolved, closed]) => {
        if (active) setTickets([...resolved, ...closed].sort((a, b) => b.id - a.id).slice(0, 50));
      })
      .catch((e) => { if (active) setError(e.message); });
    return () => { active = false; };
  }, [api, orgId]);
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
      {tickets?.length > 0 && <DataTable columns={["Ticket", ""]}>{tickets.map((t) => <tr key={t.id}><td>#{t.id} {t.title}</td>
        <td>{canWrite && <button className="ops-link" disabled={!!busy} onClick={() => make(t)}>{busy === t.id ? "Writing…" : "Write article"}</button>}</td></tr>)}</DataTable>
      }
      {!tickets && !error && <p role="status">Loading completed tickets…</p>}
      {tickets?.length === 0 && <Empty title="No resolved or closed tickets yet">Resolve or close a ticket to draft an article from it.</Empty>}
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
          <label className="field"><span>API key{v.has_key && v.provider === form.provider ? ` (leave empty to keep ${v.key_hint})` : ""}</span><PasswordInput className="field-input" type="password" autoComplete="new-password" value={form.api_key} onChange={(e) => setForm({ ...form, api_key: e.target.value })} /></label>
        </>}
        <div className="ops-toolbar"><button className="ops-button primary" disabled={busy}>{busy ? "Testing…" : form.provider === "nemotron" ? "Use Nemotron" : "Test and save"}</button>
          <button type="button" className="ops-link" disabled={busy} onClick={async () => { setBusy(true); try { const r = await api("/v1/vybe/ai-provider/test", { method: "POST", body: "{}" }); setMsg(r.ok ? `Working: ${r.detail}` : `Not working: ${r.detail}`); } catch (x) { setMsg(x.message); } finally { setBusy(false); } }}>Test current</button></div>
      </form> : <p className="ops-muted">Only admins can change the AI model.</p>}
      {msg && <p role="status">{msg}</p>}
    </section>
  );
}

/* ---------------------------------------------------------------- Network tools (run in the browser; nothing is sent) */
function ipToInt(ip) { const p = ip.split(".").map(Number); if (p.length !== 4 || p.some((x) => !Number.isInteger(x) || x < 0 || x > 255)) return null; return ((p[0] << 24) >>> 0) + (p[1] << 16) + (p[2] << 8) + p[3]; }
function intToIp(n) { return [n >>> 24, (n >>> 16) & 255, (n >>> 8) & 255, n & 255].join("."); }
export function subnet(cidr) {
  const m = String(cidr).trim().match(/^(\d+\.\d+\.\d+\.\d+)\s*\/\s*(\d{1,2})$/); if (!m) return null;
  const ip = ipToInt(m[1]); const bits = Number(m[2]); if (ip === null || bits > 32) return null;
  const mask = bits === 0 ? 0 : (0xffffffff << (32 - bits)) >>> 0; const net = (ip & mask) >>> 0; const bc = (net | (~mask >>> 0)) >>> 0;
  const size = 2 ** (32 - bits); const hosts = bits >= 31 ? size : size - 2;
  const priv = [["10.0.0.0", 8], ["172.16.0.0", 12], ["192.168.0.0", 16]].some(([a, b]) => ((ip & ((0xffffffff << (32 - b)) >>> 0)) >>> 0) === ipToInt(a));
  return { network: intToIp(net), broadcast: bits >= 31 ? "—" : intToIp(bc), mask: intToIp(mask), wildcard: intToIp(~mask >>> 0), first: bits >= 31 ? intToIp(net) : intToIp(net + 1),
    last: bits >= 31 ? intToIp(bc) : intToIp(bc - 1), hosts, bits, private: priv };
}
export function splitSubnet(cidr, newBits) {
  const s = subnet(cidr); if (!s || newBits <= s.bits || newBits > 30) return [];
  const count = Math.min(2 ** (newBits - s.bits), 256); const step = 2 ** (32 - newBits); const base = ipToInt(s.network);
  return Array.from({ length: count }, (_, i) => `${intToIp(base + i * step)}/${newBits}`);
}

function NetTools() {
  const [cidr, setCidr] = useState("192.168.10.0/24");
  const [split, setSplit] = useState(26);
  const [need, setNeed] = useState(120);
  const s = subnet(cidr);
  const fit = Math.max(0, 32 - Math.ceil(Math.log2(Number(need || 0) + 2)));
  return (
    <section className="card ops-section" aria-label="Network tools">
      <h2 className="ops-section-title">Subnet calculator</h2>
      <div className="ops-toolbar"><input className="field-input font-mono" value={cidr} onChange={(e) => setCidr(e.target.value)} aria-label="Network in CIDR form" placeholder="10.20.0.0/22" /></div>
      {s ? <DataTable columns={["", ""]}>{[["Network", `${s.network}/${s.bits}`], ["Mask", s.mask], ["Wildcard (ACLs)", s.wildcard], ["Usable hosts", s.hosts.toLocaleString()],
        ["First – last host", `${s.first} – ${s.last}`], ["Broadcast", s.broadcast], ["Private range", s.private ? "yes (RFC 1918)" : "no: public address space"]].map(([k, v]) => <tr key={k}><td>{k}</td><td className="font-mono">{v}</td></tr>)}</DataTable>
        : <p className="ops-muted">Enter an address and prefix, for example 10.20.0.0/22.</p>}
      {s && <><h3 className="ops-section-title">Split into smaller subnets</h3>
        <label className="ops-muted">Prefix /<input className="field-input" type="number" min={s.bits + 1} max="30" value={split} onChange={(e) => setSplit(Number(e.target.value))} style={{ width: 70 }} /></label>
        <p className="font-mono vybe-subnets">{splitSubnet(cidr, split).join("  ")}</p></>}
      <h3 className="ops-section-title">Size a subnet</h3>
      <label className="ops-muted">Hosts needed <input className="field-input" type="number" min="1" value={need} onChange={(e) => setNeed(e.target.value)} style={{ width: 100 }} /></label>
      <p>Smallest fit: <strong className="font-mono">/{fit}</strong> ({(2 ** (32 - fit) - 2).toLocaleString()} usable hosts). Leave room to grow: many teams plan for twice today's count.</p>
      <p className="ops-muted">For DNS, traceroute, ports, link speed and certificates from a real endpoint, use the Command vault (role: Network administrator or engineer).</p>
    </section>
  );
}
