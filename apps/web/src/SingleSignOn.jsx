import React, { useEffect, useRef, useState } from "react";
import { askConfirm } from "./ConfirmDialog.jsx";

const when = (t) => (t ? new Date(t).toLocaleString() : "never");
const EXPIRY_WARNING_DAYS = 30;

/** Connect the workspace to its own SAML identity provider: addresses, metadata, a test, then on. */
export default function SingleSignOn({ api, result }) {
  const [state, setState] = useState(null);
  const [note, setNote] = useState(result || null); // {error, text}
  const [busy, setBusy] = useState(false);
  const [editing, setEditing] = useState(false);
  const [url, setUrl] = useState("");
  const [xml, setXml] = useState("");
  const card = useRef(null);

  useEffect(() => { api("/v1/sso/connection").then(setState).catch((e) => setNote({ error: true, text: e.message })); }, []);
  const loaded = !!state;
  useEffect(() => { // back from a test: this card is far down a long page
    if (result) setNote(result);
    if (result && loaded) card.current?.scrollIntoView({ block: "start" });
  }, [result, loaded]);

  async function run(question, path, method, body, done) {
    if (question && !await askConfirm(question)) return;
    setBusy(true);
    setNote(null);
    try {
      const r = await api(`/v1/sso/connection${path}`, { method, body: JSON.stringify(body || {}) });
      if (r.url) { window.location.assign(r.url); return; }
      setState(method === "DELETE" ? await api("/v1/sso/connection") : r);
      setEditing(false); setUrl(""); setXml("");
      if (done) setNote({ text: done });
    } catch (e) {
      setNote({ error: true, text: e.message });
    } finally {
      setBusy(false);
    }
  }

  if (!state) return note ? <p role="alert">{note.text}</p> : null;
  const address = (label, value) => <label>{label}<input readOnly value={value} onFocus={(e) => e.target.select()} /></label>;
  const saveProvider = (event) => {
    event.preventDefault();
    run("", "/provider", "PUT", { metadata_url: url, metadata_xml: xml }, "Provider saved.");
  };
  const expires = state.certificate_expires_at ? new Date(state.certificate_expires_at) : null;
  const expiring = expires && expires - Date.now() < EXPIRY_WARNING_DAYS * 86400000;
  return (
    <section ref={card} className="card ops-section provisioning sso-card" aria-label="Single sign-on">
      <h2 className="ops-section-title">Single sign-on</h2>
      <p className="ops-muted">People sign in to this workspace with their work account at Microsoft Entra ID, Okta, Google Workspace or another SAML 2.0 provider.</p>
      {note && <p className={note.error ? "ops-error" : "ops-note"} role={note.error ? "alert" : "status"}>{note.text}</p>}

      {!state.available && <p className="ops-note">Single sign-on is part of the Professional plan.{state.enabled ? " It is paused: people sign in with a password or Google until the plan includes it again." : ""}</p>}
      {!state.connected && state.available && <button type="button" className="ops-button primary" disabled={busy} onClick={() => run("", "", "POST")}>Set up single sign-on</button>}

      {state.connected && <>
        <h3 className="ops-section-title">1. Enter these at your provider</h3>
        {address("Reply URL (Entra ID) or Single sign-on URL (Okta)", state.acs_url)}
        {address("Identifier (Entra ID) or Audience URI (Okta)", state.entity_id)}
        {address("Sign on URL (Entra ID). Also works as a bookmark for your team", state.login_url)}

        <h3 className="ops-section-title">2. Tell ProofOS about your provider</h3>
        {state.provider && <p className="ops-muted">Connected to {state.provider}. {expires && `Its certificate is valid until ${expires.toLocaleDateString()}.`}</p>}
        {expiring && <p className="ops-error" role="alert">{state.metadata_url
          ? "The certificate runs out soon. ProofOS picks up the new one from your metadata address when your provider starts using it."
          : "The certificate runs out soon. Paste your provider's new metadata here when it has one, or sign-in stops working."}</p>}
        {(!state.provider || editing) ? <form className="provisioning" onSubmit={saveProvider}>
          <label>Metadata address<input type="url" value={url} disabled={!!xml} placeholder="https://" onChange={(e) => setUrl(e.target.value)} /></label>
          <label>Or paste the metadata XML<textarea rows={4} value={xml} disabled={!!url} onChange={(e) => setXml(e.target.value)} /></label>
          <div className="person-actions">
            <button type="submit" className="ops-button primary" disabled={busy || !(url || xml)}>Save provider</button>
            {editing && <button type="button" className="ops-link" onClick={() => setEditing(false)}>Cancel</button>}
          </div>
        </form> : <button type="button" className="ops-link" disabled={busy || !state.available} onClick={() => setEditing(true)}>Change provider or certificate</button>}

        {state.provider && <>
          <h3 className="ops-section-title">3. Test it, then turn it on</h3>
          <p className="ops-muted">{state.tested_at ? `Tested by ${state.tested_by} on ${when(state.tested_at)}. Last sign-in: ${when(state.last_used_at)}.` : "The test sends you to your provider and back. You stay signed in here."}</p>
          {state.problem && <div className="ops-error" role="alert"><p>{when(state.problem_at)}: a sign-in was refused. {state.problem}</p>
            <button type="button" className="ops-link" disabled={busy} onClick={() => run("", "/problem", "DELETE")}>Dismiss</button></div>}
          <button type="button" className="ops-button" disabled={busy || !state.available} onClick={() => run("", "/test", "POST")}>Test sign-in</button>
          <label className="check"><input type="checkbox" checked={state.enabled} disabled={busy || (!state.enabled && (!state.tested_at || !state.available))}
            onChange={(e) => run(e.target.checked ? "" : "Turn single sign-on off? People need a password or Google to sign in. Anyone without a password can choose “Forgot password”.",
              "", "PATCH", { enabled: e.target.checked }, e.target.checked ? "Single sign-on is on." : "Single sign-on is off.")} /> People can sign in this way</label>
          <label className="check"><input type="checkbox" checked={state.required} disabled={busy || !state.enabled || (!state.required && !state.available)}
            onChange={(e) => run(e.target.checked ? "Require single sign-on? Everyone except administrators is signed out now, and passwords and Google stop working for them." : "Stop requiring single sign-on? Passwords and Google work again for everyone.",
              "", "PATCH", { required: e.target.checked }, e.target.checked ? "Everyone except administrators must use single sign-on." : "Single sign-on is no longer required.")} /> Everyone must sign in this way</label>
          <p className="ops-muted">Administrators can always use their password too, so a problem at your provider cannot lock you out. Protect those accounts with an authenticator app.</p>
        </>}
        <button type="button" className="ops-link danger" disabled={busy} onClick={() => run("Remove single sign-on? The addresses above stop working for good, and setting it up again gives you new ones.", "", "DELETE", {}, "Single sign-on is removed.")}>Remove</button>
      </>}
      <p className="ops-muted">Single sign-on does not add people. Add them above or let your provider do it below.</p>
    </section>
  );
}
