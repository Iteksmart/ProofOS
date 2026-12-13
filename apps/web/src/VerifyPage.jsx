import React, { useEffect, useState } from "react";

// The public page behind a shared proof link: no sign-in, and only the verdict on one receipt.
export default function VerifyPage({ apiBase, id }) {
  const [result, setResult] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    fetch(`${apiBase}/v1/proof/public/${encodeURIComponent(id)}`)
      .then(async (r) => { if (!r.ok) throw new Error(r.status === 404 ? "There is no receipt with this link." : "The receipt could not be checked. Try again shortly."); setResult(await r.json()); })
      .catch((e) => setError(e.message));
  }, [apiBase, id]);
  const yesNo = (v) => (v === true ? "Yes" : v === false ? "No" : "First record");
  return (
    <main style={{ maxWidth: 640, margin: "0 auto", padding: "3rem 1.25rem" }}>
      <p className="ops-eyebrow">ProofOS public verification</p>
      {error && <p role="alert">{error}</p>}
      {!result && !error && <p role="status">Checking the receipt…</p>}
      {result && <section className="card ops-section">
        <h1 className="ops-section-title">{result.verified ? "This receipt is verified" : "This receipt did NOT verify"}</h1>
        <dl>
          {[["Receipt", result.id], ["Type of action", result.kind], ["Recorded", result.recorded_at], ["Contents unchanged", yesNo(result.hash_matches)],
            ["Signature valid", yesNo(result.signature_valid)], ["Linked to the record before it", yesNo(result.links_to_previous_record)], ["Signing key", result.signing_key_id]]
            .map(([k, v]) => <div key={k} style={{ marginBottom: ".75rem" }}><dt className="ops-muted">{k}</dt><dd style={{ margin: 0, overflowWrap: "anywhere" }}>{v}</dd></div>)}
        </dl>
        <p className="ops-muted">This page shows no names, devices or contents. The signing key is self-attested: compare it with the publisher's published public key to check independently.</p>
      </section>}
    </main>
  );
}
