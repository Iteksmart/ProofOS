import React, { useEffect, useState } from "react";
import { part } from "./loadPage.jsx";

// The button is on every page; the conversation itself loads when it is needed.
const Chat = part(() => import("./Vybe"), "Chat", { waiting: true });

/* The floating "Ask Vybe" button and drawer, on every page. Knows which page, endpoint or ticket is open. */
export function VybeDock({ api, devices, canWrite, onOpenTicket, orgId, context, pageLabel }) {
  const [open, setOpen] = useState(false);
  const [mini, setMiniState] = useState(() => { try { return localStorage.getItem("vybe.fab.mini") !== "0"; } catch { return true; } });
  const setMini = (v) => { setMiniState(v); try { localStorage.setItem("vybe.fab.mini", v ? "1" : "0"); } catch { /* private mode */ } };
  useEffect(() => {
    const onKey = (e) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "j") { e.preventDefault(); setOpen((o) => !o); } if (e.key === "Escape") setOpen(false); };
    window.addEventListener("keydown", onKey); return () => window.removeEventListener("keydown", onKey);
  }, []);
  return <>
    {!open && <div className={`vybe-fab-wrap ${mini ? "mini" : ""}`}>
      <button className="vybe-fab" onClick={() => setOpen(true)} aria-label="Ask Vybe (Ctrl+J)" title="Ask Vybe (Ctrl+J)"><img src="/vybe-avatar.webp" alt="" width="40" height="40" />{!mini && <span>Ask Vybe</span>}</button>
      <button className="vybe-fab-toggle" onClick={() => setMini(!mini)} aria-label={mini ? "Show the Ask Vybe label" : "Minimise Ask Vybe to Vybe's face"} title={mini ? "Expand" : "Minimise"}>{mini ? "‹" : "›"}</button>
    </div>}
    {open && <aside className="vybe-drawer" role="dialog" aria-label="Ask Vybe">
      <div className="vybe-drawer-head"><img src="/vybe-avatar.webp" alt="" width="32" height="32" className="vybe-avatar" /><div><strong>Vybe</strong><small className="ops-muted">{pageLabel ? `Looking at: ${pageLabel}` : "Your IT assistant"}</small></div>
        <button className="ops-link" onClick={() => setOpen(false)} aria-label="Close Vybe">✕</button></div>
      <Chat api={api} devices={devices} canWrite={canWrite} onOpenTicket={onOpenTicket} orgId={orgId} context={context} compact storageKey="vybe.dock" />
    </aside>}
  </>;
}
