import React, { useEffect, useMemo, useRef, useState } from "react";
import { ProofBadge } from "@proofos/ui";
import { AnchorsPanel } from "./Assurance";
import { DataTable, Empty, Metrics, PageHead, Status } from "./Operations";
import { toDate } from "./shared";

const FRAMEWORKS = [
  ["all", "All evidence"],
  ["soc2", "SOC 2"],
  ["iso27001", "ISO 27001"],
];

export function ProofPage({ api, apiBase, authToken, canWrite, proofs }) {
  const [report, setReport] = useState(null);
  const [framework, setFramework] = useState("all");
  const [query, setQuery] = useState("");
  const [verifiedMap, setVerifiedMap] = useState({});
  const [activeVerify, setActiveVerify] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [chainError, setChainError] = useState("");
  const [checked, setChecked] = useState(null);
  const request = useRef(0);
  const checking = useRef(false);

  async function loadSummary(manual = false) {
    if (checking.current) return;
    const current = ++request.current;
    if (manual) {
      checking.current = true;
      setBusy(true);
      setChecked(null);
      setChainError("");
    }
    try {
      const result = await api("/v1/proof/report", { cache: "no-store", signal: AbortSignal.timeout(20000) });
      if (current !== request.current) return;
      setReport(result);
      if (manual) setChecked(result);
    } catch (e) {
      if (current === request.current && (manual || !report)) setChainError(`Could not verify the chain. ${e.message || "Please retry."}`);
    } finally {
      if (manual) {
        checking.current = false;
        setBusy(false);
      }
    }
  }

  useEffect(() => {
    loadSummary();
  }, [proofs.length]);

  async function verifyRecord(id) {
    setError("");
    try {
      const res = await api(`/v1/proof/verify/${id}`);
      setVerifiedMap((prev) => ({ ...prev, [id]: res }));
      setActiveVerify(res);
    } catch (e) {
      setError(e.message);
    }
  }

  async function exportEvidence(fmt) {
    setError("");
    try {
      const params = new URLSearchParams({ fmt });
      if (framework !== "all") params.set("framework", framework);
      if (query.trim()) params.set("what", query.trim());
      const res = await fetch(`${apiBase}/v1/proof/export?${params.toString()}`, {
        headers: { Authorization: `Bearer ${authToken}` },
      });
      if (!res.ok) throw new Error(`Export failed (${res.status})`);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = Object.assign(document.createElement("a"), {
        href: url,
        download: `proofos-proof-${framework}.${fmt}`,
      });
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) {
      setError(e.message);
    }
  }

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const fwPrefixes = report?.framework_prefixes?.[framework];
    return proofs.filter((p) => {
      if (q && !`${p.id} ${p.what} ${p.payload_digest}`.toLowerCase().includes(q)) return false;
      if (framework !== "all" && Array.isArray(fwPrefixes) && fwPrefixes.length > 0) {
        return fwPrefixes.some((prefix) => p.what.startsWith(prefix));
      }
      return true;
    });
  }, [proofs, query, framework, report]);

  const domains = report?.frameworks?.[framework === "all" ? "soc2" : framework] || null;
  const chainPassed = checked?.chain_ok && checked.signature_verified === checked.total_records;
  const checkedTime = toDate(checked?.checked_at)?.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "medium" });

  return (
    <div className="ops-page">
      <PageHead
        eyebrow="Cryptographic evidence"
        title="Verifiable proof & compliance."
        description="Every write emits a canonical SHA-256 + Ed25519 receipt linked into the tamper-evident hash chain. Verify individual receipts or export scoped compliance evidence."
      >
        <button className="ops-button" onClick={() => loadSummary(true)} disabled={busy}>
          {busy ? "Verifying…" : "Verify chain"}
        </button>
        <button className="ops-button primary" onClick={async () => {
          setError("");
          try {
            const r = await fetch(`${apiBase}/v1/proof/evidence?days=90`, { headers: { Authorization: `Bearer ${authToken}` } });
            if (!r.ok) throw new Error(`Report failed (${r.status})`);
            const url = URL.createObjectURL(await r.blob());
            const a = document.createElement("a"); a.href = url; a.download = "proofos-evidence-report.pdf"; a.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
          } catch (e) { setError(e.message); }
        }}>Insurance evidence PDF</button>
      </PageHead>
      <p className="ops-muted">If anyone edits history, verification fails.</p>

      {error && <p role="alert">{error}</p>}
      {chainError && <p className="ops-note" role="alert">{chainError}</p>}
      {checked && <section className="card ops-note" role={chainPassed ? "status" : "alert"} aria-label="Chain verification result">
        <strong>{chainPassed ? "Chain verified" : "Chain verification found problems"}</strong>
        <p>{checked.total_records - (checked.broken_ids?.length || 0)}/{checked.total_records} links intact · {checked.signature_verified}/{checked.total_records} signatures verified{checkedTime && ` · Checked ${checkedTime}`}.</p>
      </section>}

      <Metrics
        items={[
          ["Total receipts", report?.total_records ?? proofs.length, "Scoped to your workspace"],
          [
            "Chain integrity",
            report ? (report.chain_ok ? "Intact" : "Broken") : "—",
            report?.broken_ids?.length
              ? `${report.broken_ids.length} broken link(s)`
              : report ? `All ${report.total_records} workspace links checked` : "Waiting for verification",
          ],
          [
            "Signatures verified",
            report ? `${report.signature_verified} / ${report.total_records}` : "—",
            report?.signature_invalid
              ? `${report.signature_invalid} invalid signature(s)`
              : "Ed25519 self-attested",
          ],
          [
            "Trust model",
            "Ed25519",
            report?.key_trust || "Self-attested (pin public key or anchor externally)",
          ],
        ]}
      />

      <AnchorsPanel api={api} apiBase={apiBase} canWrite={canWrite} authToken={authToken} />

      <section className="card ops-report-card" aria-label="Compliance evidence export">
        <div className="ops-toolbar">
          <div>
            <h2>Compliance evidence</h2>
            <p>Filter receipts by control framework or action, verify signatures, and export spreadsheet-safe CSV or JSON.</p>
          </div>
          <div className="ops-head-actions">
            <button className="ops-button" onClick={() => exportEvidence("csv")}>
              ↓ Export CSV
            </button>
            <button className="ops-button" onClick={() => exportEvidence("json")}>
              ↓ Export JSON
            </button>
          </div>
        </div>

        <div className="ops-toolbar mt-3">
          <div className="segmented" role="group" aria-label="Compliance framework">
            {FRAMEWORKS.map(([key, label]) => (
              <button key={key} aria-pressed={framework === key} onClick={() => setFramework(key)}>
                {label}
              </button>
            ))}
          </div>
          <input
            aria-label="Filter proof receipts"
            placeholder="Filter by action, ID, or digest…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>

        {domains && (
          <div className="grid grid-cols-2 md:grid-cols-4 gap-3 mt-3">
            {Object.entries(domains).map(([domain, count]) => (
              <div key={domain} className="rounded-lg border border-slate-800 bg-slate-950/60 px-3 py-2 text-xs">
                <div className="text-slate-400">{domain}</div>
                <div className="text-base font-semibold mt-0.5 tabular-nums">{count}</div>
              </div>
            ))}
          </div>
        )}
      </section>

      {activeVerify && (
        <section className="card ops-note" role="status" aria-label="Receipt verification result">
          <div className="ops-toolbar">
            <div>
              <strong>
                Receipt {activeVerify.id.slice(0, 12)}… ·{" "}
                <Status tone={activeVerify.verified ? "good" : "bad"}>
                  {activeVerify.verified ? "Verified" : "Failed"}
                </Status>
              </strong>
              <p className="ops-muted mt-1">
                Action: <code>{activeVerify.what}</code> · Hash match:{" "}
                {String(activeVerify.checks?.hash_matches_canonical)} · Signature:{" "}
                {String(activeVerify.checks?.signature_valid)} · Key:{" "}
                {activeVerify.trust?.signing_key_id || "—"}
              </p>
            </div>
            <button className="ops-link" onClick={() => setActiveVerify(null)}>
              Dismiss
            </button>
          </div>
        </section>
      )}

      {filtered.length ? (
        <DataTable columns={["ID", "What", "Digest", "Actions"]}>
          {filtered.map((p) => {
            const checked = verifiedMap[p.id];
            const badgeState = checked ? checked.verified : null;
            return (
              <tr key={p.id}>
                <td className="font-mono text-xs">{p.id.slice(0, 12)}…</td>
                <td>{p.what}</td>
                <td className="font-mono text-xs">{p.payload_digest.slice(0, 16)}…</td>
                <td>
                  <span className="inline-flex items-center gap-2">
                    <ProofBadge verified={badgeState} />
                    <button onClick={() => verifyRecord(p.id)} className="text-violet-400 text-xs hover:underline">
                      VERIFY
                    </button>
                    <a href={`/verify/${p.id}`} target="_blank" rel="noreferrer" className="text-violet-400 text-xs hover:underline">Public link</a>
                  </span>
                </td>
              </tr>
            );
          })}
        </DataTable>
      ) : (
        <Empty title="No matching proof receipts">
          {proofs.length
            ? "Adjust the framework or search filter to inspect other receipts."
            : "Every operational write emits a signed proof receipt automatically."}
        </Empty>
      )}
    </div>
  );
}
