import React, { useEffect, useState } from "react";
import { askConfirm } from "./ConfirmDialog.jsx";
import PasswordInput from "./PasswordInput.jsx";

const toBytes = (text) => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
const toText = (buffer) => btoa(Array.from(new Uint8Array(buffer), (b) => String.fromCharCode(b)).join("")).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

export const passkeysSupported = () => typeof window !== "undefined" && !!window.PublicKeyCredential && !!navigator.credentials;

/** What went wrong at the browser's own passkey window, in plain words. "" when the person just closed it. */
export function passkeyProblem(error) {
  if (error?.name === "NotAllowedError" || error?.name === "AbortError") return "";
  if (error?.name === "InvalidStateError") return "This device already has a passkey for your account.";
  if (error?.name === "SecurityError") return "Passkeys do not work on this address. Open ProofOS at its usual address.";
  if (error?.name === "NotSupportedError" || error?.name === "ConstraintError") return "This device cannot keep a passkey. Try your phone or a security key.";
  return error?.message || "The passkey did not work. Try again.";
}

/** Ask the device to sign in; returns what /v1/auth/passkeys/sign-in expects. */
export async function answerWithPasskey(options) {
  const got = await navigator.credentials.get({ publicKey: { ...options, challenge: toBytes(options.challenge) } });
  return { id: toText(got.rawId), client_data: toText(got.response.clientDataJSON), authenticator_data: toText(got.response.authenticatorData),
    signature: toText(got.response.signature), user_handle: got.response.userHandle ? toText(got.response.userHandle) : "-" };
}

async function createPasskey(options) {
  const made = await navigator.credentials.create({ publicKey: { ...options, challenge: toBytes(options.challenge), user: { ...options.user, id: toBytes(options.user.id) },
    excludeCredentials: options.excludeCredentials.map((c) => ({ ...c, id: toBytes(c.id) })) } });
  const key = made.response.getPublicKey?.();
  if (!key) throw new Error("This browser is too old for passkeys. Update it, then try again.");
  return { id: toText(made.rawId), user_handle: options.user.id, client_data: toText(made.response.clientDataJSON),
    authenticator_data: toText(made.response.getAuthenticatorData()), public_key: toText(key), algorithm: made.response.getPublicKeyAlgorithm() };
}

const deviceName = () => {
  const ua = navigator.userAgent;
  return [[/iPhone/, "iPhone"], [/iPad/, "iPad"], [/Android/, "Android phone"], [/Windows/, "Windows PC"], [/Mac/, "Mac"], [/Linux/, "Linux computer"]].find(([p]) => p.test(ua))?.[1] || "My device";
};
const when = (t) => (t ? new Date(t).toLocaleDateString() : "never");

/** Your own passkeys: add one, see when each was used, remove one. */
export default function Passkeys({ api }) {
  const [state, setState] = useState(null);
  const [adding, setAdding] = useState(false);
  const [form, setForm] = useState({ name: deviceName(), password: "" });
  const [note, setNote] = useState(null); // {error, text}
  const [busy, setBusy] = useState(false);
  const load = () => api("/v1/auth/passkeys").then(setState).catch((e) => setNote({ error: true, text: e.message }));
  useEffect(() => { load(); }, []);

  async function act(work, done) {
    setBusy(true);
    setNote(null);
    try {
      await work();
      setNote({ text: done });
      setAdding(false);
      setForm({ name: deviceName(), password: "" });
      await load();
    } catch (e) {
      const text = passkeyProblem(e);
      setNote(text ? { error: true, text } : { text: "Nothing was changed." });
    } finally {
      setBusy(false);
    }
  }
  const add = (event) => {
    event.preventDefault();
    act(async () => {
      const options = await api("/v1/auth/passkeys/new", { method: "POST", body: JSON.stringify({ password: form.password }) });
      await api("/v1/auth/passkeys", { method: "POST", body: JSON.stringify({ ...await createPasskey(options), name: form.name }) });
    }, "Passkey added. Next time choose “Continue with a passkey”.");
  };
  const remove = async (p) => {
    if (await askConfirm(`Remove the passkey “${p.name}”? It stops working for ProofOS at once. Delete it on the device as well, so it is not offered there.`)) {
      act(() => api(`/v1/auth/passkeys/${p.id}`, { method: "DELETE" }), "Passkey removed.");
    }
  };

  if (!state) return note ? <p role="alert">{note.text}</p> : null;
  if (!state.available && !state.passkeys.length) return null;
  return (
    <section className="card ops-section provisioning" aria-label="Passkeys">
      <h2 className="ops-section-title">Passkeys</h2>
      <p className="ops-muted">Sign in with your fingerprint, face, device PIN or a security key instead of a password. A passkey only works on the real ProofOS address, so a fake sign-in page cannot steal it. It also covers multi-factor sign-in.</p>
      {note && <p className={note.error ? "ops-error" : "ops-note"} role={note.error ? "alert" : "status"}>{note.text}</p>}
      {state.passkeys.length > 0 && <ul className="admin-users">{state.passkeys.map((p) => (
        <li key={p.id} aria-label={p.name}>
          <span><strong>{p.name}</strong><small>Added {when(p.created_at)}. Last used: {when(p.last_used_at)}.{p.synced ? " Synced to your other devices." : ""}</small></span>
          <button type="button" className="ops-link danger" disabled={busy} onClick={() => remove(p)}>Remove</button>
        </li>))}</ul>}
      {!state.available ? <p className="ops-note">Your workspace signs in with single sign-on, so passkeys are not used.</p>
        : !passkeysSupported() ? <p className="ops-note">This browser does not support passkeys.</p>
        : !adding ? <button type="button" className="ops-button" onClick={() => { setNote(null); setAdding(true); }}>Add a passkey</button>
        : <form className="provisioning" onSubmit={add}>
          <label>Name, so you recognise it later<input value={form.name} maxLength={120} required onChange={(e) => setForm({ ...form, name: e.target.value })} /></label>
          {state.needs_password && <label>Your password<PasswordInput type="password" autoComplete="current-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} required /></label>}
          <div className="person-actions"><button className="ops-button primary" disabled={busy}>{busy ? "Follow your device…" : "Continue"}</button>
            <button type="button" className="ops-link" disabled={busy} onClick={() => setAdding(false)}>Cancel</button></div>
        </form>}
      <p className="ops-muted">Your other ways to sign in keep working. Add a second passkey on another device, so losing one does not lock you out.</p>
    </section>
  );
}
