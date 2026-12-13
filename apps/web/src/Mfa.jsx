import PasswordInput from "./PasswordInput.jsx";
import React, { useEffect, useState } from "react";

export function MfaCard({ api, isAdmin, onEnabled }) {
  const [status, setStatus] = useState(null);
  const [setup, setSetup] = useState(null);
  const [codes, setCodes] = useState(null);
  const [form, setForm] = useState({ password: "", code: "" });
  const [note, setNote] = useState("");
  const load = () => api("/v1/auth/mfa").then(setStatus).catch((e) => setNote(e.message));
  useEffect(() => { load(); }, []);
  const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body || {}) });
  const act = async (fn) => { setNote(""); try { await fn(); setForm({ password: "", code: "" }); load(); } catch (e) { setNote(e.message); } };
  const field = (key, label, type) => (
    <label className="field"><span>{label}</span>
      <PasswordInput className="field-input" type={type} autoComplete={key === "password" ? "current-password" : "one-time-code"} value={form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.value })} required /></label>
  );
  if (!status) return note ? <p role="alert">{note}</p> : null;
  return (
    <section className="card ops-section" aria-label="Multi-factor sign-in">
      <h2 className="ops-section-title">Multi-factor sign-in</h2>
      <p className="ops-muted">{status.enabled ? `On. ${status.recovery_codes_left} recovery code(s) left.` : "Off. Add a code from an authenticator app when you sign in with email and password. Google and SAML sign-ins use your provider's own protection."}</p>
      {note && <p role="alert">{note}</p>}
      {codes && <div className="ops-note"><p><strong>Save these recovery codes now.</strong> Each works once if you lose your phone. They are not shown again.</p><pre>{codes.join("\n")}</pre></div>}
      {!status.enabled && !setup && <button className="ops-button" onClick={() => act(async () => { setCodes(null); setSetup(await post("/v1/auth/mfa/setup")); })}>Set up</button>}
      {!status.enabled && setup && (
        <form onSubmit={(e) => { e.preventDefault(); act(async () => { const r = await post("/v1/auth/mfa/enable", form); setCodes(r.recovery_codes); setSetup(null); onEnabled?.(); }); }}>
          <p>In your authenticator app, add an account and enter this key, then type the 6-digit code it shows.</p>
          <p><code data-testid="mfa-secret">{setup.secret}</code></p>
          <p><a className="ops-link" href={setup.uri}>Open in an authenticator app on this device</a></p>
          {field("password", "Your password", "password")}
          {field("code", "6-digit code", "text")}
          <button className="ops-button primary">Turn on</button>
        </form>
      )}
      {isAdmin && status.enabled && <label><input type="checkbox" checked={status.required} onChange={(e) => act(() => post("/v1/auth/mfa/require", { required: e.target.checked }))} /> Require it for everyone in this workspace who signs in with a password</label>}
      {status.enabled && !status.required && (
        <form onSubmit={(e) => { e.preventDefault(); act(async () => { await post("/v1/auth/mfa/disable", form); setCodes(null); }); }}>
          {field("password", "Your password", "password")}
          {field("code", "Current or recovery code", "text")}
          <button className="ops-button">Turn off</button>
        </form>
      )}
    </section>
  );
}

/* Shown instead of the app while the workspace requires a second factor and this account has none. */
export function MfaGate({ api, onDone, onLogout }) {
  const [enabled, setEnabled] = useState(false);
  return (
    <div className="ops-page" style={{ maxWidth: 560, margin: "40px auto", padding: 16 }}>
      <p className="ops-note">Your workspace requires multi-factor sign-in. Set it up to continue.</p>
      <MfaCard api={api} onEnabled={() => setEnabled(true)} />
      <div className="ops-toolbar">
        {enabled && <button className="ops-button primary" onClick={onDone}>I saved my recovery codes, continue</button>}
        <button className="ops-link" onClick={onLogout}>Sign out</button>
      </div>
    </div>
  );
}
