import PasswordInput from "./PasswordInput.jsx";
import { askConfirm } from "./ConfirmDialog.jsx";
import React, { useEffect, useState } from "react";
import { DataTable, Empty, Metrics, PageHead, Status } from "./Operations";
import { relative } from "./shared";

const EMPTY_SNMP = { version: "3", community: "", user: "", auth_protocol: "SHA256", auth_password: "", priv_protocol: "AES", priv_password: "" };

function uptime(s) {
  if (s == null) return "—";
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600);
  return d ? `${d} d ${h} h` : `${h} h ${Math.floor((s % 3600) / 60)} min`;
}
function speed(bps) { if (!bps) return "—"; return bps >= 1e9 ? `${bps / 1e9} Gb/s` : `${Math.round(bps / 1e6)} Mb/s`; }

/* Switches, routers, firewalls, printers and access points, polled by a collector agent on the same network. */
export function NetworkDevicesPage({ api, canWrite }) {
  const [data, setData] = useState({ devices: [], collectors: [] });
  const [found, setFound] = useState([]);
  const [open, setOpen] = useState(null);
  const [detail, setDetail] = useState(null);
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState("");
  const load = () => Promise.all([api("/v1/network-devices").then(setData), api("/v1/network-devices/discovered").then((r) => setFound(r.hosts)).catch(() => setFound([]))]).catch((e) => setError(e.message));
  useEffect(() => { load(); const t = setInterval(load, 30000); return () => clearInterval(t); }, []);
  useEffect(() => { if (open) api(`/v1/network-devices/${open}`).then(setDetail).catch(() => setDetail(null)); else setDetail(null); }, [open, data]);
  const devs = data.devices;
  return (
    <div className="ops-page">
      <PageHead eyebrow="Operations" title="Network devices" description="Switches, routers, firewalls, printers and access points cannot run an agent. An agent on the same network (the collector) checks they answer and reads them over SNMP: name, model, uptime and every port. You are alerted when a device stops answering or a port in use goes down.">
        {canWrite && <button className="ops-button primary" onClick={() => setAdding(!adding)}>{adding ? "Close" : "Add network device"}</button>}
      </PageHead>
      {error && <p role="alert">{error}</p>}
      <Metrics items={[
        ["Network devices", devs.length, `${data.collectors.length} possible collector${data.collectors.length === 1 ? "" : "s"}`],
        ["Not answering", devs.filter((d) => d.reachable === false).length, "Critical alert raised"],
        ["Ports down", devs.reduce((n, d) => n + (d.interfaces_down || 0), 0), "Enabled ports with no link"],
        ["Found, not added", found.length, "From network scans"],
      ]} />
      {adding && <AddForm api={api} collectors={data.collectors} hosts={[]} onDone={() => { setAdding(false); load(); }} />}
      {devs.length ? <DataTable columns={["Device", "Model", "Status", "Ports", "Collector", ""]}>
        {devs.map((d) => <React.Fragment key={d.id}>
          <tr>
            <td><strong>{d.name}</strong><small className="font-mono">{d.host}{d.port !== 161 ? `:${d.port}` : ""}</small></td>
            <td>{d.vendor || <span className="ops-muted">unknown</span>}<small>{d.model ? d.model.slice(0, 70) : d.snmp_version === "none" ? "reachability only" : ""}</small></td>
            <td>{d.reachable == null ? <Status tone="neutral">waiting</Status> : <Status tone={d.reachable ? "good" : "bad"}>{d.reachable ? "answering" : "not answering"}</Status>}
              {d.snmp_ok === false && <small className="ops-muted">SNMP: {d.last_error}</small>}
              {d.last_polled_at && <small className="ops-muted">checked {relative(d.last_polled_at)}</small>}</td>
            <td>{d.snmp_ok ? <>{d.interfaces_up} up{d.interfaces_down ? <> · <Status tone="warn">{d.interfaces_down} down</Status></> : ""}</> : "—"}</td>
            <td>{d.collector.hostname}{!d.collector.online && <small><Status tone="warn">collector offline</Status></small>}</td>
            <td><button className="ops-link" onClick={() => setOpen(open === d.id ? null : d.id)}>{open === d.id ? "Close" : "Open"}</button></td>
          </tr>
          {open === d.id && detail && <tr><td colSpan={6}><DeviceDetail api={api} d={detail} canWrite={canWrite} onChange={load} /></td></tr>}
        </React.Fragment>)}
      </DataTable> : <Empty title="No network devices yet">Choose Add network device, or scan a network from an agent (Devices → an endpoint → Operations → Network scan) and add what it finds.</Empty>}
      {devs.length > 0 && <NetworkMap api={api} />}
      {found.length > 0 && canWrite && <FoundList api={api} found={found} collectors={data.collectors} onDone={load} />}
    </div>
  );
}

