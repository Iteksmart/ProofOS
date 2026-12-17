import React, { useEffect, useState } from "react";
import { DataTable, Empty, Metrics, PageHead, Status } from "./Operations";
import { relative } from "./shared";
import { size } from "./StorageBackups";

const TONE = { fixed: "good", failed: "bad", running: "neutral", verifying: "neutral", awaiting_approval: "warn", declined: "neutral", skipped: "neutral" };
const WORD = { fixed: "fixed", failed: "needs a person", running: "running", verifying: "checking the result", awaiting_approval: "waiting for approval", declined: "declined", skipped: "no action" };

export function AutoFixPage({ api, isAdmin, go }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const load = () => api("/v1/autofix").then(setData).catch((e) => setError(e.message));
  useEffect(() => { load(); const t = setInterval(load, 20000); return () => clearInterval(t); }, []);
  if (!data) return <div className="ops-page"><p className="ops-muted">{error || "Loading…"}</p></div>;
  const on = data.playbooks.filter((p) => p.enabled).map((p) => p.key);
  async function save(enabled, playbooks) {
    setSaving(true); setError("");
    try { setData(await api("/v1/autofix/settings", { method: "PUT", body: JSON.stringify({ enabled, playbooks }) })); }
    catch (e) { setError(e.message); } finally { setSaving(false); }
  }
  const count = (s) => data.fixes.filter((f) => f.status === s).length;
  return (
    <div className="ops-page">
      <PageHead eyebrow="Automation" title="Nemotron auto-fix" description="When an alert opens, Nemotron picks a fix from the list below (it never writes its own commands), ProofOS opens a ticket, runs the fix, measures again to check it worked, writes what it did into the ticket and closes it. Changes that could lock people out wait for a person's approval. If a fix fails or the problem comes back within 24 hours, the ticket stays open for a person.">
        {isAdmin && <button className={`ops-button ${data.enabled ? "" : "primary"}`} disabled={saving} onClick={() => save(!data.enabled, on)}>{data.enabled ? "Turn auto-fix off" : "Turn auto-fix on"}</button>}
      </PageHead>
      {error && <p role="alert">{error}</p>}
      <Metrics items={[["Auto-fix", data.enabled ? "On" : "Off", data.updated_by ? `changed by ${data.updated_by}` : "off until an admin turns it on"],
        ["Fixed", count("fixed"), "closed after the check passed"], ["Needs a person", count("failed"), "tickets left open"],
        ["Waiting for approval", count("awaiting_approval"), "see Approvals"]]} />
      <section className="card ops-section" aria-label="Fixes Nemotron may use"><h2 className="ops-section-title">Fixes Nemotron may use</h2>
        <p className="ops-muted">Limits: {data.limits.per_endpoint} per endpoint, {data.limits.per_day} per day. The kill switch stops all of them. Without Nemotron, nothing runs.</p>
        <DataTable columns={["", "Fix", "For alerts", "How"]}>{data.playbooks.map((p) => <tr key={p.key}>
          <td><input type="checkbox" aria-label={p.label} disabled={!isAdmin || saving} checked={p.enabled}
            onChange={(e) => save(data.enabled, e.target.checked ? [...on, p.key] : on.filter((k) => k !== p.key))} /></td>
          <td><strong>{p.label}</strong><small>{p.description}</small></td><td><small>{p.alerts.join(", ")}</small></td>
          <td><Status tone={p.mode === "auto" ? "good" : "warn"}>{p.mode === "auto" ? "automatic" : "asks for approval"}</Status></td></tr>)}</DataTable></section>
      {data.fixes.length ? <section className="card ops-section" aria-label="What Nemotron did"><h2 className="ops-section-title">What Nemotron did</h2>
        <DataTable columns={["When", "Endpoint", "Fix", "Result", "Ticket"]}>{data.fixes.map((f) => <tr key={f.id}>
          <td><small>{relative(f.created_at)}</small></td><td>{f.hostname}</td>
          <td>{f.label}<small>{f.reason}</small></td>
          <td><Status tone={TONE[f.status]}>{WORD[f.status] || f.status}</Status>{f.detail.freed_bytes > 0 && <small>freed {size(f.detail.freed_bytes)}</small>}{f.detail.check_result && <small>checked: {f.detail.check_result}</small>}
            {f.playbook === "firewall_block" && f.status === "fixed" && (f.detail.undo_run_id ? <small>undo sent (run #{f.detail.undo_run_id})</small>
              : <button className="ops-link" onClick={async () => { if (!window.confirm(`Remove the firewall block on ${f.hostname}? The port will be reachable again.`)) return; setError(""); try { await api(`/v1/autofix/${f.id}/undo`, { method: "POST", body: "{}" }); load(); } catch (e) { setError(e.message); } }}>Undo</button>)}</td>
          <td>{f.ticket_id ? <button className="ops-link" onClick={() => go && go("tickets", f.ticket_id)}>#{f.ticket_id}</button> : "—"}</td></tr>)}</DataTable></section>
        : <Empty title="Nothing fixed yet">{data.enabled ? "Fixes appear here when a matching alert opens." : "Turn auto-fix on to let Nemotron act on matching alerts."}</Empty>}
    </div>
  );
}
