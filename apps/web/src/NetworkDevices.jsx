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
      {snmp.version === "2c" && <label className="field"><span>Community</span><input className="field-input" type="password" autoComplete="off" value={snmp.community} onChange={f("community")} /></label>}
      {snmp.version === "3" && <>
        <label className="field"><span>User</span><input className="field-input" autoComplete="off" value={snmp.user} onChange={f("user")} /></label>
        <label className="field"><span>Authentication</span><select className="field-input" value={snmp.auth_protocol} onChange={f("auth_protocol")}><option value="SHA256">SHA-256</option><option value="SHA">SHA-1</option></select></label>
        <label className="field"><span>Authentication password</span><input className="field-input" type="password" autoComplete="new-password" value={snmp.auth_password} onChange={f("auth_password")} /></label>
        <label className="field"><span>Privacy</span><select className="field-input" value={snmp.priv_protocol} onChange={f("priv_protocol")}><option value="AES">AES-128</option><option value="none">None</option></select></label>
        {snmp.priv_protocol === "AES" && <label className="field"><span>Privacy password</span><input className="field-input" type="password" autoComplete="new-password" value={snmp.priv_password} onChange={f("priv_password")} /></label>}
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
        {canWrite && <button className="ops-link danger" onClick={() => { if (window.confirm(`Stop monitoring ${d.name}? Its history stays in the record.`)) act(() => api(`/v1/network-devices/${d.id}`, { method: "DELETE" }), "Removed."); }}>Stop monitoring</button>}
      </div>
      {editing && <form onSubmit={(e) => { e.preventDefault(); act(() => api(`/v1/network-devices/${d.id}`, { method: "PUT", body: JSON.stringify({ snmp }) }), "Saved; checking again now."); setEditing(false); }}>
        <SnmpFields snmp={snmp} setSnmp={setSnmp} /><button className="ops-button primary">Save</button></form>}
      {note && <p role="status" className="ops-muted">{note}</p>}
      {d.interfaces?.length ? <DataTable columns={["Port", "Description", "Enabled", "Link", "Speed"]}>
        {d.interfaces.map((i) => <tr key={i.index}><td className="font-mono">{i.name}</td><td>{i.alias || "—"}</td><td>{i.admin}</td>
          <td><Status tone={i.oper === "up" ? "good" : i.admin === "up" ? "bad" : "neutral"}>{i.oper}</Status></td><td>{speed(i.speed_bps)}</td></tr>)}
      </DataTable> : <p className="ops-muted">{d.snmp_version === "none" ? "SNMP is off for this device; only reachability is checked." : "No port data yet."}</p>}
    </div>
  );
}
