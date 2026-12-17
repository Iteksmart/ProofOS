import { useEffect, useRef, useState } from "react";

const TONE = { likely_scam: "#f87171", be_careful: "#fbbf24", no_obvious_signs: "#94a3b8" };
const scoreColor = (s) => (s == null ? "#94a3b8" : s >= 75 ? "#34d399" : s >= 50 ? "#fbbf24" : "#f87171");

export default function HomeSafety({ api }) {
  const [safety, setSafety] = useState(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState(null);
  const [error, setError] = useState("");
  const answer = useRef(null);
  // The answer appears under the form, which is usually below the fold: bring it to the person.
  useEffect(() => {
    if (!result && !error) return;
    answer.current?.scrollIntoView({ block: "center" });
    answer.current?.focus({ preventScroll: true });
  }, [result, error]);
  useEffect(() => { api("/v1/home/safety").then(setSafety).catch(() => setSafety(null)); }, []);
  async function check(e) {
    e.preventDefault();
    setBusy(true); setError(""); setResult(null);
    try {
      const res = await api("/v1/home/scam-check", { method: "POST", body: JSON.stringify({ text }) });
      if (!res?.headline || !TONE[res.verdict]) throw new Error();
      setResult(res);
    } catch (err) { setError(err.message || "We couldn't check that message just now. Don't click or pay anything in it, and try again in a minute."); }
    finally { setBusy(false); }
  }
  return (
    <div className="ops-page">
      {safety && <section className="card ops-section" aria-label="Home Safety Check">
        <h2 className="ops-section-title">Home Safety Check</h2>
        <p style={{ display: "flex", alignItems: "baseline", gap: 12, margin: "4px 0 10px" }}>
          {safety.score != null && <strong style={{ fontSize: 40, lineHeight: 1, color: scoreColor(safety.score) }}>{safety.score}<small style={{ fontSize: 14 }}> / 100</small></strong>}
          <span style={{ color: scoreColor(safety.score), fontWeight: 600 }}>{safety.label}</span>
        </p>
        {safety.fixes.length > 0
          ? <ol style={{ paddingLeft: 20, listStyle: "decimal", display: "grid", gap: 8 }}>{safety.fixes.map((f) => <li key={f.title}><strong>{f.title}</strong><span className="ops-muted" style={{ display: "block" }}>{f.why}</span></li>)}</ol>
          : <p className="ops-muted">Nothing needs doing right now.</p>}
        <p className="ops-muted" style={{ marginTop: 10 }}>Based on what ProofOS can see on your computers. It works alongside your antivirus and doesn't replace it.</p>
      </section>}
      <section className="card ops-section" aria-label="Is this a scam?">
        <h2 className="ops-section-title">Is this a scam?</h2>
        <p className="ops-muted">Paste a text or email you're not sure about. Our AI reads it and ProofOS doesn't save it. Take out any passwords first.</p>
        <form onSubmit={check} style={{ display: "grid", gap: 10, marginTop: 10 }}>
          <textarea className="field-input" aria-label="The message to check" rows={4} maxLength={8000} value={text} onChange={(e) => setText(e.target.value)} placeholder="Your parcel is waiting. Pay $1.99 to release it…" />
          <div><button type="submit" className="ops-button primary" disabled={busy || text.trim().length < 5}>{busy ? "Reading it…" : "Check this message"}</button></div>
        </form>
        {error && <p role="alert" ref={answer} tabIndex={-1} style={{ marginTop: 10, color: "#fbbf24" }}>{error}</p>}
        {result && <div role="status" ref={answer} tabIndex={-1} style={{ outline: "none", marginTop: 14, borderLeft: `3px solid ${TONE[result.verdict]}`, paddingLeft: 12, display: "grid", gap: 8 }}>
          <strong style={{ color: TONE[result.verdict] }}>{result.headline}</strong>
          {result.why.length > 0 && <ul style={{ paddingLeft: 18, listStyle: "disc" }}>{result.why.map((w) => <li key={w}>{w}</li>)}</ul>}
          <div><span style={{ fontWeight: 600 }}>What to do</span>
            <ul style={{ paddingLeft: 18, listStyle: "disc" }}>{result.do.map((d) => <li key={d}>{d}</li>)}</ul></div>
          {!result.ai_used && <small className="ops-muted">The AI wasn't available, so this is from our standard checks only.</small>}
        </div>}
      </section>
    </div>
  );
}