function SnmpFields({ snmp, setSnmp }) {
  const f = (k) => (e) => setSnmp({ ...snmp, [k]: e.target.value });
  return (
    <div className="ops-form-grid">
      <label className="field"><span>SNMP</span><select className="field-input" value={snmp.version} onChange={f("version")}>
        <option value="3">v3 (secure, recommended)</option><option value="2c">v2c (community string)</option><option value="none">None: only check it answers</option></select></label>
      {snmp.version === "2c" && <label className="field"><span>Community</span><PasswordInput className="field-input" type="password" autoComplete="new-password" value={snmp.community} onChange={f("community")} /></label>}
      {snmp.version === "3" && <>
        <label className="field"><span>User</span><input className="field-input" autoComplete="off" value={snmp.user} onChange={f("user")} /></label>
        <label className="field"><span>Authentication</span><select className="field-input" value={snmp.auth_protocol} onChange={f("auth_protocol")}><option value="SHA256">SHA-256</option><option value="SHA">SHA-1</option></select></label>
        <label className="field"><span>Authentication password</span><PasswordInput className="field-input" type="password" autoComplete="new-password" value={snmp.auth_password} onChange={f("auth_password")} /></label>
        <label className="field"><span>Privacy</span><select className="field-input" value={snmp.priv_protocol} onChange={f("priv_protocol")}><option value="AES">AES-128</option><option value="none">None</option></select></label>
        {snmp.priv_protocol === "AES" && <label className="field"><span>Privacy password</span><PasswordInput className="field-input" type="password" autoComplete="new-password" value={snmp.priv_password} onChange={f("priv_password")} /></label>}
      </>}
    </div>
  );
}

function AddForm({ api, collectors, hosts, onDone }) {
  const [collector, setCollector] = useState(collectors.find((c) => c.online)?.id || collectors[0]?.id || "");
  const [lines, setLines] = useState(hosts.join("\n"));
  const [snmp, setSnmp] = useState(EMPTY_SNMP);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(e) {
    e.preventDefault(); setBusy(true); setError("");
    const devices = lines.split(/\n+/).map((l) => l.trim()).filter(Boolean).map((l) => { const [host, ...name] = l.split(/\s+/); return { host, name: name.join(" ") }; });
    try { await api("/v1/network-devices", { method: "POST", body: JSON.stringify({ collector_id: Number(collector), devices, snmp }) }); onDone(); }
    catch (err) { setError(err.message); } finally { setBusy(false); }
  }
  if (!collectors.length) return <p className="ops-note">Install the ProofOS agent on a computer or server on the same network first; it becomes the collector.</p>;
  return (
    <form className="card ops-section" onSubmit={submit} aria-label="Add network device">
      <div className="ops-form-grid">
        <label className="field"><span>Collector (an agent on the same network)</span><select className="field-input" value={collector} onChange={(e) => setCollector(e.target.value)}>
          {collectors.map((c) => <option key={c.id} value={c.id}>{c.hostname}{c.online ? "" : " (offline)"}</option>)}</select></label>
        <label className="field"><span>Addresses, one per line (optionally followed by a name)</span><textarea className="field-input" rows={4} required value={lines} onChange={(e) => setLines(e.target.value)} placeholder={"192.168.1.1 core-switch\n192.168.1.254 firewall"} /></label>
      </div>
      <SnmpFields snmp={snmp} setSnmp={setSnmp} />
      <p className="ops-muted">Credentials are stored encrypted and sent only to the collector. ProofOS only reads; it never changes a device's settings.</p>
      {error && <p role="alert">{error}</p>}
      <button className="ops-button primary" disabled={busy}>{busy ? "Adding…" : "Add and start monitoring"}</button>
    </form>
  );
}

