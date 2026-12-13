import PasswordInput from "./PasswordInput.jsx";
import { askConfirm } from "./ConfirmDialog.jsx";
import React, { useEffect, useState } from "react";
import { DataTable, Empty, Metrics, PageHead, Status } from "./Operations";
import { relative } from "./shared";

const METHODS = {
  redfish: "Server management controller (iDRAC, iLO, Supermicro, Lenovo XCC: Redfish)",
  wol: "Wake-on-LAN (network card)",
  poe: "PoE switch port (access points, cameras, phones)",
};
const ON = new Set(["on", "delivering power"]);
const OFF = new Set(["off", "disabled", "searching"]);

export function PowerPage({ api, canWrite, devices }) {
  const [data, setData] = useState(null);
  const [nds, setNds] = useState([]);
  const [form, setForm] = useState(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const load = () => api("/v1/power").then(setData).catch((e) => setError(e.message));
  useEffect(() => { load(); api("/v1/network-devices").then((r) => setNds(r.devices)).catch(() => setNds([])); const t = setInterval(load, 15000); return () => clearInterval(t); }, []);
  if (!data) return <div className="ops-page"><p className="ops-muted">{error || "Loading…"}</p></div>;
  const ts = data.targets;
  async function act(t, action) {
    const meta = data.actions[action];
    if (meta.approval && !await askConfirm(`${meta.label}: ${t.name}? This cuts power, so it needs an approval first.`)) return;
    setNote("");
    try { const r = await api(`/v1/power/targets/${t.id}/action`, { method: "POST", body: JSON.stringify({ action }) }); setNote(`${meta.label} (${t.name}): ${r.note}`); load(); }
    catch (e) { setNote(e.message); }
  }
  return (
    <div className="ops-page">
      <PageHead eyebrow="Operations" title="Power" description="Switch servers and devices on remotely, for example after a power cut, through the agent at the site (the collector). Use the server's management controller (iDRAC, iLO and others), Wake-on-LAN, or the PoE port it is plugged into. Switching on runs at once; switching off, restarting or power cycling needs an approval. Mark a server 'Keep on' and ProofOS checks it every few minutes and switches it back on if it finds it off.">
        {canWrite && <button className="ops-button primary" onClick={() => setForm(form ? null : { name: "", method: "redfish", collector_id: "", device_id: "", host: "", username: "", password: "", mac: "", broadcast: "", network_device_id: "", poe_index: "", keep_on: true })}>{form ? "Close" : "Add a device to power"}</button>}
      </PageHead>
      {error && <p role="alert">{error}</p>}
      <Metrics items={[["Devices", ts.length, `${ts.filter((t) => t.keep_on).length} kept on`], ["On", ts.filter((t) => ON.has(t.state)).length, "Reported by the controller or switch"],
        ["Off", ts.filter((t) => OFF.has(t.state)).length, "Keep-on devices are switched back on"], ["Wake-on-LAN", ts.filter((t) => t.method === "wol").length, "State not reported"]]} />
      {form && <TargetForm api={api} form={form} setForm={setForm} devices={devices} nds={nds} onDone={() => { setForm(null); load(); }} />}
      {note && <p role="status" className="ops-note">{note}</p>}
      {ts.length ? <DataTable columns={["Device", "How", "Power", "Actions"]}>{ts.map((t) => <tr key={t.id}>
        <td><strong>{t.name}</strong>{t.device && <small>{t.device}</small>}<small>via {t.collector}</small>{t.keep_on && <small><Status tone="good">keep on</Status></small>}</td>
        <td><small>{t.method === "redfish" ? `Controller ${t.host}` : t.method === "wol" ? `Wake-on-LAN ${t.mac}` : `PoE port ${t.poe_index}`}</small></td>
        <td>{t.state ? <Status tone={ON.has(t.state) ? "good" : OFF.has(t.state) ? "bad" : "neutral"}>{t.state}</Status> : <span className="ops-muted">{t.method === "wol" ? "not reported" : "checking…"}</span>}
          {t.checked && <small>checked {relative(t.checked)}</small>}{t.detail && <small>{t.detail}</small>}
          {t.recent[0] && <small>Last: {t.recent[0].label} · {t.recent[0].status}{t.recent[0].result ? ` · ${t.recent[0].result}` : ""}</small>}</td>
        <td>{canWrite ? <div className="ops-toolbar">
          {t.actions.includes("on") && <button className="ops-button primary" onClick={() => act(t, "on")}>Power on</button>}
          {t.actions.filter((a) => !["on", "status"].includes(a)).map((a) => <button key={a} className="ops-link" onClick={() => act(t, a)}>{data.actions[a].label}{data.actions[a].approval ? " (approval)" : ""}</button>)}
          {t.actions.includes("status") && <button className="ops-link" onClick={() => act(t, "status")}>Check now</button>}
          <button className="ops-link" onClick={() => setForm({ ...t, device_id: t.device_id || "", network_device_id: t.network_device_id || "", username: "", password: "", broadcast: "" })}>Edit</button>
          <button className="ops-link danger" onClick={async () => { if (await askConfirm(`Stop managing power for ${t.name}?`)) { await api(`/v1/power/targets/${t.id}`, { method: "DELETE" }); load(); } }}>Remove</button>
        </div> : <small>Admins and managers can switch power.</small>}</td></tr>)}</DataTable>
        : <Empty title="Nothing to power yet">Add a server's management controller (iDRAC, iLO…), a PC for Wake-on-LAN, or a PoE port.</Empty>}
      <Guide />
    </div>
  );
}

function TargetForm({ api, form, setForm, devices, nds, onDone }) {
  const [error, setError] = useState("");
  const [macs, setMacs] = useState([]);
  const collectors = devices.filter((d) => d.agent_version && d.device_type !== "network");
  const f = (k) => (e) => setForm({ ...form, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  useEffect(() => { if (form.method === "wol" && form.device_id) api(`/v1/power/macs/${form.device_id}`).then((r) => setMacs(r.macs)).catch(() => setMacs([])); else setMacs([]); }, [form.method, form.device_id]);
  async function save(e) {
    e.preventDefault(); setError("");
    const body = { ...form, collector_id: Number(form.collector_id), device_id: form.device_id ? Number(form.device_id) : null, network_device_id: form.network_device_id ? Number(form.network_device_id) : null };
    try { await api(form.id ? `/v1/power/targets/${form.id}` : "/v1/power/targets", { method: form.id ? "PUT" : "POST", body: JSON.stringify(body) }); onDone(); } catch (x) { setError(x.message); }
  }
  return <form className="card ops-section" onSubmit={save} aria-label="Power target">
    <div className="ops-form-grid">
      <label className="field"><span>Name</span><input className="field-input" required value={form.name} onChange={f("name")} placeholder="esx-host-01" /></label>
      <label className="field"><span>How to switch it on</span><select className="field-input" value={form.method} onChange={f("method")}>{Object.entries(METHODS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
      <label className="field"><span>Collector (an agent at the same site, on the same network)</span><select className="field-input" required value={form.collector_id} onChange={f("collector_id")}><option value="">Choose…</option>{collectors.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}</select></label>
      <label className="field"><span>Which endpoint is it (optional)</span><select className="field-input" value={form.device_id} onChange={f("device_id")}><option value="">—</option>{devices.map((d) => <option key={d.id} value={d.id}>{d.hostname}</option>)}</select></label>
      {form.method === "redfish" && <>
        <label className="field"><span>Controller address (iDRAC / iLO IP or name)</span><input className="field-input" required value={form.host} onChange={f("host")} placeholder="10.0.0.50" /></label>
        <label className="field"><span>Controller username</span><input className="field-input" required value={form.username} onChange={f("username")} autoComplete="off" /></label>
        <label className="field"><span>Controller password{form.id ? " (leave empty to keep)" : ""}</span><PasswordInput className="field-input" type="password" value={form.password} onChange={f("password")} autoComplete="new-password" /></label>
      </>}
      {form.method === "wol" && <>
        <label className="field"><span>MAC address</span><input className="field-input" required value={form.mac} onChange={f("mac")} placeholder="00:1a:2b:3c:4d:5e" list="wol-macs" />
          <datalist id="wol-macs">{macs.map((m) => <option key={m.mac} value={m.mac}>{m.interface}</option>)}</datalist>{macs.length > 0 && <small className="ops-muted">Reported by the agent: {macs.map((m) => `${m.interface} ${m.mac}`).join(" · ")}</small>}</label>
        <label className="field"><span>Subnet broadcast (optional)</span><input className="field-input" value={form.broadcast} onChange={f("broadcast")} placeholder="192.168.1.255" /></label>
      </>}
      {form.method === "poe" && <>
        <label className="field"><span>Switch (from Network devices, with SNMP write access)</span><select className="field-input" required value={form.network_device_id} onChange={f("network_device_id")}><option value="">Choose…</option>{nds.map((n) => <option key={n.id} value={n.id}>{n.name}</option>)}</select></label>
        <label className="field"><span>PoE port (group.port)</span><input className="field-input" required value={form.poe_index} onChange={f("poe_index")} placeholder="1.12" /></label>
      </>}
    </div>
    {form.method !== "wol" && <label className="check-inline"><input type="checkbox" checked={form.keep_on} onChange={f("keep_on")} />Keep on: check every 5 minutes and switch it back on if it is found off (after a power cut)</label>}
    {error && <p role="alert">{error}</p>}
    <button className="ops-button primary">Save</button>
  </form>;
}

function Guide() {
  return <section className="card ops-section" aria-label="Making servers come back by themselves">
    <h2 className="ops-section-title">Make servers come back by themselves after a power cut</h2>
    <ol className="cx-findings" style={{ color: "inherit" }}>
      <li><strong>BIOS / controller:</strong> set "AC power recovery" / "Restore on AC power loss" to <em>Power On</em> or <em>Last state</em>. For Redfish devices, ProofOS offers <em>Turn on automatically after a power cut</em>, which sets it for you.</li>
      <li><strong>Wake-on-LAN:</strong> enable it in the BIOS and on the network card (Windows: Device Manager → the adapter → Power Management and Advanced → Wake on Magic Packet). It works from power-off only on wired connections.</li>
      <li><strong>The collector must come back first:</strong> put it on a UPS, set it to power on after a power cut, and keep the network switch and firewall on the UPS too.</li>
      <li><strong>Mark important servers "Keep on"</strong> so ProofOS switches them back on if they stayed off.</li>
      <li>Commands to do the same by hand (PowerShell, ipmitool, racadm, Redfish with curl, etherwake/wakeonlan) are in <strong>Vybe → Command vault</strong>, category <em>Power</em>.</li>
    </ol>
  </section>;
}
