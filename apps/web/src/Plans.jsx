import React, { useEffect, useState } from "react";

/* ------------------------------------------------------------------ */
/* Plan and pricing                                                    */
/* ------------------------------------------------------------------ */

const usd = (n) => `$${Number(n).toLocaleString("en-US", { minimumFractionDigits: n % 1 ? 2 : 0, maximumFractionDigits: 2 })}`;

export function PlanPanel({ api, canWrite }) {
  const [current, setCurrent] = useState(null);
  const [catalogue, setCatalogue] = useState(null);
  const [note, setNote] = useState("");
  async function load() {
    try { const [c, k] = await Promise.all([api("/v1/plans/current"), api("/v1/plans/catalogue")]); setCurrent(c); setCatalogue(k); } catch (e) { setNote(e.message); }
  }
  useEffect(() => { load(); }, []);
  if (!current || !catalogue) return null;
  const order = catalogue.plans.map((p) => p.key);
  const here = order.indexOf(current.plan);
  async function choose(plan) {
    setNote("");
    try {
      if (current.can_change) { await api("/v1/plans/current", { method: "PUT", body: JSON.stringify({ plan, reason: "changed in admin" }) }); setNote("Plan changed."); }
      else { const r = await api("/v1/plans/upgrade-request", { method: "POST", body: JSON.stringify({ plan }) }); setNote(`${r.detail} Estimated ${usd(r.quote.monthly)} a month (ticket #${r.ticket_id}).`); }
      load();
    } catch (e) { setNote(e.message); }
  }
  const limit = current.endpoint_limit;
  return (
    <section className="card ops-section plan-panel" aria-label="Plan">
      <div className="ops-toolbar">
        <div><h2 className="ops-section-title">Plan: {current.name}</h2>
          <p className="ops-muted">{current.endpoints} endpoint{current.endpoints === 1 ? "" : "s"}{limit ? ` of ${limit} included` : ""} · estimated {usd(current.quote.monthly)} a month{current.quote.minimum_applied ? " (monthly minimum)" : ""}{current.quote.volume_discount_percent ? ` after a ${current.quote.volume_discount_percent}% volume discount` : ""}</p></div>
      </div>
      {limit && <div className="setup-progress" role="progressbar" aria-valuemin={0} aria-valuemax={limit} aria-valuenow={current.endpoints}><i style={{ width: `${Math.min(100, (current.endpoints / limit) * 100)}%` }} /></div>}
      {note && <p className="ops-note" role="status">{note}</p>}
      {current.trial?.available && <div className="ops-note"><p>Try Professional free for {current.trial.days} days: customers, billing, quotes and remote access. Once per workspace, no card, ends by itself.</p><button type="button" className="ops-button primary" onClick={async () => { if (!await askConfirm(`Start the free ${current.trial.days}-day Professional trial? It can be used only once.`)) return; try { await api("/v1/plans/trial", { method: "POST" }); window.location.reload(); } catch (e) { setNote(e.message); } }}>Start free trial</button></div>}
      {current.trial?.active && <p className="ops-note" role="status">Professional trial until {new Date(current.trial.ends_at).toLocaleDateString()}.</p>}
      <div className="plan-grid">{catalogue.plans.map((p, i) => <article key={p.key} className={`plan-card ${p.key === current.plan ? "current" : ""}`} aria-label={`${p.name} plan`}>
        <h3>{p.name}</h3>
        <p className="plan-price">{p.price ? <><strong>{usd(p.price)}</strong> per endpoint / month</> : <strong>Free</strong>}</p>
        <p className="ops-muted">{p.summary}{p.endpoint_limit ? ` Up to ${p.endpoint_limit} endpoints.` : ""} {p.hosting}.</p>
        <ul>{p.features.filter((f) => i === 0 || !catalogue.plans[i - 1].features.some((g) => g.key === f.key)).map((f) => <li key={f.key}>{f.label}</li>)}</ul>
        {i > 0 && <small className="ops-muted">Everything in {catalogue.plans[i - 1].name}, plus the above.</small>}
        {p.key === current.plan ? <span className="plan-current">Current plan</span>
          : canWrite && <button className={i > here ? "ops-button primary" : "ops-button"} onClick={() => choose(p.key)}>{current.can_change ? `Switch to ${p.name}` : i > here ? "Request upgrade" : `Request ${p.name}`}</button>}
      </article>)}</div>
      <form className="license-form" aria-label="License" onSubmit={async (e) => { e.preventDefault(); setNote(""); try { await api("/v1/plans/license", { method: "POST", body: JSON.stringify({ token: e.target.elements.license.value }) }); e.target.reset(); setNote("License activated."); load(); } catch (err) { setNote(err.message); } }}>
        <label className="field"><span>License (self-hosted){current.license_key ? ` · active key ${current.license_key}${current.license_expires_at ? `, renews by ${new Date(current.license_expires_at).toLocaleDateString()}` : ""}` : ""}</span>
          <textarea id="license" name="license" className="field-input mono" rows={2} placeholder="Paste the license iTechSmart sent you" required /></label>
        {canWrite && <button className="ops-button" type="submit">Activate license</button>}
        {current.billing_status === "past_due" && <p className="ops-note">Your last payment failed. Stripe will retry the card; update it to keep your plan.</p>}
      </form>
      <p className="ops-muted">Paid plans have a {usd(catalogue.monthly_minimum)} monthly minimum. Volume discounts: {catalogue.volume_discounts.map((d) => `${d.percent}% from ${d.from_endpoints.toLocaleString()} endpoints`).join(", ")}. Annual billing: {catalogue.annual_billing.toLowerCase()}. Price increases at renewal are capped at {catalogue.renewal_cap_percent}% a year.</p>
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* Upgrade window and endpoint usage                                   */
/* ------------------------------------------------------------------ */

export function UsageBanner({ api, devices }) {
  const [plan, setPlan] = useState(null);
  useEffect(() => { api("/v1/plans/current").then(setPlan).catch(() => setPlan(null)); }, [devices.length]);
  if (!plan || !plan.endpoint_limit) return null;
  const left = plan.endpoint_limit - plan.endpoints;
  if (left > Math.max(3, plan.endpoint_limit * 0.2)) return null;
  if (plan.plan !== "community" && plan.billing_status === "active") {
    // Paying workspaces are never blocked: new endpoints are added to the subscription, prorated.
    return (
      <div className="usage-banner" role="status">
        <span><strong>{plan.endpoints} of {plan.endpoint_limit} endpoints</strong> on {plan.name}. Endpoints you add beyond {plan.endpoint_limit} are added to your subscription automatically, prorated for the rest of the billing period.</span>
      </div>
    );
  }
  return (
    <div className={`usage-banner ${left <= 0 ? "full" : ""}`} role="status">
      <span><strong>{plan.endpoints} of {plan.endpoint_limit} endpoints used</strong> on {plan.name}. {left <= 0 ? "Upgrade to add more." : `${left} left before you need to upgrade.`}</span>
      <button className="ops-button primary" onClick={() => window.dispatchEvent(new CustomEvent("proofos:upgrade", { detail: { reason: "" } }))}>See plans</button>
    </div>
  );
}

export function UpgradeDialog({ api, canWrite }) {
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  const [current, setCurrent] = useState(null);
  const [catalogue, setCatalogue] = useState(null);
  const [annual, setAnnual] = useState(false);
  const [endpoints, setEndpoints] = useState(25);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const show = async (e) => {
      setReason(e.detail?.reason || ""); setNote(""); setOpen(true);
      try {
        const [c, k] = await Promise.all([api("/v1/plans/current"), api("/v1/plans/catalogue")]);
        setCurrent(c); setCatalogue(k); setEndpoints(Math.max(1, c.endpoints));
      } catch (err) { setNote(err.message); }
    };
    window.addEventListener("proofos:upgrade", show);
    return () => window.removeEventListener("proofos:upgrade", show);
  }, []);
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("checkout") === "success") setNote("Payment received. Your plan updates within a minute.");
  }, []);
  if (!open) return null;
  const paid = catalogue?.plans.filter((p) => p.price > 0) || [];
  async function buy(plan) {
    setBusy(true); setNote("");
    try {
      if (current?.can_pay) {
        const r = await api("/v1/plans/checkout", { method: "POST", body: JSON.stringify({ plan, endpoints: Number(endpoints), annual }) });
        window.location.assign(r.url);  // Stripe's hosted payment page
        return;
      }
      const r = await api("/v1/plans/upgrade-request", { method: "POST", body: JSON.stringify({ plan, note: `${endpoints} endpoints, ${annual ? "annual" : "monthly"} billing` }) });
      setNote(`${r.detail} Estimated ${usd(r.quote.monthly)} a month.`);
    } catch (e) { setNote(e.message); } finally { setBusy(false); }
  }
  const price = (p) => {
    const n = Number(endpoints) || 0;
    const discount = [...(catalogue?.volume_discounts || [])].reverse().find((d) => n >= d.from_endpoints)?.percent || 0;
    const monthly = Math.max(catalogue?.monthly_minimum || 0, n * p.price * (1 - discount / 100));
    return annual ? monthly * 10 : monthly;
  };
  return (
    <div className="upgrade-backdrop" role="presentation" onClick={(e) => { if (e.target === e.currentTarget) setOpen(false); }}>
      <section className="upgrade-dialog" role="dialog" aria-modal="true" aria-label="Upgrade your plan">
        <div className="ops-toolbar"><h2>Upgrade your plan</h2><button className="ops-button" onClick={() => setOpen(false)}>Not now</button></div>
        {reason && <p className="ops-note">{reason}</p>}
        {current && <p className="ops-muted">You are on <strong>{current.name}</strong> with {current.endpoints} endpoint{current.endpoints === 1 ? "" : "s"}{current.endpoint_limit ? ` (limit ${current.endpoint_limit})` : ""}.</p>}
        <div className="upgrade-controls">
          <label className="field"><span>Endpoints to cover</span><input className="field-input" type="number" min={Math.max(1, current?.endpoints || 1)} value={endpoints} onChange={(e) => setEndpoints(e.target.value)} /></label>
          <div className="segmented" role="group" aria-label="Billing period"><button aria-pressed={!annual} onClick={() => setAnnual(false)}>Monthly</button><button aria-pressed={annual} onClick={() => setAnnual(true)}>Yearly (2 months free)</button></div>
        </div>
        <div className="plan-grid">{paid.map((p) => <article key={p.key} className={`plan-card ${p.key === current?.plan ? "current" : ""}`} aria-label={`Upgrade to ${p.name}`}>
          <h3>{p.name}</h3>
          <p className="plan-price"><strong>{usd(price(p))}</strong> {annual ? "a year" : "a month"}</p>
          <p className="ops-muted">{usd(p.price)} per endpoint per month. {p.summary}</p>
          {p.key === current?.plan ? <span className="plan-current">Current plan</span>
            : canWrite ? <button className="ops-button primary" disabled={busy} onClick={() => buy(p.key)}>{current?.can_pay ? "Pay and upgrade" : "Request upgrade"}</button>
            : <small className="ops-muted">Ask an admin to upgrade.</small>}
        </article>)}</div>
        {note && <p className="ops-note" role="status">{note}</p>}
        <small className="ops-muted">{current?.can_pay ? "Payment is handled by Stripe; card details never reach ProofOS. Cancel any time; you keep the plan until the period ends." : "Online payment is not switched on for this workspace yet, so upgrades are invoiced by iTechSmart."} Paid plans have a {usd(catalogue?.monthly_minimum || 99)} monthly minimum.</small>
      </section>
    </div>
  );
}

