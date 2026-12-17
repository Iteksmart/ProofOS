import { askConfirm } from "./ConfirmDialog.jsx";
import React, { useEffect, useState } from "react";
import { Icon } from "./icons";
import { relative } from "./shared";

/* Phone app: alerts, approvals and Vybe within thumb reach. The full console stays one tap away ("More"). */

export function MobileBar({ view, setView, counts }) {
  const tabs = [["malerts", "Alerts", "monitor", counts.alerts], ["mapprovals", "Approvals", "proof", counts.approvals], ["vybe", "Vybe", "vybe", 0], ["dash", "More", "dash", 0]];
  return <nav className="m-bar" aria-label="Phone navigation">{tabs.map(([id, label, icon, n]) =>
    <button key={id} aria-current={view === id ? "page" : undefined} className={view === id ? "on" : ""} onClick={() => setView(id)}>
      <span className="m-ico"><Icon name={icon} size={20} />{n > 0 && <b>{n > 99 ? "99+" : n}</b>}</span>{label}</button>)}</nav>;
}

function urlB64ToUint8Array(s) {
  const pad = "=".repeat((4 - (s.length % 4)) % 4);
  const raw = atob((s + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

export function NotificationsToggle({ api }) {
  const supported = typeof window !== "undefined" && "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
  const [state, setState] = useState("checking");
  const [note, setNote] = useState("");
  useEffect(() => {
    if (!supported) { setState("unsupported"); return; }
    navigator.serviceWorker.ready.then((reg) => reg.pushManager.getSubscription()).then((s) => setState(s ? "on" : Notification.permission === "denied" ? "blocked" : "off")).catch(() => setState("off"));
  }, []);
  async function turnOn() {
    setNote("");
    try {
      const perm = await Notification.requestPermission();
      if (perm !== "granted") { setState("blocked"); return; }
      const reg = await navigator.serviceWorker.ready;
      const { public_key } = await api("/v1/push/web/key");
      const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: urlB64ToUint8Array(public_key) });
      const j = sub.toJSON();
      await api("/v1/push/web/subscribe", { method: "POST", body: JSON.stringify({ endpoint: j.endpoint, p256dh: j.keys.p256dh, auth: j.keys.auth, label: navigator.userAgent.slice(0, 110) }) });
      setState("on"); setNote("Notifications are on for this device.");
    } catch (e) { setNote(e.message || "Could not turn notifications on."); }
  }
  async function turnOff() {
    const reg = await navigator.serviceWorker.ready; const s = await reg.pushManager.getSubscription();
    if (s) { await api("/v1/push/web/unsubscribe", { method: "POST", body: JSON.stringify({ endpoint: s.endpoint }) }).catch(() => {}); await s.unsubscribe(); }
    setState("off"); setNote("Notifications are off for this device.");
  }
  if (state === "unsupported") return <p className="m-note">This browser cannot show notifications. On iPhone, add ProofOS to the Home Screen first (Share → Add to Home Screen), then open it from there.</p>;
  return <div className="m-notify">
    <span><strong>Notifications</strong><small>Critical alerts and approvals waiting, on your lock screen.</small></span>
    {state === "on" ? <><button className="ops-link" onClick={() => api("/v1/push/web/test", { method: "POST", body: "{}" }).then(() => setNote("Test sent.")).catch((e) => setNote(e.message))}>Test</button>
      <button className="ops-button" onClick={turnOff}>Turn off</button></>
      : state === "blocked" ? <small>Blocked in this browser's settings.</small> : <button className="ops-button primary" onClick={turnOn} disabled={state === "checking"}>Turn on</button>}
    {note && <small role="status" className="m-note">{note}</small>}
  </div>;
}

export function MobileAlerts({ api, alerts, devices, ackingAlerts, onAcknowledge }) {
  const names = Object.fromEntries(devices.map((d) => [d.id, d.hostname]));
  const open = alerts.filter((a) => !a.acked).sort((a, b) => (a.severity === "critical" ? 0 : 1) - (b.severity === "critical" ? 0 : 1) || b.id - a.id);
  return <div className="m-page">
    <h1>Alerts</h1>
    <NotificationsToggle api={api} />
    {open.length ? open.map((a) => <article key={a.id} className={`m-card ${a.severity}`}>
      <div className="m-card-top"><span className={`m-sev ${a.severity}`}>{a.severity}</span><small>{names[a.device_id] || ""} · {relative(a.created_at)}{a.occurrences > 1 ? ` · ${a.occurrences}×` : ""}</small></div>
      <p>{a.message}</p>
      {a.affects && <p className="alert-affects"><strong>{a.affects.text}</strong></p>}
      <button className="ops-button" disabled={ackingAlerts.has(a.id)} onClick={() => onAcknowledge(a.id)}>
        {ackingAlerts.has(a.id) ? "Acknowledging…" : "Acknowledge"}</button>
    </article>) : <p className="m-empty">No open alerts. All quiet.</p>}
  </div>;
}

export function MobileApprovals({ api, approvals, canApprove, reload }) {
  const [busy, setBusy] = useState(0);
  const [err, setErr] = useState("");
  const pending = approvals.filter((a) => a.status === "pending");
  async function decide(a, what) {
    if (what === "approve" && !await askConfirm(`Approve: ${a.description}?`)) return;
    setBusy(a.id); setErr("");
    try { await api(`/v1/approvals/${a.id}/${what}`, { method: "POST", body: "{}" }); await reload(); } catch (e) { setErr(e.message); } finally { setBusy(0); }
  }
  return <div className="m-page">
    <h1>Approvals</h1>
    {err && <p role="alert" className="m-note">{err}</p>}
    {pending.length ? pending.map((a) => <article key={a.id} className="m-card">
      <div className="m-card-top"><span className="m-sev">{a.kind}</span><small>from {a.requester_kind === "ai" ? "Vybe / Nemotron" : a.requester_id} · {relative(a.created_at)}</small></div>
      <p>{a.description}</p>
      {canApprove ? <div className="m-actions"><button className="ops-button primary" disabled={busy === a.id} onClick={() => decide(a, "approve")}>Approve</button>
        <button className="ops-button" disabled={busy === a.id} onClick={() => decide(a, "deny")}>Deny</button></div>
        : <small>Only admins and managers can approve.</small>}
    </article>) : <p className="m-empty">Nothing waiting for approval.</p>}
  </div>;
}