function FoundList({ api, found, collectors, onDone }) {
  const [picked, setPicked] = useState([]);
  const [show, setShow] = useState(false);
  return (
    <section className="card ops-section" aria-label="Found on your network">
      <div className="ops-toolbar"><div><h2 className="ops-section-title">Found on your network</h2><p className="ops-muted">From recent network scans. Tick the devices to monitor.</p></div>
        <button className="ops-button" disabled={!picked.length} onClick={() => setShow(true)}>Add {picked.length || ""} selected</button></div>
      <DataTable columns={["", "Address", "Name", "Looks like", "Open ports", "Found by"]}>
        {found.slice(0, 200).map((h) => <tr key={h.ip}>
          <td><input type="checkbox" aria-label={`Select ${h.ip}`} checked={picked.includes(h.ip)} onChange={(e) => setPicked(e.target.checked ? [...picked, h.ip] : picked.filter((x) => x !== h.ip))} /></td>
          <td className="font-mono">{h.ip}</td><td>{h.hostname || "—"}</td><td>{h.kind}</td><td><small>{h.services.join(", ") || "—"}</small></td><td>{h.collector}</td>
        </tr>)}
      </DataTable>
      {show && <AddForm api={api} collectors={collectors} hosts={picked.map((ip) => { const h = found.find((x) => x.ip === ip); return h?.hostname ? `${ip} ${h.hostname}` : ip; })} onDone={() => { setShow(false); setPicked([]); onDone(); }} />}
    </section>
  );
}

function DeviceDetail({ api, d, canWrite, onChange }) {
  const [editing, setEditing] = useState(false);
  const [snmp, setSnmp] = useState({ ...EMPTY_SNMP, version: d.snmp_version === "none" ? "none" : d.snmp_version });
  const [note, setNote] = useState("");
  async function act(fn, done) { setNote(""); try { await fn(); setNote(done); onChange(); } catch (e) { setNote(e.message); } }
  return (
    <div className="lead-detail">
      <p className="ops-muted">{[d.sys_descr?.split("\n")[0], d.location && `Location: ${d.location}`, d.contact && `Contact: ${d.contact}`, d.uptime_s != null && `Up ${uptime(d.uptime_s)}`, d.latency_ms != null && `${d.latency_ms} ms`].filter(Boolean).join(" · ")}</p>
      <div className="ops-toolbar">
        <button className="ops-button" onClick={() => act(() => api(`/v1/network-devices/${d.id}/poll-now`, { method: "POST", body: "{}" }), "Checking within about 30 seconds.")}>Check now</button>
        {canWrite && <button className="ops-link" onClick={() => setEditing(!editing)}>{editing ? "Cancel" : "Change SNMP settings"}</button>}
        {canWrite && <button className="ops-link danger" onClick={async () => { if (await askConfirm(`Stop monitoring ${d.name}? Its history stays in the record.`)) act(() => api(`/v1/network-devices/${d.id}`, { method: "DELETE" }), "Removed."); }}>Stop monitoring</button>}
      </div>
      {editing && <form onSubmit={(e) => { e.preventDefault(); act(() => api(`/v1/network-devices/${d.id}`, { method: "PUT", body: JSON.stringify({ snmp }) }), "Saved; checking again now."); setEditing(false); }}>
        <SnmpFields snmp={snmp} setSnmp={setSnmp} /><button className="ops-button primary">Save</button></form>}
      {note && <p role="status" className="ops-muted">{note}</p>}
      {d.interfaces?.length ? <DataTable columns={["Port", "Description", "Enabled", "Link", "Speed"]}>
        {d.interfaces.map((i) => <tr key={i.index}><td className="font-mono">{i.name}</td><td>{i.alias || "—"}</td><td>{i.admin}</td>
          <td><Status tone={i.oper === "up" ? "good" : i.admin === "up" ? "bad" : "neutral"}>{i.oper}</Status></td><td>{speed(i.speed_bps)}</td></tr>)}
      </DataTable> : <p className="ops-muted">{d.snmp_version === "none" ? "SNMP is off for this device; only reachability is checked." : "No port data yet."}</p>}
      {d.neighbors?.length > 0 && <><h3 className="ops-section-title">Neighbours (LLDP)</h3>
        <DataTable columns={["This port", "Connected to", "Their port"]}>{d.neighbors.map((n, i) => <tr key={i}><td className="font-mono">{n.local_port}</td>
          <td><strong>{n.remote_name || n.remote_chassis}</strong>{n.remote_descr && <small>{n.remote_descr.slice(0, 80)}</small>}</td><td className="font-mono">{n.remote_port}</td></tr>)}</DataTable></>}
      <TrafficAndTraps api={api} id={d.id} />
      <ConfigBackups api={api} d={d} canWrite={canWrite} />
    </div>
  );
}

/* ---------------------------------------------------------------- configuration backups */
const volume = (b) => b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : b >= 1e6 ? `${(b / 1e6).toFixed(1)} MB` : `${Math.round(b / 1e3)} kB`;

