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
                <select className="ops-input" aria-label={`Apply ${p.title} to a ticket`} value="" disabled={busy}
                  onChange={(e) => e.target.value && act(() => post(`/v1/playbooks/${p.id}/apply`, { ticket_id: Number(e.target.value) }), `Added to ticket #${e.target.value} as an internal note.`)}>
                  <option value="">Apply to an open ticket…</option>
                  {data.open_tickets.map((t) => <option key={t.id} value={t.id}>#{t.id} {t.title}</option>)}
                </select>
              )}{" "}
              {canApprove && <button className="ops-link" disabled={busy} onClick={() => window.confirm(`Delete the playbook "${p.title}"?`) && act(() => api(`/v1/playbooks/${p.id}`, { method: "DELETE" }), "Playbook deleted.")}>Delete</button>}
            </div>
          )}
        </article>
      ))}
    </div>
  );
}
