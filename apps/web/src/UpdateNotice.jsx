import React, { useEffect, useState } from "react";

const bundle = (html) => html.match(/\/assets\/index-[\w-]+\.js/)?.[0];

// Tells an open tab that a newer release is on the server. It never reloads by itself: that would lose typed work.
export default function UpdateNotice({ every = 5 * 60_000 }) {
  const [stale, setStale] = useState(false);
  useEffect(() => {
    const running = bundle([...document.scripts].map((s) => s.src).join(" "));
    if (!running) return undefined;  // the development server has no hashed bundle
    let active = true;
    const check = async () => {
      if (document.hidden) return;
      try {
        const latest = bundle(await (await fetch("/app", { cache: "no-store" })).text());
        if (active && latest && latest !== running) setStale(true);
      } catch { /* offline: try again later */ }
    };
    const timer = setInterval(check, every);
    document.addEventListener("visibilitychange", check);
    return () => { active = false; clearInterval(timer); document.removeEventListener("visibilitychange", check); };
  }, [every]);
  if (!stale) return null;
  return <div className="update-notice" role="status"><span>A new version of ProofOS is ready.</span><button type="button" className="ops-button primary" onClick={() => window.location.reload()}>Reload</button></div>;
}
