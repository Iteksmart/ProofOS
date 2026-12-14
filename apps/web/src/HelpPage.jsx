import { useState } from "react";

export default function HelpPage({ apiBase }) {
  const [token] = useState(() => window.location.hash.slice(1));
  const [name, setName] = useState("");
  const [message, setMessage] = useState("");
  const [state, setState] = useState("");
  async function ask(e) {
    e.preventDefault(); setState("Sending…");
    try {
      const r = await fetch(`${apiBase}/v1/home/help`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token, name, message }) });
      const body = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(typeof body.detail === "string" ? body.detail : "That did not work. Please phone them.");
      setState("Sent. Your family has been told. If it is urgent, phone them too.");
    } catch (x) { setState(x.message); }
  }
  return (
    <main className="help-page">
      <h1>Need help with your computer?</h1>
      <p>Never give passwords, bank details or remote access to someone who phoned you or popped up on screen.</p>
      <form onSubmit={ask}>
        <label>Your name<input maxLength={80} value={name} onChange={(e) => setName(e.target.value)} /></label>
        <label>What is happening? (optional)<input maxLength={500} value={message} onChange={(e) => setMessage(e.target.value)} /></label>
        <button type="submit">Ask my family for help</button>
      </form>
      <p role="status">{state}</p>
    </main>
  );
}
