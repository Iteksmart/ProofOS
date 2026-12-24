import React, { useEffect, useState } from "react";
import { askConfirm } from "./ConfirmDialog.jsx";

const cap = (r) => r[0].toUpperCase() + r.slice(1);
const when = (t) => (t ? new Date(t).toLocaleString() : "never");
const DEFAULT_ROLES = ["viewer", "auditor", "engineer", "manager"]; // administrator only through a group, on purpose

/** Connect Microsoft Entra ID, Okta or another SCIM identity provider, and choose which of its groups give which role. */
export default function Provisioning({ api, reload }) {
  const [state, setState] = useState(null);
  const [role, setRole] = useState("viewer");
  const [key, setKey] = useState("");
  const [note, setNote] = useState(null); // {error, text}
  const [busy, setBusy] = useState(false);
  const address = `${window.location.origin}/v1/scim/v2`;

  const load = () => api("/v1/scim/connection").then((r) => { setState(r); if (r.connected) setRole(r.default_role); }).catch((e) => setNote({ error: true, text: e.message }));
  useEffect(() => { load(); }, []);

  async function run(question, path, method, body, done) {
    if (question && !await askConfirm(question)) return;
    setBusy(true);
    setNote(null);
    try {
      const r = await api(`/v1/scim/connection${path}`, { method, body: JSON.stringify(body || {}) });
      setKey(r.key || "");
      if (done) setNote({ text: done });
      await load();
      reload?.();
    } catch (e) {
      setNote({ error: true, text: e.message });
    } finally {
      setBusy(false);
    }
  }

  if (!state) return note ? <p role="alert">{note.text}</p> : null;
  const rolePicker = (onChange) => (
    <label>Role for new people<select value={role} disabled={busy} onChange={onChange}>{DEFAULT_ROLES.map((r) => <option key={r} value={r}>{cap(r)}</option>)}</select></label>
  );
  return (
    <section className="card ops-section provisioning" aria-label="Provisioning">
      <h2 className="ops-section-title">Provisioning from your identity provider</h2>
      <p className="ops-muted">Microsoft Entra ID, Okta or another SCIM 2.0 provider adds people to ProofOS, sets their role from their groups, and turns them off when they leave.</p>
      {note && <p className={note.error ? "ops-error" : "ops-note"} role={note.error ? "alert" : "status"}>{note.text}</p>}

      {!state.connected && (state.available ? <>
        {rolePicker((e) => setRole(e.target.value))}
        <button type="button" className="ops-button primary" disabled={busy} onClick={() => run("", "", "POST", { default_role: role })}>Connect</button>
      </> : <p className="ops-note">Provisioning is part of the Professional plan.</p>)}

      {state.connected && <>
        <label>Tenant URL (Entra ID) or Base URL (Okta)<input readOnly value={address} onFocus={(e) => e.target.select()} /></label>
        {key && <div className="ops-note" role="status">
          <label>Secret token. Copy it now; it is not shown again.<input readOnly value={key} onFocus={(e) => e.target.select()} /></label>
          <button type="button" className="ops-button" onClick={() => navigator.clipboard?.writeText(key)}>Copy</button>
        </div>}
        <p className="ops-muted">{state.people} {state.people === 1 ? "person" : "people"} managed. Last request from your provider: {when(state.last_used_at)}.</p>
        {state.problem && <div className="ops-error" role="alert"><p>{when(state.problem_at)}: {state.problem}</p>
          <button type="button" className="ops-link" disabled={busy} onClick={() => run("", "/problem", "DELETE")}>Dismiss</button></div>}
        {rolePicker((e) => run("", "", "PATCH", { default_role: e.target.value }, `People added from now on start as ${e.target.value}.`))}

        <h3 className="ops-section-title">Groups and roles</h3>
        {state.groups.length ? <ul className="admin-users">{state.groups.map((g) => (
          <li key={g.id} aria-label={g.name}>
            <span><strong>{g.name}</strong><small>{g.members} {g.members === 1 ? "member" : "members"}</small></span>
            <select aria-label={`Role for the group ${g.name}`} value={g.role} disabled={busy}
              onChange={(e) => run(e.target.value
                ? `Give everyone in ${g.name} the ${e.target.value} role? It replaces a role you set by hand. Anyone whose role changes is signed out.`
                : `Stop ${g.name} from giving a role? Members with no other group role go back to ${role} and are signed out.`,
              `/groups/${g.id}`, "PATCH", { role: e.target.value }, `${g.name} is saved.`)}>
              <option value="">No role</option>
              {["viewer", "auditor", "engineer", "manager", "admin"].map((r) => <option key={r} value={r}>{cap(r)}</option>)}
            </select>
          </li>))}</ul> : <p className="ops-muted">No groups yet. Groups you assign to ProofOS at your provider appear here, and you choose a role for each. Someone in several groups gets the highest one.</p>}

        <div className="person-actions">
          {state.available && <button type="button" className="ops-link" disabled={busy} onClick={() => run("Replace the secret token? The current one stops working at once, so changes stop until you paste the new one at your provider.", "", "POST", { default_role: role })}>Replace token</button>}
          <button type="button" className="ops-link danger" disabled={busy} onClick={() => run("Disconnect your identity provider? People keep the access they have now, but someone who leaves will no longer be turned off for you.", "", "DELETE", {}, "Disconnected. You manage people by hand again.")}>Disconnect</button>
        </div>
      </>}
      <p className="ops-muted">New people have no password. They sign in with Google or your single sign-on, or choose “Forgot password” to set one.</p>
    </section>
  );
}
