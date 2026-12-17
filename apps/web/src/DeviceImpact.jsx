import { useEffect, useState } from "react";

export default function DeviceImpact({ api, deviceIds, title = "If this goes down" }) {
  const key = [...deviceIds].sort((a, b) => a - b).join(",");
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    let current = true;
    setData(null); setError("");
    if (!key) return;
    api(`/v1/topology/device-impact?${key.split(",").map((id) => `device_id=${id}`).join("&")}`)
      .then((r) => { if (current) setData(r); }).catch((e) => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [api, key]);
  if (!key) return null;
  return <section aria-label="Service impact" className="ops-note" style={{ display: "grid", gap: 6, margin: "8px 0" }}>
    <strong>{title}</strong>
    {error ? <span role="alert">Impact could not load: {error}</span> : !data ? <span>Checking the service map…</span> : <>
      <span>{data.summary}</span>
      {data.services.length > 0 && <ul className="contact-list">{data.services.map((s) => <li key={s.id}>
        <strong>{s.name}</strong>
        <small>{[s.people ? `${s.people} ${s.people === 1 ? "person" : "people"}` : "", s.client, s.direct ? `runs on ${s.computer}` : `needs ${s.because.join(", which needs ")}`].filter(Boolean).join(" · ")}</small>
      </li>)}</ul>}
    </>}
  </section>;
}
