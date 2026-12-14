import { useState, useEffect } from 'react';
import { AgentInstall } from './Rmm.jsx';

export default function HomeDashboard({ api, canWrite, apiBase, onChanged }) {
  const [summary, setSummary] = useState(null);
  const [discovered, setDiscovered] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [addName, setAddName] = useState('');
  const [addOs, setAddOs] = useState('Windows');
  const [addPerson, setAddPerson] = useState('');
  const [editPerson, setEditPerson] = useState({});
  const [install, setInstall] = useState(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        setLoading(true);
        setError(null);
        const sum = await api('/v1/home/summary', { method: 'GET' });
        let disc = null;
        try {
          disc = await api('/v1/network-devices/discovered', { method: 'GET' });
        } catch {
          disc = null;
        }
        if (!cancelled) {
          setSummary(sum);
          setDiscovered(disc);
        }
      } catch (e) {
        if (!cancelled) {
          setError(e instanceof Error ? e : new Error(String(e)));
          setLoading(false);
        }
      }
      if (!cancelled) setLoading(false);
    }
    load();
    return () => { cancelled = true; };
  }, [api]);

  if (loading) {
    return (
      <div className="ops-page">
        <div role="alert" aria-live="polite">Loading…</div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="ops-page">
        <div role="alert">{error.message}</div>
      </div>
    );
  }

  const people = summary?.people ?? [];
  const digest = summary?.digest ?? {};
  const totals = summary?.totals ?? {};
  const needsAttention = (totals.warn ?? 0) + (totals.bad ?? 0);
  const headline = !totals.devices ? 'Add your first device' : needsAttention > 0 ? `${needsAttention} device${needsAttention === 1 ? ' needs' : 's need'} attention` : 'Everything looks fine';
  const label = { good: 'All good', warn: 'Worth a look', bad: 'Needs help now' };

  const statusClass = (status) => {
    if (status === 'good') return 'home-good';
    if (status === 'warn') return 'home-warn';
    return 'home-bad';
  };

  const handlePersonChange = (e, deviceId) => {
    setEditPerson(prev => ({ ...prev, [deviceId]: e.target.value }));
  };

  const savePerson = async (deviceId) => {
    const person = editPerson[deviceId];
    if (person === undefined) return;
    try {
      await api(`/v1/home/devices/${deviceId}/person`, { method: 'PUT', body: JSON.stringify({ person }) });
      setSummary(await api('/v1/home/summary'));
      setEditPerson(prev => { const next = { ...prev }; delete next[deviceId]; return next; });
    } catch (e) {
      setError(e instanceof Error ? e : new Error(String(e)));
    }
  };

  // A fresh one-time command; only offered while the computer has no agent, so nothing connected is cut off.
  const showInstall = async (id, name, os) => {
    try {
      const made = await api(`/v1/devices/${id}/rotate-secret`, { method: 'POST', body: '{}' });
      setInstall({ id, hostname: name, os, device_secret: made.device_secret });
      setSummary(await api('/v1/home/summary'));
    } catch (e) {
      setError(e instanceof Error ? e : new Error(String(e)));
    }
  };

  const handleAddSubmit = async (e) => {
    e.preventDefault();
    try {
      const created = await api('/v1/home/devices', { method: 'POST', body: JSON.stringify({ name: addName, os: addOs, person: addPerson }) });
      await showInstall(created.id, addName, addOs);
      onChanged?.();
      setAddName('');
      setAddOs('Windows');
      setAddPerson('');
    } catch (e) {
      setError(e instanceof Error ? e : new Error(String(e)));
    }
  };

  return (
    <div className="ops-page">
      {error && <div role="alert">{error.message}</div>}
      <h1>{headline}</h1>

      <div className="card">
        <div className="ops-section">
          <h2 className="ops-section-title">People</h2>
          <div className="home-grid">
            {people.map(person => (
              <div key={person.name} className={`card home-person ${statusClass(person.status)}`}>
                <h3>{person.name}</h3>
                <p className={`ops-muted ${statusClass(person.status)}`}>{label[person.status]}</p>
                {person.devices && person.devices.length > 0 ? (
                  person.devices.map(device => (
                    <div key={device.id} className="card">
                      <p>{device.name}</p>
                      <p className={`ops-muted ${statusClass(device.status)}`}>{label[device.status]}</p>
                      {device.reasons && device.reasons.length > 0 && (
                        <ul>
                          {device.reasons.map((r, i) => <li key={i}>{r}</li>)}
                        </ul>
                      )}
                      {canWrite && !device.installed && (
                        <button type="button" className="ops-button" onClick={() => showInstall(device.id, device.name, device.os)}>Install ProofOS on {device.name}</button>
                      )}
                      {canWrite ? (
                        <div className="inline-fields">
                          <input
                            type="text"
                            value={editPerson[device.id] ?? ''}
                            onChange={e => handlePersonChange(e, device.id)}
                            placeholder="who uses it"
                          />
                          <button className="ops-button primary" onClick={() => savePerson(device.id)}>Save</button>
                        </div>
                      ) : null}
                    </div>
                  ))
                ) : (
                  <p className="ops-muted">No devices</p>
                )}
              </div>
            ))}
          </div>
        </div>
      </div>

      {install && (
        <div className="card">
          <div className="ops-section" role="region" aria-label="Install ProofOS">
            <h2 className="ops-section-title">Install ProofOS on {install.hostname}</h2>
            <ol>
              <li>Windows: press Download setup file, move it to {install.hostname} and double-click it. If Windows warns you, choose More info, then Run anyway.</li>
              <li>Mac or Linux: copy the command, then paste it into Terminal on {install.hostname}.</li>
              <li>Say yes when it asks for administrator rights.</li>
            </ol>
            <AgentInstall key={install.device_secret} apiBase={apiBase} device={install} />
            <button type="button" className="ops-link" onClick={async () => { setInstall(null); setSummary(await api('/v1/home/summary')); onChanged?.(); }}>Done</button>
          </div>
        </div>
      )}

      <div className="card">
        <div className="ops-section">
          <h2 className="ops-section-title">This week</h2>
          <ul>
            <li>{digest.updates_waiting} update{digest.updates_waiting === 1 ? '' : 's'} waiting, {digest.updates_installed} installed so far</li>
            <li>{digest.threats_noticed} possible threat{digest.threats_noticed === 1 ? '' : 's'} noticed in the last {digest.days} days</li>
            <li>{digest.backups_ok} backup{digest.backups_ok === 1 ? '' : 's'} worked and {digest.backups_failed} failed in the last {digest.days} days</li>
            <li>{digest.alerts_open} alert{digest.alerts_open === 1 ? '' : 's'} still open</li>
          </ul>
        </div>
      </div>

      {discovered && discovered.hosts && discovered.hosts.length > 0 && (
        <div className="card">
          <div className="ops-section">
            <h2 className="ops-section-title">Other things on your Wi-Fi</h2>
            <p className="ops-muted">Found by a network scan from one of your computers, and not looked after by ProofOS.</p>
            <ul>
              {discovered.hosts.map((h, i) => <li key={i}>{h.hostname || h.ip} ({h.ip})</li>)}
            </ul>
          </div>
        </div>
      )}

      <div className="card">
        <div className="ops-section">
          <h2 className="ops-section-title">Add a device</h2>
          <form onSubmit={handleAddSubmit} className="inline-fields">
            <input type="text" value={addName} onChange={e => setAddName(e.target.value)} placeholder="Computer name, e.g. Mum-Laptop" required />
            <select value={addOs} onChange={e => setAddOs(e.target.value)}>
              <option value="Windows">Windows</option>
              <option value="macOS">macOS</option>
              <option value="Linux">Linux</option>
            </select>
            <input type="text" value={addPerson} onChange={e => setAddPerson(e.target.value)} placeholder="Who uses it (Mum, Dad, Sam)" />
            <button type="submit" className="ops-button primary">Add</button>
          </form>
          <p className="ops-muted">Phones and tablets cannot run the agent.</p>
        </div>
      </div>

      <p className="ops-muted">ProofOS checks health and security only. It never reads messages, photos or browsing history.</p>
    </div>
  );
}
