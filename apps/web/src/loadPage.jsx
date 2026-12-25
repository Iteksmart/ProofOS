import React, { useEffect, useState } from "react";

const queue = [];
const pause = (ms) => new Promise((done) => setTimeout(done, ms));

/* A screen that is downloaded when it is first shown. Once it is here it shows at once, with nothing in between.
   A lost connection, or a release that replaced the file, gives a message and a way on instead of a blank screen. */
export function part(load, name, { waiting = false, background = true } = {}) {
  let Loaded = null;
  let pending = null;
  const start = () => {
    pending ??= load().catch(() => pause(700).then(load)).then((m) => {
      if (!m[name]) throw new Error(`${name} is missing`);
      Loaded = m[name];
    }).catch((e) => { pending = null; throw e; });
    return pending;
  };
  if (background) queue.push(start);

  return function Part(props) {
    const [failed, setFailed] = useState(false);
    const [, refresh] = useState(0);
    const [attempt, setAttempt] = useState(0);
    useEffect(() => {
      if (Loaded) return undefined;
      let shown = true;
      setFailed(false);
      start().then(() => { if (shown) refresh((n) => n + 1); }, () => { if (shown) setFailed(true); });
      return () => { shown = false; };
    }, [attempt]);
    if (Loaded) return <Loaded {...props} />;
    if (failed) return <section className="card ops-empty" role="alert"><h3>This part of ProofOS did not load</h3>
      <p>Your connection may have dropped, or a new version was just released. Reloading fetches the current one.</p>
      <div className="ops-toolbar" style={{ justifyContent: "center" }}><button type="button" className="ops-button primary" onClick={() => window.location.reload()}>Reload</button>
        <button type="button" className="ops-button" onClick={() => setAttempt((n) => n + 1)}>Try again</button></div></section>;
    return waiting ? <p className="ops-muted part-loading" role="status">Loading…</p> : null;
  };
}

export const page = (load, name, options) => part(load, name, { waiting: true, ...options });

/* Fetch the other screens one at a time while the browser is idle, so they open at once and an open tab keeps working
   after a release. Skipped on a data-saving or very slow connection, where each screen is fetched only when opened. */
export async function preloadPages(connection = navigator.connection) {
  if (connection?.saveData || /2g/.test(connection?.effectiveType || "")) return;
  const idle = () => new Promise((done) => (window.requestIdleCallback ? window.requestIdleCallback(done, { timeout: 2000 }) : setTimeout(done, 200)));
  for (const start of queue) {
    await idle();
    try { await start(); } catch { return; }  // offline: each screen tries again when it is opened
  }
}
