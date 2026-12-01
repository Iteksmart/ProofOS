import React, { useEffect, useState } from "react";
import { DataTable, Empty, Metrics, PageHead, Status } from "./Operations";
import { relative } from "./shared";

const STATUS_TONE = { new: "neutral", qualified: "warn", contacted: "good", replied: "good", demo: "good", customer: "good", lost: "neutral", unsubscribed: "bad" };
const STATUSES = ["new", "qualified", "contacted", "replied", "demo", "customer", "lost", "unsubscribed"];

/* Sales for iTechSmart's own business (operator only): leads, AI qualification, and email you approve. */
export function SalesPage({ api }) {
  const [data, setData] = useState({ leads: [], postal_address_set: true });
  const [open, setOpen] = useState(null);
  const [error, setError] = useState("");
  const load = () => api("/v1/sales/leads").then(setData).catch((e) => setError(e.message));
  useEffect(() => { load(); const t = setInterval(load, 30000); return () => clearInterval(t); }, []);
  const leads = data.leads;
  const waiting = leads.filter((l) => l.emails.some((e) => e.status === "draft")).length;
  return (
    <div className="ops-page">
      <PageHead eyebrow="Sales" title="Leads and outreach" description="Demo requests from the website. Nemotron scores each lead and drafts the first email; nothing is sent until you approve the exact text. Follow-ups go out on their own only for leads you switch them on for, and stop on unsubscribe, reply or sign-up." />
      {error && <p role="alert">{error}</p>}
      {!data.postal_address_set && <p className="ops-note" role="alert"><strong>Sales email is paused.</strong> US law (CAN-SPAM) requires a postal address in every sales email. Add <code>PROOFOS_POSTAL_ADDRESS</code> (a street address or PO box) to the server settings.</p>}
      <Metrics items={[
        ["Waiting for you", waiting, "Drafts to approve"],
        ["New and qualified", leads.filter((l) => ["new", "qualified"].includes(l.status)).length, "Not contacted yet"],
        ["In conversation", leads.filter((l) => ["contacted", "replied", "demo"].includes(l.status)).length, "Contacted, replied or demo booked"],
        ["Customers", leads.filter((l) => l.status === "customer").length, "Leads who signed up"],
      ]} />
      {leads.length ? <DataTable columns={["Lead", "Fit", "Status", "Emails", ""]}>
        {leads.map((l) => <React.Fragment key={l.id}>
          <tr>
            <td><strong>{l.name}</strong><small>{[l.company, l.email, l.company_type === "msp" ? "MSP" : l.company_type === "internal_it" ? "Internal IT" : "", l.endpoints_estimate ? `${l.endpoints_estimate} endpoints` : ""].filter(Boolean).join(" · ")}</small><small className="ops-muted">asked {relative(l.created_at)}</small></td>
            <td>{l.score === null ? <span className="ops-muted">scoring…</span> : <strong>{l.score}/100</strong>}{l.ai_summary && <small>{l.ai_summary}</small>}</td>
            <td><Status tone={STATUS_TONE[l.status]}>{l.status}</Status>{l.auto_followup && <small>follow-ups on</small>}</td>
            <td>{l.emails.filter((e) => e.status === "sent").length} sent{l.emails.some((e) => e.status === "draft") && <> · <Status tone="warn">draft waiting</Status></>}</td>
            <td><button className="ops-link" onClick={() => setOpen(open === l.id ? null : l.id)}>{open === l.id ? "Close" : "Open"}</button></td>
          </tr>
          {open === l.id && <tr><td colSpan={5}><LeadDetail api={api} lead={l} onChange={setData} reload={load} /></td></tr>}
        </React.Fragment>)}
      </DataTable> : <Empty title="No leads yet">Demo requests from the website's Book a demo form appear here, scored and with a drafted first email.</Empty>}
    </div>
  );
}

function LeadDetail({ api, lead, reload }) {
  const draft = lead.emails.find((e) => e.status === "draft");
  const [subject, setSubject] = useState(draft?.subject || "");
  const [body, setBody] = useState(draft?.body || "");
  const [followups, setFollowups] = useState(lead.consent);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  useEffect(() => { setSubject(draft?.subject || ""); setBody(draft?.body || ""); }, [draft?.id, draft?.body_sha256]);
  const edited = draft && (subject !== draft.subject || body !== draft.body);
  async function act(fn, done) { setBusy(true); setNote(""); try { await fn(); setNote(done); await reload(); } catch (e) { setNote(e.message); } finally { setBusy(false); } }
  return (
    <div className="lead-detail">
      {lead.message && <p><strong>Their message:</strong> {lead.message}</p>}
      {lead.score_reasons.length > 0 && <ul className="ops-muted">{lead.score_reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>}
      <div className="ops-toolbar"><label>Status <select value={lead.status} onChange={(e) => act(() => api(`/v1/sales/leads/${lead.id}`, { method: "PATCH", body: JSON.stringify({ status: e.target.value }) }), "Status updated.")}>{STATUSES.map((s) => <option key={s}>{s}</option>)}</select></label>
        {lead.auto_followup && <button className="ops-link" onClick={() => act(() => api(`/v1/sales/leads/${lead.id}`, { method: "PATCH", body: JSON.stringify({ auto_followup: false }) }), "Follow-ups stopped.")}>Stop follow-ups</button>}</div>
      {draft ? <section className="card ops-section" aria-label="Draft email">
        <h3 className="ops-section-title">Email #{draft.step} · drafted by {draft.drafted_by.startsWith("n8n") ? "Nemotron" : draft.drafted_by}</h3>
        <label className="field"><span>Subject</span><input className="field-input" value={subject} onChange={(e) => setSubject(e.target.value)} maxLength={200} /></label>
        <label className="field"><span>Body (your postal address and an unsubscribe link are added when it is sent)</span><textarea className="field-input" rows={9} value={body} onChange={(e) => setBody(e.target.value)} /></label>
        {draft.step === 1 && <label className="toggle-inline"><input type="checkbox" checked={followups} disabled={!lead.consent} onChange={(e) => setFollowups(e.target.checked)} /> Also send up to 5 follow-ups automatically (days 2, 5, 7, 10 and 14), each drafted by Nemotron; they stop on unsubscribe, reply or sign-up</label>}
        <div className="ops-toolbar">
          {edited ? <button className="ops-button primary" disabled={busy} onClick={() => act(() => api(`/v1/sales/emails/${draft.id}`, { method: "PUT", body: JSON.stringify({ subject, body }) }), "Saved. Review, then approve.")}>Save changes</button>
            : <button className="ops-button primary" disabled={busy} onClick={() => act(() => api(`/v1/sales/emails/${draft.id}/approve`, { method: "POST", body: JSON.stringify({ body_sha256: draft.body_sha256, auto_followup: followups }) }), `Sent to ${lead.email}.`)}>Approve and send</button>}
          <button className="ops-link danger" disabled={busy} onClick={() => act(() => api(`/v1/sales/emails/${draft.id}/reject`, { method: "POST", body: "{}" }), "Draft rejected; Nemotron will draft another on its next run if the lead is still open.")}>Reject draft</button>
        </div>
      </section> : <p className="ops-muted">No draft waiting.</p>}
      {lead.emails.filter((e) => e.status !== "draft").map((e) => <details key={e.id}><summary>#{e.step} {e.subject} · <Status tone={e.status === "sent" ? "good" : e.status === "failed" ? "bad" : "neutral"}>{e.status}</Status>{e.sent_at ? ` ${relative(e.sent_at)}` : ""}{e.approved_by ? ` · ${e.approved_by}` : ""}</summary><pre className="ops-code">{e.body}</pre>{e.error && <p role="alert">{e.error}</p>}</details>)}
      {note && <p role="status" className="ops-muted">{note}</p>}
    </div>
  );
}
