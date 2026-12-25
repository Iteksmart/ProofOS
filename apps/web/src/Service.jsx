import ClientDocs from "./ClientDocs.jsx";
import { TicketMoney } from "./ServiceDesk.jsx";
import { FileChecksums } from "./Controls";
import { ApprovalDetails } from "./AiControls";
import PasswordInput from "./PasswordInput.jsx";
import { askConfirm } from "./ConfirmDialog.jsx";
import React, { useEffect, useState } from "react";
import { DataTable, Empty, Metrics, PageHead, Status } from "./Operations";
import { TicketAssist } from "./Psa";
import { KnowledgeSuggestions } from "./Controls";
import { DEVICE_TYPES, relative, toDate, when } from "./shared";
import { AiModelSettings } from "./Vybe";
import People from "./People.jsx";
import { PlanPanel } from "./Plans.jsx";

const STATUS_LABEL = { open: "Open", in_progress: "In progress", pending: "Waiting", resolved: "Resolved", closed: "Closed", cancelled: "Cancelled" };
const statusTone = (s) => ({ open: "warn", in_progress: "neutral", pending: "neutral", resolved: "good", closed: "good", cancelled: "neutral" }[s] || "neutral");
const priorityTone = (p) => ({ urgent: "bad", high: "warn" }[p] || "neutral");
const ACTIVE = ["open", "in_progress", "pending"];
const TRANSITIONS = { open: ["in_progress", "pending", "closed", "cancelled"], in_progress: ["open", "pending", "resolved", "closed", "cancelled"], pending: ["open", "in_progress", "closed", "cancelled"], resolved: ["closed", "open", "in_progress"], closed: ["open"], cancelled: ["open"] };
const BLANK_TICKET = { title: "", body: "", priority: "normal", device_id: "", customer_id: "", assignee: "", category: "general" };
const labelFor = (value) => value[0].toUpperCase() + value.slice(1);

/* ------------------------------------------------------------------ */
/* Tickets                                                             */
/* ------------------------------------------------------------------ */

// Saved on a button, not on change: arrowing or typing through a list would otherwise save every status passed.
function StatusPicker({ ticket, staff, onSave }) {
  const [choice, setChoice] = useState(ticket.status);
  return (
    <div>
      <label>Status<select disabled={!staff} value={choice} onChange={(e) => setChoice(e.target.value)}>
        {Object.entries(STATUS_LABEL).map(([v, l]) => <option key={v} value={v} disabled={v !== ticket.status && !TRANSITIONS[ticket.status]?.includes(v)}>{l}</option>)}</select></label>
      {choice !== ticket.status && <button type="button" className="ops-button primary" onClick={() => onSave(choice)}>Save status</button>}
      {ticket.status === "open" && <small>Move to In progress before resolving.</small>}
    </div>
  );
}

