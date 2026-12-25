import React, { useState } from "react";
import { askConfirm } from "./ConfirmDialog.jsx";
import { Status } from "./Operations";

const cap = (r) => r[0].toUpperCase() + r.slice(1);

/** Everyone in the workspace. Admins can change a colleague's role, sign them out, turn them off or remove them. */
export default function People({ api, claims, users, roleHelp, load }) {
  const [busy, setBusy] = useState(0);
  const [note, setNote] = useState(null); // {error, lines}
  const isAdmin = claims?.role === "admin";

  async function run(u, question, path, method, done, body) {
    if (question && !await askConfirm(question)) return;
    setBusy(u.id);
    setNote(null);
    try {
      const r = await api(`/v1/auth/users/${u.id}${path}`, { method, body: JSON.stringify(body || {}) });
      setNote({ lines: [done, ...(r.notes || [])] });
      await load();
    } catch (e) {
      setNote({ error: true, lines: [e.message] });
    } finally {
      setBusy(0);
    }
  }

  if (!users.length) return <p className="ops-muted">No users yet.</p>;
  return (
    <>
      {note && <div className={note.error ? "ops-error" : "ops-note"} role={note.error ? "alert" : "status"}>{note.lines.map((l) => <p key={l}>{l}</p>)}</div>}
      <ul className="admin-users">
        {users.map((u) => {
          const off = Boolean(u.disabled_at);
          const mine = String(u.id) === String(claims?.sub);
          const wait = busy === u.id;
          const byProvider = u.scim_state === "off"; // only the identity provider can turn them on again
          const about = byProvider ? "Turned off by your identity provider." : off ? "Turned off. Cannot sign in." : [mine ? `${roleHelp[u.role]} (you)` : roleHelp[u.role], u.role_from_groups && "Role from a group at your identity provider"].filter(Boolean).join(". ");
          return (
            <li key={u.id} aria-label={u.email} className="person-row">
              <span><strong>{u.email}</strong>{u.display_name && <small>{u.display_name}</small>}<small>{about}</small></span>
              {isAdmin && !mine ? (
                <div className="person-actions">
                  <select aria-label={`Role for ${u.email}`} value={u.role} disabled={wait || off || u.role_from_groups}
                    onChange={(e) => run(u, `Change ${u.email} from ${u.role} to ${e.target.value}? They are signed out and any temporary access ends.`, "/role", "PATCH", `${u.email} is now ${e.target.value}.`, { role: e.target.value })}>
                    {Object.keys(roleHelp).map((r) => <option key={r} value={r}>{cap(r)}</option>)}
                  </select>
                  {byProvider ? null : off
                    ? <button type="button" className="ops-link" disabled={wait} onClick={() => run(u, "", "/activate", "POST", `${u.email} can sign in again.`)}>Turn on</button>
                    : <>
                      <button type="button" className="ops-link" disabled={wait} onClick={() => run(u, `Turn off multi-factor sign-in for ${u.email} and remove their passkeys? Do this if they lost a device. They sign in with their password and set both up again.`, "/mfa-reset", "POST", "Multi-factor sign-in reset.")}>Reset MFA and passkeys</button>
                      <button type="button" className="ops-link" disabled={wait} onClick={() => run(u, `Sign ${u.email} out on every device? Open remote sessions and temporary access end too. They can sign in again.`, "/end-sessions", "POST", `${u.email} is signed out everywhere.`)}>Sign out everywhere</button>
                      <button type="button" className="ops-link" disabled={wait} onClick={() => run(u, `Turn off ${u.email}? They are signed out now and cannot sign in until you turn them back on. Their on-call shifts and alerts end.`, "/deactivate", "POST", `${u.email} is turned off.`)}>Turn off</button>
                    </>}
                  <button type="button" className="ops-link danger" disabled={wait} onClick={() => run(u, `Remove ${u.email} for good? This cannot be undone. Their time entries, approvals and signed records stay, and their open tickets become unassigned.`, "", "DELETE", `${u.email} was removed.`)}>Remove</button>
                </div>
              ) : <Status tone={["admin", "manager"].includes(u.role) ? "good" : "neutral"}>{u.role}</Status>}
            </li>
          );
        })}
      </ul>
    </>
  );
}
