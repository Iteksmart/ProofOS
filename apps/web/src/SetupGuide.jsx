import React, { useEffect, useState } from "react";

/* ------------------------------------------------------------------ */
/* First-run setup guide                                               */
/* ------------------------------------------------------------------ */

export function SetupGuide({ api, orgId, features, devices, customers, tickets, users, onNavigate, standalone = false, dataPhase = "ready", onRetry }) {
  const [extra, setExtra] = useState(null);
  const [extraError, setExtraError] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const hideKey = `proofos_setup_hidden_${orgId}`;
  const [hidden, setHidden] = useState(() => { try { return localStorage.getItem(hideKey) === "1"; } catch { return false; } });
  const [showAll, setShowAll] = useState(false);
  useEffect(() => {
    let active = true;
    async function refresh() {
      const [monitors, connections] = await Promise.allSettled([
        api("/v1/monitor/definitions", { signal: AbortSignal.timeout(12000) }),
        api(`/v1/integrations/connections?org_id=${orgId}`, { signal: AbortSignal.timeout(12000) }),
      ]);
      if (!active) return;
      if (monitors.status === "fulfilled" && Array.isArray(monitors.value) && connections.status === "fulfilled" && Array.isArray(connections.value)) {
        setExtra({ monitors: monitors.value.length > 0, connections: connections.value.some((connection) => connection.enabled) });
        setExtraError(false);
      } else {
        setExtraError(true);
      }
    }
    refresh();
    const timer = setInterval(refresh, 30000);
    return () => { active = false; clearInterval(timer); };
  }, [api, orgId, attempt]);
  if (hidden && !standalone) return null;
  if (dataPhase !== "ready" || !extra) {
    const failed = dataPhase === "error" || extraError;
    return <section className="card setup-guide" aria-label="Setup guide">
      <h2>Set up ProofOS</h2>
      {failed ? <p role="alert">Could not load setup progress. <button className="ops-button" type="button" onClick={() => {
        setExtraError(false);
        setAttempt((n) => n + 1);
        onRetry?.();
      }}>Retry setup progress</button></p> : <p className="ops-muted" role="status">Loading setup progress…</p>}
    </section>;
  }
  const steps = [
    ["devices", "Register your first endpoint", "Give a server or laptop an identity in ProofOS.", devices.length > 0],
    ["devices", "Install the agent", "Open the endpoint and choose Get install command.", devices.some((d) => d.agent_version)],
    ["monitor", "Add a monitor", "Ping, port, HTTP or SNMP check, with alerts on failure.", extra.monitors],
    ["integrations", "Connect alerts and data", "Use an included inbound connection such as Grafana, a metrics webhook or OpenTelemetry.", extra.connections],
    ["tickets", "Create your first ticket", "Track an incident or a maintenance task.", tickets.length > 0],
    ...(features?.psa ? [["customers", "Add your first customer", "Group endpoints, tickets and billing by client.", (customers || []).length > 0]] : []),
  ];
  const done = steps.filter((s) => s[3]).length;
  const next = steps.find((s) => !s[3]);
  const invited = users.length > 1;
  const allSteps = [...steps, ["admin", "Invite a teammate", "Optional. Add someone when you’re ready to share this workspace.", invited]];
  // On the Overview only the next step shows, so the dashboard stays on the first screen.
  const compact = !standalone && !showAll;
  const visibleSteps = allSteps.map((step, i) => [...step, i + 1]).filter((step) => !compact || (next ? step[1] === next[1] : !step[3]));
  return (
    <section className="card setup-guide" aria-label="Setup guide">
      <div className="ops-toolbar">
        <div><h2>{next ? "Set up ProofOS" : "Workspace setup complete"}</h2>
          <p className="ops-muted">{done} of {steps.length} done.{next && ` Next: ${next[1].toLowerCase()}.`}</p></div>
        {!standalone && <button className="ops-link" onClick={() => { setHidden(true); try { localStorage.setItem(hideKey, "1"); } catch { /* private mode */ } }}>Hide guide</button>}
      </div>
      <div className="setup-progress" role="progressbar" aria-valuemin={0} aria-valuemax={steps.length} aria-valuenow={done}><i style={{ width: `${(done / steps.length) * 100}%` }} /></div>
      <ol className="setup-steps">{visibleSteps.map(([view, title, hint, ok, number]) => <li key={title} className={ok ? "done" : next?.[1] === title ? "next" : ""}>
        <span className="setup-mark" aria-hidden="true">{ok ? "✓" : number}</span>
        <span><strong>{title}</strong><small>{hint}</small></span>
        {!ok && <button className={next?.[1] === title ? "ops-button primary" : "ops-button"} onClick={() => onNavigate(view)}>{next?.[1] === title ? "Start" : title === "Invite a teammate" ? "Invite" : "Go"}</button>}
      </li>)}</ol>
      {!standalone && <button type="button" className="ops-link" aria-expanded={showAll} onClick={() => setShowAll(!showAll)}>{showAll ? "Show only the next step" : `Show all ${allSteps.length} steps`}</button>}
    </section>
  );
}
