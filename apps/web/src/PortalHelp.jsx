import { useCallback, useEffect, useState } from "react";

const when = (v) => new Date(v).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });

function Thread({ messages }) {
  return <ol className="portal-thread">{messages.map((m, n) => <li key={n}>
    <strong>{m.from === "you" ? "You" : "Vybe (AI)"}</strong>
    <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{m.text}</p>
  </li>)}</ol>;
}

/** The client's own staff: try safe steps with Vybe, or hand the conversation to the IT team. */
export default function PortalHelp({ call, computers, onSent }) {
  const [chat, setChat] = useState(null);
  const [text, setText] = useState("");
  const [device, setDevice] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run(fn) {
    setBusy(true); setError("");
    try { await fn(); } catch (e) { setError(e.message); }
    setBusy(false);
  }
  const send = (e) => {
    e.preventDefault();
    run(async () => {
      setChat(await call("/v1/portal/help", { method: "POST", body: JSON.stringify({ message: text, chat_id: chat?.id ?? null, device_id: !chat && device ? Number(device) : null }) }));
      setText("");
    });
  };
  const finish = (solved) => run(async () => {
    const done = await call(`/v1/portal/help/${chat.id}/finish`, { method: "POST", body: JSON.stringify({ solved }) });
    setChat(done);
    if (!solved) await onSent(done.ticket_id);
  });
  const open = !chat || chat.status === "open";
  return <section className="card ops-section" aria-label="Get help now">
    <h2>Get help now</h2>
    <p className="ops-muted">Vybe is an AI helper. It can suggest simple things to try, but it can't see or touch your computer, and it can be wrong. Never type a password here. Your IT team can read this conversation.</p>
    {chat && <div aria-live="polite"><Thread messages={chat.messages} /></div>}
    {chat?.status === "solved" && <p role="status">Good to hear. Nothing was sent as a ticket.</p>}
    {chat?.status === "sent" && <p role="status">Sent to your IT team as ticket #{chat.ticket_id}. They have the whole conversation.</p>}
    {open ? <form className="ops-connect-form" onSubmit={send}>
      {!chat && computers?.length > 0 && <label>Which computer? (optional)<select value={device} onChange={(e) => setDevice(e.target.value)}>
        <option value="">Not sure</option>{computers.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}</select></label>}
      <label>{chat ? "What happened?" : "What's going wrong?"}<textarea required minLength={2} maxLength={1000} rows={3} value={text} onChange={(e) => setText(e.target.value)} /></label>
      <button className="ops-button primary" type="submit" disabled={busy}>{busy ? "Thinking…" : "Send"}</button>
      {busy && <p role="status" className="ops-muted">This can take a minute or so. Please keep the page open.</p>}
    </form> : <button type="button" className="ops-button" onClick={() => { setChat(null); setDevice(""); }}>Start a new question</button>}
    {chat && open && <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 8 }}>
      <button type="button" className="ops-button" disabled={busy} onClick={() => finish(true)}>That fixed it</button>
      <button type="button" className="ops-button" disabled={busy} onClick={() => finish(false)}>Send to my IT team</button>
    </div>}
    {error && <p role="alert">{error}</p>}
  </section>;
}

/** Staff: switch it on for one client, and read what their people were told. */
export function PortalHelpSettings({ api, customerId, canWrite }) {
  const [data, setData] = useState(null);
  const [shown, setShown] = useState(null);
  const [error, setError] = useState("");
  const path = `/v1/portal/help-settings/${customerId}`;
  const load = useCallback(() => api(path).then((r) => { setData(r); setError(""); }).catch((e) => setError(e.message)), [api, path]);
  useEffect(() => { setData(null); setShown(null); load(); }, [path]);
  if (!data) return error ? <p className="ops-muted">Portal help could not load: {error}</p> : null;
  return <div role="group" aria-label="Vybe help for this client">
    <label><input type="checkbox" checked={data.enabled} disabled={!canWrite} onChange={async (e) => {
      try { await api(path, { method: "PUT", body: JSON.stringify({ enabled: e.target.checked }) }); await load(); } catch (x) { setError(x.message); }
    }} /> Let their staff ask Vybe (AI) for help in the portal</label>
    <p className="ops-muted">Vybe suggests safe first steps and runs nothing. It isn't given your notes, tickets or documentation. If it doesn't solve it, the conversation becomes a ticket.</p>
    {data.chats?.length > 0 && <ul className="contact-list" aria-label="Help conversations">{data.chats.map((c) => <li key={c.id}>
      <strong>{c.contact_email}</strong>
      <small>{[when(c.updated_at), c.computer, c.status === "solved" ? "they said it was fixed" : c.status === "sent" ? `sent as ticket #${c.ticket_id}` : "not finished", c.urgent ? "urgent" : ""].filter(Boolean).join(" · ")}</small>
      <button type="button" className="ops-link" aria-expanded={shown === c.id} onClick={() => setShown(shown === c.id ? null : c.id)}>{shown === c.id ? "Close" : "Read"}</button>
      {shown === c.id && <ol>{c.messages.map((m, n) => <li key={n} style={{ overflowWrap: "anywhere" }}><strong>{m.from === "you" ? "Them" : "Vybe"}:</strong> {m.text}</li>)}</ol>}
    </li>)}</ul>}
    {error && <p role="alert">{error}</p>}
  </div>;
}