function TrafficAndTraps({ api, id }) {
  const [flows, setFlows] = useState(null);
  const [traps, setTraps] = useState([]);
  useEffect(() => {
    api(`/v1/network-devices/${id}/flows`).then(setFlows).catch(() => setFlows(null));
    api(`/v1/network-devices/${id}/traps`).then((r) => setTraps(Array.isArray(r) ? r : [])).catch(() => setTraps([]));
  }, [id]);
  return (
    <div className="lead-detail">
      <h4>Traffic, last 24 hours</h4>
      {!flows?.windows ? <p className="ops-muted">No NetFlow or IPFIX received. To see what uses the link, point the device's flow export at its collector on UDP 2055.</p> : <>
        <p>{volume(flows.bytes)} in {flows.flows} flows. Sampled exports are shown as sent.</p>
        <table className="ops-table"><thead><tr><th>Source</th><th>Destination</th><th>Service</th><th>Data</th></tr></thead>
          <tbody>{flows.conversations.map((c) => <tr key={`${c.src}-${c.dst}-${c.service}`}><td>{c.src}</td><td>{c.dst}</td><td>{c.service}</td><td>{volume(c.bytes)}</td></tr>)}</tbody></table>
      </>}
      {traps.length > 0 && <><h4>Recent SNMP traps</h4><ul>{traps.slice(0, 10).map((t) => <li key={t.id}>{t.summary}</li>)}</ul></>}
    </div>
  );
}

function ConfigBackups({ api, d, canWrite }) {
  const [info, setInfo] = useState(null);
  const [form, setForm] = useState(null);
  const [view, setView] = useState(null);
  const [key, setKey] = useState(null);
  const [note, setNote] = useState("");
  const load = () => api(`/v1/network-devices/${d.id}/configs`).then((r) => { setInfo(r); setForm((f) => f || { username: r.username, port: r.port, platform: "" }); }).catch(() => setInfo(null));
  useEffect(() => { load(); }, [d.id]);
  if (!info) return null;
  async function save(e) {
    e.preventDefault(); setNote("");
    try { await api(`/v1/network-devices/${d.id}/config-backup`, { method: "PUT", body: JSON.stringify(form) }); setNote(form.username ? "Saved. Back up now, or wait for the daily backup." : "Configuration backups turned off."); load(); }
    catch (x) { setNote(x.message); }
  }
  return (
    <section aria-label="Configuration backups">
      <h3 className="ops-section-title">Configuration backups</h3>
      <p className="ops-muted">Daily, over SSH from the collector, with this workspace's key (no passwords stored). Only read-only commands run; a version is kept only when the configuration changed, and a change raises an alert.{info.host_key_pinned && " The device's SSH host key is pinned: a replaced device is noticed."}</p>
      {canWrite && <form className="ops-toolbar" onSubmit={save}>
        <label className="field"><span>SSH username</span><input className="field-input" value={form.username} placeholder="proofos-ro (empty = off)" onChange={(e) => setForm({ ...form, username: e.target.value })} /></label>
        <label className="field"><span>Port</span><input className="field-input" type="number" min="1" max="65535" value={form.port} onChange={(e) => setForm({ ...form, port: Number(e.target.value) })} style={{ width: 90 }} /></label>
        <button className="ops-button">Save</button>
        {info.enabled && <button type="button" className="ops-button primary" onClick={async () => { setNote(""); try { const r = await api(`/v1/network-devices/${d.id}/config-backup/run`, { method: "POST", body: "{}" }); setNote(r.note); setTimeout(load, 5000); } catch (x) { setNote(x.message); } }}>Back up now</button>}
        <button type="button" className="ops-link" onClick={() => key ? setKey(null) : api("/v1/network-devices/ssh-key").then(setKey).catch((x) => setNote(x.message))}>{key ? "Hide the SSH key" : "Show the SSH key to add on the device"}</button>
      </form>}
      {note && <p role="status" className="ops-muted">{note}</p>}
      {key && <div className="lead-detail"><p>Add this public key to a <strong>read-only</strong> user on the device (platform detected: <strong>{info.platform}</strong>):</p>
        <pre className="ops-code">{key.public_key}</pre>
        <DataTable columns={["Platform", "How to add the key", "What ProofOS runs"]}>{key.platforms.filter((p) => p.how).map((p) => <tr key={p.key}><td>{p.label}</td><td><small>{p.how}</small></td><td className="font-mono"><small>{p.commands.join("; ")}</small></td></tr>)}</DataTable></div>}
      {info.versions.length ? <DataTable columns={["When", "Result", "Change", ""]}>{info.versions.map((v) => <tr key={v.id}>
        <td><small>{relative(v.finished_at || v.created_at)}</small><small>{v.requested_by === "schedule" ? "daily" : v.requested_by}</small></td>
        <td><Status tone={{ success: "good", unchanged: "neutral", failed: "bad", running: "neutral", queued: "neutral" }[v.status]}>{v.status === "success" ? "saved" : v.status}</Status>{v.error && <small>{v.error}</small>}</td>
        <td>{v.status === "success" ? <span className="font-mono">+{v.added} / −{v.removed}</span> : "—"}</td>
        <td>{v.has_text && canWrite && <button className="ops-link" onClick={() => view?.id === v.id ? setView(null) : api(`/v1/network-devices/${d.id}/configs/${v.id}`).then(setView).catch((x) => setNote(x.message))}>{view?.id === v.id ? "Close" : "View changes"}</button>}</td>
      </tr>)}</DataTable> : info.enabled ? <p className="ops-muted">No backups yet.</p> : null}
      {view && <div className="lead-detail"><DiffView text={view.diff} /><details><summary>Full configuration (version {view.id})</summary><pre className="ops-code">{view.config}</pre></details></div>}
    </section>
  );
}

