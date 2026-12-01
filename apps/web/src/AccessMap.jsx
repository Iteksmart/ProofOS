import React, { useEffect, useMemo, useState } from "react";
import { PageHead, Status } from "./Operations";
import { relative } from "./shared";

/* Access map: people -> access paths -> what they reach. Hover or focus traces connections; select to inspect. */
const COLS = [
  { key: "people", label: "People / accountability", x: 40 },
  { key: "paths", label: "Access paths", x: 400 },
  { key: "resources", label: "What they can reach", x: 760 },
];
const CARD_W = 220, CARD_H = 70, GAP = 18, TOP = 70;

function initials(s) { return (s || "?").split(/[.\s_-]+/).filter(Boolean).slice(0, 2).map((x) => x[0].toUpperCase()).join(""); }

export function AccessMapPage({ api }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  const [hover, setHover] = useState(null);
  const [selected, setSelected] = useState(null);
  const [zoom, setZoom] = useState(0.9);
  const reduce = typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  const [motion, setMotion] = useState(!reduce);
  const [list, setList] = useState(typeof window !== "undefined" && window.innerWidth < 760);
  const [days, setDays] = useState(30);
  useEffect(() => { api(`/v1/access-map?days=${days}`).then(setData).catch((e) => setError(e.message)); }, [days]);

  const layout = useMemo(() => {
    if (!data) return null;
    const nodes = {};
    let height = 0;
    COLS.forEach((col) => {
      // Empty resource groups add clutter; keep them only when there is nothing at all to show.
      const anyRes = data.resources.some((r) => r.count > 0);
      const items = col.key === "resources" && anyRes ? data.resources.filter((r) => r.count > 0) : data[col.key];
      items.forEach((n, i) => { nodes[n.id] = { ...n, col: col.key, x: col.x, y: TOP + i * (CARD_H + GAP) }; });
      height = Math.max(height, TOP + items.length * (CARD_H + GAP));
    });
    return { nodes, height: height + 40, width: COLS[2].x + CARD_W + 60 };
  }, [data]);

  // Everything reachable from the focused node, following edges left-to-right and right-to-left.
  const lit = useMemo(() => {
    const focus = hover || selected;
    if (!data || !focus) return null;
    const out = new Set([focus]); const edges = new Set();
    const forward = (id) => data.edges.filter((e) => e.from === id).forEach((e) => { edges.add(e); if (!out.has(e.to)) { out.add(e.to); forward(e.to); } });
    const backward = (id) => data.edges.filter((e) => e.to === id).forEach((e) => { edges.add(e); if (!out.has(e.from)) { out.add(e.from); backward(e.from); } });
    forward(focus); backward(focus);
    return { nodes: out, edges };
  }, [hover, selected, data]);

  if (error) return <div className="ops-page"><p role="alert">{error}</p></div>;
  if (!data || !layout) return <div className="ops-page"><p className="ops-muted">Loading the access map…</p></div>;
  const sel = selected && layout.nodes[selected];
  const tone = { people: "am-person", paths: "am-path", resources: "am-res" };

  return (
    <div className="ops-page access-map-page">
      <PageHead eyebrow="Governance" title="Access map" description="Who can reach which endpoints, services, secrets and tools, and how. Hover or focus a card to trace its connections; select it to see the records behind it.">
        <label className="ops-muted">Actions from the last <select value={days} onChange={(e) => setDays(Number(e.target.value))}>{[7, 30, 90].map((d) => <option key={d} value={d}>{d} days</option>)}</select></label>
        <button className="ops-button" onClick={() => setList(!list)} aria-pressed={list}>{list ? "Map view" : "List view"}</button>
      </PageHead>
      {list ? <AccessList data={data} /> : <section className="card am-shell" aria-label="Access map diagram">
        <div className="am-toolbar">
          <button className="ops-link" onClick={() => setZoom((z) => Math.max(0.5, +(z - 0.1).toFixed(2)))} aria-label="Zoom out">−</button>
          <span className="ops-muted">{Math.round(zoom * 100)}%</span>
          <button className="ops-link" onClick={() => setZoom((z) => Math.min(1.5, +(z + 0.1).toFixed(2)))} aria-label="Zoom in">+</button>
          <button className="ops-button" onClick={() => setMotion(!motion)} aria-pressed={!motion}>{motion ? "Pause motion" : "Play motion"}</button>
        </div>
        <div className="am-body">
          <div className="am-scroll">
            <div className="am-canvas" style={{ width: layout.width * zoom, height: layout.height * zoom }}>
              <div style={{ transform: `scale(${zoom})`, transformOrigin: "0 0", width: layout.width, height: layout.height, position: "relative" }}>
                {COLS.map((c) => <p key={c.key} className="am-col-label" style={{ left: c.x, top: 28 }}>{c.label}</p>)}
                <svg className={`am-lines ${motion ? "moving" : ""}`} width={layout.width} height={layout.height} aria-hidden="true">
                  {data.edges.map((e, i) => {
                    const a = layout.nodes[e.from], b = layout.nodes[e.to];
                    if (!a || !b) return null;
                    const x1 = a.x + CARD_W, y1 = a.y + CARD_H / 2, x2 = b.x, y2 = b.y + CARD_H / 2, mx = (x1 + x2) / 2;
                    const on = !lit || lit.edges.has(e);
                    return <path key={i} d={`M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}`}
                      className={`am-edge ${e.kind} ${a.col === "people" ? "from-person" : "from-path"} ${on ? "" : "dim"} ${lit && on ? "lit" : ""}`}
                      strokeWidth={Math.min(1 + Math.log2(1 + e.weight), 4)} />;
                  })}
                </svg>
                {Object.values(layout.nodes).map((n) => {
                  const on = !lit || lit.nodes.has(n.id);
                  return <button key={n.id} type="button" className={`am-card ${tone[n.col]} ${on ? "" : "dim"} ${selected === n.id ? "selected" : ""}`}
                    style={{ left: n.x, top: n.y, width: CARD_W, height: CARD_H }}
                    onMouseEnter={() => setHover(n.id)} onMouseLeave={() => setHover(null)} onFocus={() => setHover(n.id)} onBlur={() => setHover(null)}
                    onClick={() => setSelected(selected === n.id ? null : n.id)} aria-pressed={selected === n.id}
                    aria-label={`${n.label}, ${n.count} records`}>
                    <span className="am-kicker">{n.col === "people" ? n.role : n.col === "paths" ? (n.description || "").split(":")[0] : n.kind}</span>
                    <span className="am-title">{n.col === "people" && <span className="am-avatar" aria-hidden="true">{initials(n.label)}</span>}{n.label}</span>
                    <span className="am-count">{n.count} record{n.count === 1 ? "" : "s"}</span>
                  </button>;
                })}
              </div>
            </div>
          </div>
          {sel && <aside className="am-panel" aria-label={`Records for ${sel.label}`}>
            <div className="ops-toolbar"><div><p className="ops-eyebrow">{sel.col === "people" ? `${sel.role} · ${sel.email}` : sel.description || sel.kind}</p><h3>{sel.label}</h3></div>
              <button className="ops-link" onClick={() => setSelected(null)} aria-label="Close">✕</button></div>
            {sel.records.length ? <ul className="am-records">{sel.records.slice(0, 100).map((r, i) => <li key={i}><strong>{r.title}</strong><small>{r.detail}{r.when ? ` · ${relative(r.when)}` : ""}</small></li>)}</ul>
              : <p className="ops-muted">No records yet.</p>}
          </aside>}
        </div>
        <footer className="am-legend"><span><svg width="34" height="8" aria-hidden="true"><line x1="0" y1="4" x2="34" y2="4" className="am-edge recorded" /></svg> An approved grant or a signed action</span>
          <span><svg width="34" height="8" aria-hidden="true"><line x1="0" y1="4" x2="34" y2="4" className="am-edge scope" /></svg> What a role allows</span>
          <span className="ops-muted">Keyboard: Tab through cards · Enter to inspect</span></footer>
      </section>}
    </div>
  );
}

function AccessList({ data }) {
  const byId = Object.fromEntries([...data.people, ...data.paths, ...data.resources].map((n) => [n.id, n]));
  return (
    <section className="card ops-section" aria-label="Access list">
      {data.people.map((p) => {
        const paths = data.edges.filter((e) => e.from === p.id);
        return <details key={p.id} className="am-list-item"><summary><strong>{p.email}</strong> <Status tone="neutral">{p.role}</Status> <span className="ops-muted">{p.count} records</span></summary>
          <ul>{paths.map((e) => {
            const reach = data.edges.filter((x) => x.from === e.to).map((x) => byId[x.to]?.label).filter(Boolean);
            return <li key={e.to}>{byId[e.to]?.label} <small className="ops-muted">({e.kind === "recorded" ? "granted or used" : "by role"})</small>{reach.length > 0 && <> → {reach.join(", ")}</>}</li>;
          })}</ul>
          {p.records.length > 0 && <ul className="am-records">{p.records.slice(0, 20).map((r, i) => <li key={i}><strong>{r.title}</strong><small>{r.detail}{r.when ? ` · ${relative(r.when)}` : ""}</small></li>)}</ul>}
        </details>;
      })}
    </section>
  );
}