function TicketRemote({ api, ticket, device, onEnded }) {
  const [session, setSession] = useState(null);
  const [needs, setNeeds] = useState("");
  const [reason, setReason] = useState("");
  const [notice, setNotice] = useState("");
  async function requestAccess(e) {
    e.preventDefault();
    setError(""); setNotice("");
    try {
      await api("/v1/access", { method: "POST", body: JSON.stringify({ capability: needs, target_id: device.id, ticket_id: ticket.id, reason, minutes: 30 }) });
      setNeeds(""); setReason("");
      setNotice("Request sent. Once another admin or manager approves it on the Access page, press the button again.");
    } catch (err) { setError(err.message); }
  }
  const [summary, setSummary] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function open(kind) {
    setBusy(true); setError(""); setNotice(""); setNeeds("");
    try { setSession(await api(`/v1/remote/devices/${device.id}/remote-session`, { method: "POST", body: JSON.stringify({ kind, provider: "meshcentral", ticket_id: ticket.id }) })); }
    catch (e) {
      if (/approved by a second/.test(e.message)) setNeeds(kind === "files" ? "files" : "desktop");
      else setError(e.message);
    }
    finally { setBusy(false); }
  }
  async function end() {
    setBusy(true); setError("");
    try {
      await api(`/v1/remote/${session.session_id}/end`, { method: "POST", body: JSON.stringify({ summary }) });
      setSession(null); setSummary(""); onEnded();
    } catch (e) { setError(e.message); }
    finally { setBusy(false); }
  }
  return <section className="ticket-remote" aria-label="Remote support" style={{ marginTop: 16 }}>
    <h3 className="ops-section-title">Remote support</h3>
    {!session ? <div className="ops-head-actions">
      <button className="ops-button" disabled={busy} onClick={() => open("kvm")}>Open {device.hostname}'s screen</button>
      <button className="ops-button" disabled={busy} onClick={() => open("files")}>Transfer files</button>
    </div> : <div style={{ display: "grid", gap: 10 }}>
      {session.connect_url && <div><a className="ops-button primary" href={session.connect_url} target="_blank" rel="noopener noreferrer">{session.kind === "files" ? "Open files" : "Open the screen"}</a></div>}
      {session.note && <p className="ops-muted">{session.note}</p>}
      {session.kind === "files" && <FileChecksums api={api} sessionId={session.session_id} />}
      <textarea className="field-input" rows={2} maxLength={4000} aria-label="What was done" placeholder="What did you do? This goes on the ticket as an internal note." value={summary} onChange={(e) => setSummary(e.target.value)} />
      <div><button className="ops-button" disabled={busy} onClick={end}>End session and add to ticket</button></div>
    </div>}
    {needs && <form onSubmit={requestAccess} style={{ display: "grid", gap: 8, marginTop: 10 }}>
      <p>{needs === "files" ? "Transferring files" : "Opening the screen"} needs approval from another admin or manager.</p>
      <label className="field"><span>Why do you need it?</span><input className="field-input" required minLength={10} maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} /></label>
      <div><button className="ops-button primary" type="submit">Request 30 minutes for this ticket</button></div>
    </form>}
    {notice && <p className="ops-muted" role="status">{notice}</p>}
    {error && <p className="ops-muted" role="alert">{error}</p>}
  </section>;
}

