import { askConfirm } from "./ConfirmDialog.jsx";
import React, { useEffect, useState } from "react";
import { Empty, PageHead } from "./Operations";

export function PlaybooksPage({ api, canWrite, canApprove }) {
  const [data, setData] = useState(null);
  const [source, setSource] = useState("");
  const [edit, setEdit] = useState(null);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const load = async () => { try { setData(await api("/v1/playbooks")); } catch (e) { setError(e.message); } };
  useEffect(() => { load(); }, []);
  const act = async (fn, ok) => {
    setError(""); setNote(""); setBusy(true);
    try { await fn(); await load(); setNote(ok); } catch (e) { setError(e.message); } finally { setBusy(false); }
  };
  const post = (path, body, method = "POST") => api(path, { method, body: JSON.stringify(body || {}) });
  const draft = () => act(async () => { setEdit(await post("/v1/playbooks/draft", { ticket_id: Number(source) })); setSource(""); }, "Draft ready. Check every step, then approve it.");
  const save = () => act(async () => { await post(`/v1/playbooks/${edit.id}`, { title: edit.title, problem: edit.problem, steps: edit.steps }, "PUT"); setEdit(null); }, "Saved as a draft.");

  return (
    <div className="ops-page">
      <PageHead eyebrow="Operations" title="Playbooks" description="Turn a resolved ticket into steps your team can reuse. An admin or manager approves each version and it is signed into the proof ledger. A playbook never runs anything by itself." />
      {error && <p className="ops-note" role="alert">{error}</p>}
      {note && <p className="ops-note" role="status">{note}</p>}
      {canWrite && data && (
        <div className="card form-row ops-toolbar">
          <select className="ops-input" aria-label="Resolved ticket" value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="">Choose a resolved ticket…</option>
            {data.resolved_tickets.map((t) => <option key={t.id} value={t.id}>#{t.id} {t.title}</option>)}
          </select>
          <button className="ops-button primary" disabled={!source || busy} onClick={draft}>{busy ? "Working…" : "Draft playbook"}</button>
          {busy && <small role="status" className="ops-muted">Working on it. A draft can take up to a minute.</small>}
        </div>
      )}
      {edit && (
        <div className="card ops-form">
          <input className="ops-input" aria-label="Title" value={edit.title} onChange={(e) => setEdit({ ...edit, title: e.target.value })} />
          <textarea className="ops-input" aria-label="Problem" rows={3} value={edit.problem} onChange={(e) => setEdit({ ...edit, problem: e.target.value })} />
          <textarea className="ops-input" aria-label="Steps" rows={12} value={edit.steps} onChange={(e) => setEdit({ ...edit, steps: e.target.value })} />
          <div><button className="ops-button primary" disabled={busy} onClick={save}>Save draft</button> <button className="ops-button" onClick={() => setEdit(null)}>Close</button></div>
        </div>
      )}
      {data && data.playbooks.length === 0 && <Empty title="No playbooks yet">Resolve a ticket, then draft a playbook from it.</Empty>}
      {(data?.playbooks || []).map((p) => (
        <article className="card ops-form" key={p.id}>
          <h3>{p.title}</h3>
          <p className="ops-muted">{p.status === "approved" ? `Approved by ${p.approved_by}` : "Draft"} · version {p.version} · used {p.uses} time(s){p.drafted_by === "nemotron" ? " · drafted by Nemotron" : ""}</p>
          {p.problem && <p>{p.problem}</p>}
          <pre style={{ whiteSpace: "pre-wrap" }}>{p.steps}</pre>
          {canWrite && (
            <div>
              <button className="ops-link" onClick={() => setEdit(p)}>Edit</button>{" "}
              {p.status === "draft" && canApprove && <button className="ops-link" disabled={busy} onClick={() => act(() => post(`/v1/playbooks/${p.id}/approve`), "Approved and signed.")}>Approve</button>}
              {p.status === "approved" && (
                <form style={{ display: "inline" }} onSubmit={async (e) => {
                  e.preventDefault();
                  const form = e.currentTarget;
                  const ticket = Number(new FormData(form).get("ticket"));
                  if (!ticket || !await askConfirm(`Add the steps of "${p.title}" to ticket #${ticket} as an internal note?`, { confirmLabel: "Apply" })) return;
                  act(() => post(`/v1/playbooks/${p.id}/apply`, { ticket_id: ticket }), `Added to ticket #${ticket} as an internal note.`);
                  form.reset();
                }}>
                  <select className="ops-input" name="ticket" required aria-label={`Apply ${p.title} to a ticket`} defaultValue="" disabled={busy}>
                    <option value="">{data.open_tickets.length ? "Choose an open ticket…" : "No open tickets in this workspace"}</option>
                    {data.open_tickets.map((t) => <option key={t.id} value={t.id}>#{t.id} {t.title}</option>)}
                  </select>{" "}
                  <button type="submit" className="ops-button" disabled={busy}>Apply</button>
                </form>
              )}{" "}
              {canApprove && <button className="ops-link" disabled={busy} onClick={async () => await askConfirm(`Delete the playbook "${p.title}"?`) && act(() => api(`/v1/playbooks/${p.id}`, { method: "DELETE" }), "Playbook deleted.")}>Delete</button>}
            </div>
          )}
        </article>
      ))}
    </div>
  );
}