function DiffView({ text }) {
  if (!text) return <p className="ops-muted">First backup: nothing to compare with yet.</p>;
  return <pre className="ops-code diff-view">{text.split("\n").map((l, i) => <span key={i} className={l.startsWith("+") && !l.startsWith("+++") ? "add" : l.startsWith("-") && !l.startsWith("---") ? "del" : l.startsWith("@@") ? "hunk" : ""}>{l}{"\n"}</span>)}</pre>;
}

/* ---------------------------------------------------------------- LLDP network map */
function NetworkMap({ api }) {
  const [topo, setTopo] = useState(null);
  const [hover, setHover] = useState(null);
  useEffect(() => { api("/v1/network-devices/topology").then(setTopo).catch(() => setTopo(null)); }, []);
  if (!topo) return null;
  const n = topo.nodes.length;
  const degree = Object.fromEntries(topo.nodes.map((x) => [x.id, topo.links.filter((l) => l.source === x.id || l.target === x.id).length]));
  const ordered = [...topo.nodes].sort((a, b) => degree[b.id] - degree[a.id]);
  const W = 760, H = Math.max(320, 120 + n * 14), cx = W / 2, cy = H / 2, R = Math.min(W, H) / 2 - 70;
  const pos = {};
  ordered.forEach((x, i) => {
    if (i === 0 && n > 2) pos[x.id] = { x: cx, y: cy };  // the most connected device in the middle
    else { const k = n > 2 ? i - 1 : i, m = n > 2 ? n - 1 : n; const a = (2 * Math.PI * k) / Math.max(m, 1) - Math.PI / 2; pos[x.id] = { x: cx + R * Math.cos(a), y: cy + R * Math.sin(a) }; }
  });
  const tone = { network: "var(--acc, #6366f1)", endpoint: "#22b8d8", unmanaged: "#94a3b8" };
  return (
    <section className="card ops-section" aria-label="Network map">
      <h2 className="ops-section-title">Network map</h2>
      <p className="ops-muted">Built from LLDP: what each switch and router reports is plugged into its ports. Grey devices are seen on the network but not monitored. Hover a line for the ports.</p>
      {topo.links.length ? <div className="net-map"><svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Network map: ${n} devices, ${topo.links.length} links`}>
        {topo.links.map((l, i) => { const a = pos[l.source], b = pos[l.target]; const on = !hover || hover === l.source || hover === l.target;
          return <line key={i} x1={a.x} y1={a.y} x2={b.x} y2={b.y} stroke="currentColor" strokeOpacity={on ? 0.55 : 0.12} strokeWidth="1.6"><title>{`${l.source_port || "?"} ↔ ${l.target_port || "?"}`}</title></line>; })}
        {topo.nodes.map((x) => { const p = pos[x.id]; return <g key={x.id} transform={`translate(${p.x},${p.y})`} onMouseEnter={() => setHover(x.id)} onMouseLeave={() => setHover(null)} tabIndex={0} onFocus={() => setHover(x.id)} onBlur={() => setHover(null)}>
          <circle r="9" fill={x.reachable === false ? "#ef4444" : tone[x.kind]} stroke="var(--bg, #fff)" strokeWidth="2" />
          <text y="24" textAnchor="middle" fontSize="12" fill="currentColor">{x.label.length > 22 ? x.label.slice(0, 21) + "…" : x.label}</text>
          <title>{`${x.label}${x.model ? " · " + x.model : ""}${x.kind === "unmanaged" ? " (not monitored)" : ""}`}</title></g>; })}
      </svg></div> : <p className="ops-muted">{topo.note}</p>}
    </section>
  );
}