export function TicketsPage(props) {
  const { api, orgId, tickets, devices, customers, claims, runAction, load,
    initialDraft, selTicket, setSelTicket, openTicket, updateTicket,
    comments, commentText, setCommentText, commentPublic, setCommentPublic, addComment } = props;
  const [filter, setFilter] = useState("active");
  const [search, setSearch] = useState("");
  const [newTicket, setNewTicket] = useState(() => ({ ...BLANK_TICKET, ...initialDraft }));
  // The form starts open only when there is nothing to list yet, so existing tickets are on screen.
  const [formChoice, setFormOpen] = useState(null);
  const formOpen = formChoice ?? (Boolean(initialDraft) || tickets.length === 0);
  const [saving, setSaving] = useState(false);
  const [formOptions, setFormOptions] = useState(null);
  const [optionsError, setOptionsError] = useState(false);
  const [optionsAttempt, setOptionsAttempt] = useState(0);
  const staff = ["admin", "manager", "engineer"].includes(claims?.role);
  useEffect(() => {
    if (!staff) return;
    const controller = new AbortController();
    const signal = AbortSignal.any([controller.signal, AbortSignal.timeout(12000)]);
    setOptionsError(false);
    api("/v1/tickets/form-options", { signal }).then((options) => {
      if (!controller.signal.aborted) setFormOptions(options);
    }).catch(() => {
      if (!controller.signal.aborted) setOptionsError(true);
    });
    return () => controller.abort();
  }, [api, orgId, staff, optionsAttempt]);
  const categories = formOptions?.categories || [selTicket?.category || "general"];
  const responseHours = formOptions?.sla_hours?.[newTicket.priority];
  const ticketCustomers = formOptions?.customers || [];
  const [myEmail, setMyEmail] = useState("");
  const [canned, setCanned] = useState([]);
  useEffect(() => {
    api("/v1/auth/me").then((me) => setMyEmail(me?.email || "")).catch(() => {});
    if (staff) api("/v1/tickets/canned-replies").then(setCanned).catch(() => {});
  }, [api, orgId, staff]);
  const saveReply = () => runAction(async () => {
    const body = commentText.trim();
    await api("/v1/tickets/canned-replies", { method: "POST", body: JSON.stringify({ title: body.split("\n")[0].slice(0, 60), body }) });
    setCanned(await api("/v1/tickets/canned-replies"));
  }, "Reply saved for next time.");
  const removeReply = async (r) => {
    if (!await askConfirm(`Remove the saved reply "${r.title}"?`)) return;
    runAction(async () => {
      await api(`/v1/tickets/canned-replies/${r.id}`, { method: "DELETE" });
      setCanned(await api("/v1/tickets/canned-replies"));
    }, "Saved reply removed.");
  };
  const isMine = (t) => ACTIVE.includes(t.status) && !!myEmail && String(t.assignee || "").toLowerCase() === myEmail.toLowerCase();
  const host = (id) => devices.find((d) => d.id === id)?.hostname;

  const now = Date.now();
  const isBreached = (t) => ACTIVE.includes(t.status) && (toDate(t.due_at)?.getTime() ?? Infinity) < now;
  const targetLabel = (t) => ACTIVE.includes(t.status) ? `${isBreached(t) ? "Breached" : "Due"} ${relative(t.due_at)}` : when(t.due_at);
  const counts = {
    active: tickets.filter((t) => ACTIVE.includes(t.status)).length,
    breached: tickets.filter(isBreached).length,
    unassigned: tickets.filter((t) => ACTIVE.includes(t.status) && !t.assignee).length,
    urgent: tickets.filter((t) => ACTIVE.includes(t.status) && ["urgent", "high"].includes(t.priority)).length,
  };

  const shown = tickets.filter((t) => {
    if (filter === "active" && !ACTIVE.includes(t.status)) return false;
    if (filter === "breached" && !isBreached(t)) return false;
    if (filter === "mine" && !isMine(t)) return false;
    if (filter === "unassigned" && (!ACTIVE.includes(t.status) || t.assignee)) return false;
    if (filter === "done" && ACTIVE.includes(t.status)) return false;
    const q = search.trim().toLowerCase();
    return !q || [t.title, t.body, t.requester_email, t.assignee, `#${t.id}`].some((v) => String(v || "").toLowerCase().includes(q));
  });

  async function create(e) {
    e.preventDefault();
    if (saving || !newTicket.title.trim()) return;
    setSaving(true);
    try {
      await runAction(async () => {
        await api("/v1/tickets", { method: "POST", body: JSON.stringify({ org_id: orgId, ...newTicket,
          device_id: newTicket.device_id ? Number(newTicket.device_id) : null, customer_id: newTicket.customer_id ? Number(newTicket.customer_id) : null }) });
        setNewTicket(BLANK_TICKET);
        load();
      }, "Ticket created.");
    } finally { setSaving(false); }
  }
  const quick = (t, body, message) => runAction(async () => { await body(); load(); if (selTicket?.id === t.id) openTicket(t.id); }, message);

  return (
    <div className="ops-page">
      <PageHead eyebrow="Service desk" title="Tickets" description="Create and track service requests by endpoint, customer, and priority. Replies can go to the customer's portal or stay internal.">
        {staff && !formOpen && <button type="button" className="ops-button primary" onClick={() => setFormOpen(true)}>New ticket</button>}
      </PageHead>
      <Metrics items={[
        ["Open work", counts.active, "Open, in progress or waiting"],
        ["Past SLA", counts.breached, counts.breached ? "Needs attention now" : "All within target"],
        ["Unassigned", counts.unassigned, "Active tickets with no owner"],
        ["High or urgent", counts.urgent, "Active, by priority"],
      ]} />

      {staff && formOpen && <form className="card ticket-new" aria-label="New ticket" onSubmit={create}>
        <h2 className="ops-section-title">New ticket</h2>
        {optionsError && <p className="ops-note" role="alert">Ticket options could not load. <button type="button" className="ops-link" onClick={() => setOptionsAttempt((n) => n + 1)}>Retry options</button></p>}
        <div className="ticket-new-grid">
          <label className="wide">Title<input required placeholder="Title e.g. printer offline" value={newTicket.title} onChange={(e) => setNewTicket({ ...newTicket, title: e.target.value })} /></label>
          <label className="wide">Details<input placeholder="Details" value={newTicket.body} onChange={(e) => setNewTicket({ ...newTicket, body: e.target.value })} /></label>
          <label>Endpoint<select aria-label="Linked device" value={newTicket.device_id} onChange={(e) => setNewTicket({ ...newTicket, device_id: e.target.value })}>
            <option value="">No linked device</option>{devices.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}</select></label>
          <label>Priority<select value={newTicket.priority} onChange={(e) => setNewTicket({ ...newTicket, priority: e.target.value })}>
            {["low", "normal", "high", "urgent"].map((p) => <option key={p} value={p}>{labelFor(p)}</option>)}</select></label>
          <label>Customer<select aria-label="Ticket customer" value={newTicket.customer_id} disabled={!ticketCustomers.length} onChange={(e) => setNewTicket({ ...newTicket, customer_id: e.target.value })}>
            <option value="">{!formOptions ? (optionsError ? "Unavailable" : "Loading customers…") : !formOptions.customers_available ? "Available on Professional" : ticketCustomers.length ? "From the endpoint" : "No customers in this workspace"}</option>
            {ticketCustomers.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>
          <label>Owner<select value={newTicket.assignee} disabled={!formOptions?.owners?.length} onChange={(e) => setNewTicket({ ...newTicket, assignee: e.target.value })}>
            <option value="">{formOptions ? "Unassigned" : optionsError ? "Unavailable" : "Loading owners…"}</option>
            {formOptions?.owners.map((email) => <option key={email}>{email}</option>)}</select></label>
          <label>Category<select value={newTicket.category} disabled={!formOptions} onChange={(e) => setNewTicket({ ...newTicket, category: e.target.value })}>
            {(formOptions?.categories || ["general"]).map((category) => <option key={category} value={category}>{labelFor(category)}</option>)}</select></label>
          <div className="ticket-sla"><span>Response target (SLA)</span>
            <strong>{responseHours ? `Within ${responseHours} ${responseHours === 1 ? "hour" : "hours"}` : optionsError ? "Unavailable" : "Loading target…"}</strong></div>
        </div>
        <div className="ticket-new-actions ops-head-actions">
          <button className="ops-button" type="button" disabled={saving} onClick={() => { setNewTicket(BLANK_TICKET); setFormOpen(false); }}>Cancel</button>
          <button className="ops-button primary" type="submit" disabled={saving}>{saving ? "Creating…" : "Create ticket"}</button>
        </div>
      </form>}

      {selTicket && <section className="card ticket-detail" aria-label={`Ticket ${selTicket.id}`}>
        <div className="ops-toolbar">
          <div><p className="ops-eyebrow">Ticket #{selTicket.id}</p><h2>{selTicket.title}</h2>
            <p className="ops-muted">{selTicket.requester_email ? `From ${selTicket.requester_email} · ` : ""}Opened {when(selTicket.created_at)}</p></div>
          <span className="ops-head-actions">
            {staff && ACTIVE.includes(selTicket.status) && <button className="ops-button" onClick={() => quick(selTicket, () => api(`/v1/tickets/${selTicket.id}/close`, { method: "POST", body: "{}" }), "Ticket closed.")}>Close ticket</button>}
            <button className="ops-button" onClick={() => setSelTicket(null)}>Back to list</button>
          </span>
        </div>
        <p className="ticket-body">{selTicket.body || "No description."}</p>
        <div className="ticket-fields">
          <StatusPicker key={`${selTicket.id}-${selTicket.status}`} ticket={selTicket} staff={staff} onSave={(status) => updateTicket({ status })} />
          <label>Priority<select disabled={!staff} value={selTicket.priority} onChange={(e) => updateTicket({ priority: e.target.value })}>
            {["low", "normal", "high", "urgent"].map((p) => <option key={p} value={p}>{p[0].toUpperCase() + p.slice(1)}</option>)}</select></label>
          <label>Category<select disabled={!staff || !formOptions} value={selTicket.category || "general"} onChange={(e) => updateTicket({ category: e.target.value })}>
            {categories.map((category) => <option key={category} value={category}>{labelFor(category)}</option>)}</select></label>
          <label>Owner<input disabled={!staff} placeholder="Unassigned" value={selTicket.assignee || ""} onChange={(e) => setSelTicket({ ...selTicket, assignee: e.target.value })}
            onBlur={(e) => updateTicket({ assignee: e.target.value })} onKeyDown={(e) => { if (e.key === "Enter") { e.preventDefault(); updateTicket({ assignee: selTicket.assignee || "" }); } }} /></label>
          <label>Endpoint<select disabled={!staff} value={selTicket.device_id || ""} onChange={(e) => updateTicket({ device_id: e.target.value ? Number(e.target.value) : null })}>
            <option value="">None</option>{devices.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}</select></label>
          {customers.length > 0 && <label>Customer<select disabled={!staff} value={selTicket.customer_id || ""} onChange={(e) => updateTicket({ customer_id: e.target.value ? Number(e.target.value) : null })}>
            <option value="">None</option>{customers.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></label>}
          <div className="ticket-sla"><span>Response target</span>
            {selTicket.due_at ? <Status tone={isBreached(selTicket) ? "bad" : "neutral"}>{targetLabel(selTicket)}</Status> : <strong>None</strong>}
            {selTicket.due_at && ACTIVE.includes(selTicket.status) && <small>{when(selTicket.due_at)}</small>}</div>
        </div>

        {staff && devices.filter((d) => d.id === selTicket.device_id && d.remote_node_id).map((d) =>
          <TicketRemote key={`${selTicket.id}-${d.id}`} api={api} ticket={selTicket} device={d} onEnded={() => openTicket(selTicket.id)} />)}

        {staff && <ClientDocs key={`docs-${selTicket.id}`} api={api} ticket={selTicket} />}
        {staff && <TicketMoney key={`money-${selTicket.id}`} api={api} ticket={selTicket} />}

        <TicketAssist api={api} ticketId={selTicket.id} onUseReply={(text) => setCommentText(text)} />
        <KnowledgeSuggestions api={api} ticketId={selTicket.id} canEdit={staff} />

        <h3 className="ops-section-title mt-4">Conversation</h3>
        {comments.length === 0 ? <p className="ops-muted">No replies or notes yet.</p> : <ol className="ticket-thread">
          {comments.map((c) => <li key={c.id} className={c.public ? "public" : "internal"}>
            <div className="ticket-thread-head"><strong>{c.author || "Unknown"}</strong><small>{when(c.created_at)}</small>
              <Status tone={c.public ? "good" : "neutral"}>{c.public ? "visible to customer" : "internal note"}</Status></div>
            <p>{c.body}</p></li>)}
        </ol>}
        {staff && <div className="ticket-reply">
          <textarea rows={3} aria-label="Reply or note" placeholder="Add a comment…" value={commentText} onChange={(e) => setCommentText(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) { e.preventDefault(); addComment(); } }} />
          <div className="ops-toolbar">
            <label className="check"><input type="checkbox" checked={commentPublic} onChange={(e) => setCommentPublic(e.target.checked)} />
              Reply to customer (shown in their portal{selTicket.requester_email ? ` · requested by ${selTicket.requester_email}` : ""})</label>
            <button className="ops-button primary" onClick={addComment} disabled={!commentText.trim()}>Post</button>
          </div>
          <div className="inline-fields">
            {canned.length > 0 && <label>Saved replies<select value="" onChange={(e) => { const r = canned.find((x) => x.id === Number(e.target.value)); if (r) setCommentText(commentText.trim() ? `${commentText}\n${r.body}` : r.body); }}>
              <option value="">Insert…</option>{canned.map((r) => <option key={r.id} value={r.id}>{r.title}</option>)}</select></label>}
            {commentText.trim() && !canned.some((r) => r.body === commentText.trim()) && <button type="button" className="ops-link" onClick={saveReply}>Save as a reply</button>}
            {canned.filter((r) => r.body === commentText.trim()).slice(0, 1).map((r) => <button key={r.id} type="button" className="ops-link" onClick={() => removeReply(r)}>Remove this saved reply</button>)}
          </div>
          <small className="ops-muted">{commentPublic ? "The customer sees this reply." : "Only your team sees this note."} Ctrl+Enter posts.</small>
        </div>}
      </section>}

      <div className="ops-toolbar">
        <div className="segmented" role="group" aria-label="Ticket filter">
          {[["active", `Active (${counts.active})`], ["mine", `Mine (${tickets.filter(isMine).length})`], ["unassigned", `Unassigned (${counts.unassigned})`], ["breached", `Past SLA (${counts.breached})`], ["done", "Resolved and closed"], ["all", "All"]].map(([k, l]) =>
            <button key={k} aria-pressed={filter === k} onClick={() => setFilter(k)}>{l}</button>)}
        </div>
        <input aria-label="Search tickets" placeholder="Search title, requester, owner or #id" value={search} onChange={(e) => setSearch(e.target.value)} />
      </div>
      {shown.length ? <DataTable columns={["Ticket", "Status", "Priority", "Endpoint", "Owner", "Response target", ""]}>
        {shown.map((t) => <tr key={t.id} className={selTicket?.id === t.id ? "selected" : ""}>
          <td><button type="button" className="ticket-title" onClick={() => openTicket(t.id)}>{t.title}</button>
            <small>#{t.id}{t.requester_email ? ` · ${t.requester_email}` : ""}{t.body ? ` · ${t.body.slice(0, 80)}` : ""}</small></td>
          <td><Status tone={statusTone(t.status)}>{STATUS_LABEL[t.status] || t.status}</Status></td>
          <td><Status tone={priorityTone(t.priority)}>{t.priority}</Status></td>
          <td>{host(t.device_id) || "—"}</td>
          <td>{t.assignee || <span className="ops-muted">Unassigned</span>}</td>
          <td>{t.due_at ? <span title={when(t.due_at)} className={isBreached(t) ? "text-bad" : ""}>{targetLabel(t)}</span> : "—"}</td>
          <td className="row-actions">{staff && <>
            {t.status === "open" && <button className="ops-link" onClick={() => quick(t, () => api(`/v1/tickets/${t.id}`, { method: "PATCH", body: JSON.stringify({ status: "in_progress" }) }))}>Start</button>}
            {ACTIVE.includes(t.status) && <button className="ops-link" onClick={() => quick(t, () => api(`/v1/tickets/${t.id}/close`, { method: "POST", body: "{}" }))}>Close</button>}
          </>}</td>
        </tr>)}
      </DataTable> : <Empty title={tickets.length ? "No tickets match" : "No tickets yet"}>{tickets.length ? "Change the filter or search." : "Create one above, or let customers open them from the portal or by email."}</Empty>}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Admin                                                               */
/* ------------------------------------------------------------------ */

export function AdminPage(props) {
  const { api, orgId, claims, devices, tickets, users, approvals, killSwitch, setKillSwitch, runAction, load,
    newUser, setNewUser, passwordForm, setPasswordForm, changePassword, passwordNotice,
    pushToken, setPushToken, pushTokens, pushResult, setPushResult, loadPush } = props;
  const admin = ["admin", "manager"].includes(claims?.role);
  const pending = approvals.filter((a) => a.status === "pending");
  const roleHelp = { admin: "Everything, including users and the kill switch", manager: "Operate and approve; add people",
    engineer: "Day-to-day work; needs approval for privileged actions", auditor: "Read-only, including evidence and recordings", viewer: "Read-only dashboards" };

  return (
    <div className="ops-page">
      <PageHead eyebrow="Platform" title="Admin" description="People and roles, approvals waiting on a human, the emergency automation stop, and your own sign-in." />
      <Metrics items={[
        ["People", users.filter((u) => !u.disabled_at).length, `${users.filter((u) => !u.disabled_at && ["admin", "manager"].includes(u.role)).length} can approve`],
        ["Waiting for approval", pending.length, pending.length ? "Review below" : "Nothing waiting"],
        ["Endpoints", devices.length, `${devices.filter((d) => d.agent_version).length} with an agent`],
        ["Automation", killSwitch?.engaged ? "Frozen" : "Running", killSwitch?.engaged ? "Kill switch engaged" : "Kill switch off"],
      ]} />

      <div className="admin-grid">
        <AiModelSettings api={api} isAdmin={claims?.role === "admin"} />
        <section className="card ops-section" aria-label="Users">
          <h2 className="ops-section-title">People and roles</h2>
          <People api={api} claims={claims} users={users} roleHelp={roleHelp} load={load} />
          {users.filter((u) => !u.disabled_at).length < 2 && <p className="ops-note">Add a second admin or manager: approvals, terminal access and change sign-off need two people.</p>}
          {admin && <form className="admin-add" onSubmit={(e) => { e.preventDefault(); runAction(async () => { await api("/v1/auth/users", { method: "POST", body: JSON.stringify({ org_id: orgId, ...newUser }) }); setNewUser({ email: "", password: "", role: "engineer" }); load(); }, "User added."); }}>
            <h3 className="ops-section-title">Add a person</h3>
            <label>Email<input type="email" required placeholder="email" value={newUser.email} onChange={(e) => setNewUser({ ...newUser, email: e.target.value })} /></label>
            <label>Temporary password<PasswordInput type="password" required minLength={8} autoComplete="new-password" placeholder="password (min 8)" value={newUser.password} onChange={(e) => setNewUser({ ...newUser, password: e.target.value })} /></label>
            <label>Role<select value={newUser.role} onChange={(e) => setNewUser({ ...newUser, role: e.target.value })}>
              {Object.keys(roleHelp).filter((r) => r !== "admin" || claims.role === "admin").map((r) => <option key={r} value={r}>{r[0].toUpperCase() + r.slice(1)}</option>)}</select></label>
            <small className="ops-muted">{roleHelp[newUser.role]}</small>
            <button className="ops-button primary" type="submit">Add user</button>
          </form>}
        </section>

        <section className="card ops-section" aria-label="Approvals">
          <h2 className="ops-section-title">Approvals</h2>
          <p className="ops-muted">Actions proposed by AI or automations wait here until a person decides.</p>
          {approvals.length === 0 ? <Empty title="Nothing to approve">Proposals from the AI copilot and automations appear here.</Empty>
            : <ul className="admin-approvals">{approvals.slice(0, 30).map((a) => <li key={a.id}>
              <span><strong>#{a.id} · {a.kind}</strong><small>{a.description} · requested by {a.requester_kind}</small></span>
              <span className="ops-head-actions">
                <Status tone={a.status === "pending" ? "warn" : a.status === "approved" ? "good" : "bad"}>{a.status}</Status>
                {admin && a.status === "pending" && <>
                  <button className="ops-button primary" onClick={() => runAction(async () => { await api(`/v1/approvals/${a.id}/approve`, { method: "POST", body: "{}" }); load(); }, `Approval #${a.id} approved.`)}>Approve</button>
                  <button className="ops-button" onClick={() => runAction(async () => { await api(`/v1/approvals/${a.id}/deny`, { method: "POST", body: "{}" }); load(); }, `Approval #${a.id} denied.`)}>Deny</button></>}
                <ApprovalDetails api={api} id={a.id} />
              </span></li>)}</ul>}
        </section>

        <section className={`card ops-section kill-switch ${killSwitch?.engaged ? "engaged" : ""}`} aria-label="Kill switch">
          <h2 className="ops-section-title">Emergency stop (kill switch)</h2>
          <p className="ops-muted">Freezes every script run, automation and AI remediation across the workspace until released. Use it if automation is doing harm. Engaging and releasing are both signed and recorded.</p>
          {killSwitch?.engaged && <p className="ops-note">Engaged{killSwitch.reason ? `: ${killSwitch.reason}` : ""}. Nothing automated will run.</p>}
          {admin && <button className={killSwitch?.engaged ? "ops-button primary" : "ops-button danger"} onClick={async () => {
            if (!killSwitch?.engaged && !await askConfirm("Engage the kill switch? All scripts, automations and remediations stop until it is released.")) return;
            runAction(async () => {
              await api("/v1/ops/kill-switch", { method: "POST", body: JSON.stringify({ engaged: !killSwitch?.engaged, reason: "operator console toggle" }) });
              const ks = await api("/v1/ops/kill-switch");
              setKillSwitch(ks);
              return ks;
            }, (ks) => (ks.engaged ? "Kill switch engaged: all automations frozen." : "Kill switch released."));
          }}>{killSwitch?.engaged ? "Release kill switch" : "Engage kill switch"}</button>}
        </section>

        <section className="card ops-section" aria-label="My password">
          <h2 className="ops-section-title">My sign-in password</h2>
          <p className="ops-muted">Set a password after signing in with Google or creating the workspace. If you already have one, enter it first.</p>
          <form className="admin-add" onSubmit={(e) => { e.preventDefault(); changePassword(); }}>
            <label>Current password<PasswordInput type="password" autoComplete="current-password" value={passwordForm.current_password} onChange={(e) => setPasswordForm({ ...passwordForm, current_password: e.target.value })} placeholder="If you have one" /></label>
            <label>New password<PasswordInput type="password" autoComplete="new-password" minLength={12} value={passwordForm.new_password} onChange={(e) => setPasswordForm({ ...passwordForm, new_password: e.target.value })} placeholder="12 or more characters" /></label>
            <label>Confirm new password<PasswordInput type="password" autoComplete="new-password" value={passwordForm.confirm_password} onChange={(e) => setPasswordForm({ ...passwordForm, confirm_password: e.target.value })} /></label>
            <button className="ops-button primary" type="submit">Update password</button>
            {passwordNotice && <p role="status" className="ops-note">{passwordNotice}</p>}
          </form>
        </section>
      </div>

      <PlanPanel api={api} canWrite={admin} />

      <details className="card ops-section admin-more">
        <summary>More settings: endpoint types and mobile push notifications</summary>
        <h3 className="ops-section-title mt-4">Endpoints by type</h3>
        <div className="admin-types">{DEVICE_TYPES.map((t) => <div key={t}><strong>{devices.filter((d) => d.device_type === t).length}</strong><span>{t.replace("_", " ")}</span></div>)}</div>
        <h3 className="ops-section-title mt-4">Mobile push notifications (Firebase)</h3>
        <p className="ops-muted">Register a Firebase Cloud Messaging token from the ProofOS mobile app to receive alerts on a phone.</p>
        <div className="admin-add">
          <label>Device token<input value={pushToken} onChange={(e) => setPushToken(e.target.value)} placeholder="FCM device token" /></label>
          <button className="ops-button" onClick={() => runAction(async () => {
            if (!pushToken.trim()) return;
            await api("/v1/push/register", { method: "POST", body: JSON.stringify({ org_id: orgId, user_id: Number(claims.sub) || users[0]?.id, fcm_token: pushToken.trim(), platform: "web" }) });
            setPushToken("");
            loadPush();
          }, "Push token registered.")}>Register token</button>
          <button className="ops-button" onClick={async () => { try { setPushResult(await api(`/v1/push/test?org_id=${orgId}`, { method: "POST", body: "{}" })); } catch (e) { setPushResult({ error: e.message }); } }}>Send test push</button>
        </div>
        {pushTokens.length ? <ul className="admin-users">{pushTokens.map((t) => <li key={t.id}><span><code>{t.fcm_token.slice(0, 40)}…</code></span><Status>{t.platform}</Status></li>)}</ul>
          : <p className="ops-muted">No phones registered.</p>}
        {pushResult && <p className="ops-note">{pushResult.error ? `Test failed: ${pushResult.error}` : `Test sent: ${JSON.stringify(pushResult)}`}</p>}
      </details>
    </div>
  );
}
