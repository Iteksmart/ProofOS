import React, { useEffect, useState } from "react";

const token = window.location.hash.slice(1);
const WORD = { done: "Done", failed: "Did not work", skipped: "Not done", open: "Open" };
const COLOR = { done: "#15803d", failed: "#b91c1c", skipped: "#57534e", open: "#a16207" };

function monthName(month) {
  const [y, m] = month.split("-").map(Number);
  return new Date(Date.UTC(y, m - 1, 1)).toLocaleDateString(undefined, { month: "long", year: "numeric", timeZone: "UTC" });
}

export default function ReportView({ apiBase }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const headers = { "X-Report-Token": token };
  useEffect(() => {
    if (!token) { setError("This page needs the private link your IT provider sent you."); return; }
    fetch(`${apiBase}/v1/client-report-view`, { headers })
      .then(async (r) => { const body = await r.json().catch(() => ({})); if (!r.ok) throw new Error(body.detail || "The report could not be loaded."); setData(body); })
      .catch((e) => setError(e.message));
  }, []);
  async function download() {
    setError("");
    try {
      const r = await fetch(`${apiBase}/v1/client-report-view/evidence`, { headers });
      if (!r.ok) throw new Error("The evidence file could not be downloaded. Try again.");
      const url = URL.createObjectURL(await r.blob());
      const a = Object.assign(document.createElement("a"), { href: url, download: `report-${data.report.month}-evidence.json` });
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) { setError(e.message); }
  }
  const shell = { maxWidth: 820, margin: "0 auto", padding: "32px 20px 64px", color: "#1c1917", background: "#fff", minHeight: "100vh", font: "16px/1.55 system-ui, sans-serif" };
  if (!data) return <main style={shell}><h1 style={{ fontSize: 24 }}>Monthly service report</h1>{error ? <p role="alert">{error}</p> : <p>Loading…</p>}</main>;
  const rep = data.report;
  const verifyUrl = (id) => `/verify/${id}`;
  return <main style={shell}>
    <p style={{ margin: 0, color: "#57534e" }}>{rep.provider}</p>
    <h1 style={{ fontSize: 28, margin: "4px 0" }}>{rep.client}: {monthName(rep.month)}</h1>
    <p style={{ marginTop: 0, color: "#57534e" }}>{rep.computers} {rep.computers === 1 ? "computer" : "computers"}. Report made {new Date(rep.made_at).toLocaleDateString(undefined, { dateStyle: "long" })}{rep.complete_month ? "." : ", before the month ended."}</p>
    <p aria-label="Totals"><strong>{rep.totals.done}</strong> done · <strong>{rep.totals.failed}</strong> did not work · <strong>{rep.totals.skipped}</strong> not done · <strong>{rep.totals.open}</strong> open</p>
    {rep.sections.map((section) => <section key={section.title} style={{ marginTop: 28 }}>
      <h2 style={{ fontSize: 19, borderBottom: "1px solid #e7e5e4", paddingBottom: 6 }}>{section.title}</h2>
      {section.lines.length === 0 ? <p style={{ color: "#57534e" }}>{section.empty}</p> : <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
        {section.lines.map((line, n) => <li key={n} style={{ padding: "10px 0", borderBottom: "1px solid #f5f5f4" }}>
          <span style={{ color: COLOR[line.outcome], fontWeight: 600 }}>{WORD[line.outcome]}</span>{line.date ? <span style={{ color: "#57534e" }}> · {line.date}</span> : null}
          <div style={{ overflowWrap: "anywhere" }}>{line.text}</div>
          {line.detail && <div style={{ color: "#57534e", fontSize: 14 }}>{line.detail}</div>}
          <div style={{ fontSize: 13 }}>{line.receipts.length
            ? line.receipts.map((id, i) => <a key={id} href={verifyUrl(id)} target="_blank" rel="noopener noreferrer" style={{ marginRight: 10 }}>{line.receipts.length === 1 ? "Check the receipt" : `Receipt ${i + 1}`}</a>)
            : <span style={{ color: "#78716c" }}>No receipt for this line</span>}</div>
        </li>)}
      </ul>}
    </section>)}
    <section style={{ marginTop: 32, padding: 16, background: "#f5f5f4", borderRadius: 10 }}>
      <h2 style={{ fontSize: 17, marginTop: 0 }}>Checking this report</h2>
      <p>This report was fixed when it was made, and its fingerprint was signed. <a href={verifyUrl(data.receipt_id)} target="_blank" rel="noopener noreferrer">Check the report's signature</a>, or download the evidence file and check it yourself without ProofOS.</p>
      <p style={{ fontSize: 14, color: "#57534e" }}>A valid signature shows the record has not changed since it was made. It is not an outside audit.</p>
      <button onClick={download} style={{ padding: "9px 14px", borderRadius: 8, border: "1px solid #a8a29e", background: "#fff", cursor: "pointer" }}>Download the evidence file</button>
      {error && <p role="alert">{error}</p>}
    </section>
  </main>;
}
