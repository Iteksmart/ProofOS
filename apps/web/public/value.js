// Value calculator logic (external so the site's script policy allows it).
// Each line: group, name, what it does, kind, and a function of the inputs returning [annual value, working text, hours saved].
const money = (n) => "$" + Math.round(n).toLocaleString("en-US");
const hrs = (n) => Math.round(n).toLocaleString("en-US");
const LINES = [
  ["Run the fleet", "Agent, remote commands and scripts", "One signed agent per endpoint; run a command or script on one or hundreds of machines at once instead of logging into each.", "time",
    (i) => { const h = i.endpoints * 0.25 * 12; return [h * i.techcost, `${i.endpoints} endpoints × 15 min/month × 12 × ${money(i.techcost)}/h`, h]; }],
  ["Run the fleet", "Patching with staged rollouts", "Finds missing updates on Windows, macOS and Linux and installs them in rings (pilot first), pausing automatically if failures rise.", "time",
    (i) => { const h = i.endpoints * (10 / 60) * 12; return [h * i.techcost, `${i.endpoints} endpoints × 10 min/month manual patching avoided × 12`, h]; }],
  ["Run the fleet", "Bad updates stopped at the pilot ring", "A faulty update hits a handful of pilot machines instead of every machine.", "risk",
    (i) => [0.5 * 4 * i.downtime * 0.75, `50% chance of a bad update/year × 4 h outage × ${money(i.downtime)}/h × 75% contained`, 0]],
  ["Run the fleet", "App catalogue", "Install, update and remove 38 common business apps (browsers, Zoom, Teams, Adobe Reader, 7-Zip…) across the fleet and see who is out of date.", "time",
    (i) => { const h = (i.endpoints / 25) * 12 * 0.33; return [h * i.techcost, `1 app request per 25 endpoints/month × 20 min saved × 12`, h]; }],
  ["Run the fleet", "Network discovery", "Sweeps a subnet to find unmanaged printers, PCs and devices so nothing is forgotten.", "time",
    (i) => { const h = 12 * 2; return [h * i.techcost, `2 h/month of manual inventory work avoided × 12`, h]; }],
  ["Stay ahead of problems", "Monitoring and alerts", "Ping, port, web, SNMP and service checks, from the server or inside a client's network, with one alert per problem that closes itself on recovery.", "risk",
    (i) => [6 * i.downtime * 0.3, `6 h of outages/year × ${money(i.downtime)}/h × 30% shorter because they are caught sooner`, 0]],
  ["Stay ahead of problems", "Alert noise reduction", "Repeated failures update one alert instead of paging again; maintenance windows hold alerts during planned work.", "time",
    (i) => { const h = i.techs * 2 * 12; return [h * i.techcost, `${i.techs} techs × 2 h/month triaging duplicate alerts × 12`, h]; }],
  ["Stay ahead of problems", "Logs, metrics, traces and dashboards", "Collects application logs, metrics and traces through OpenTelemetry, searchable in one place, with custom dashboards.", "tools",
    (i) => [i.servers * 15 * 12, `${i.servers} servers × ~$15/host/month for a separate monitoring product`, 0]],
  ["Fix things faster", "Remote terminal and desktop", "Open a recorded command line or the screen of any endpoint from the browser, approved by a second person.", "time",
    (i) => { const h = i.techs * 8 * 12 * 0.5; return [h * i.techcost, `${i.techs} techs × 8 remote sessions/month × 30 min saved vs. visiting or screen-share setup × 12`, h]; }],
  ["Fix things faster", "Event logs and services viewer", "Read an endpoint's errors and services without connecting to it.", "time",
    (i) => { const h = i.techs * 3 * 12 * 0.25; return [h * i.techcost, `${i.techs} techs × 3 lookups/month × 15 min saved × 12`, h]; }],
  ["Fix things faster", "AI ticket assistant", "Summarises a ticket with the endpoint's alerts, patches and knowledge-base articles and drafts a reply for the technician to edit.", "time",
    (i) => { const h = (i.endpoints * 0.4) * 12 * (5 / 60); return [h * i.techcost, `${Math.round(i.endpoints * 0.4)} tickets/month × 5 min saved each × 12`, h]; }],
  ["Run the service desk", "Tickets with response targets", "Every request with an owner, endpoint, customer and SLA; customer replies and internal notes kept apart.", "tools",
    (i) => [i.techs * 50 * 12, `${i.techs} techs × ~$50/month for a separate help-desk product`, 0]],
  ["Run the service desk", "Time tracking and signed invoices", "Billable time goes onto monthly invoices, so less of it is forgotten. Export files for QuickBooks and Xero.", "time",
    (i) => { const leaked = i.techs * 1500 * 0.03; return [i.billrate > 0 ? leaked * i.billrate : 0, `${i.techs} techs × 1,500 billable h/year × 3% previously unbilled × ${money(i.billrate)}/h`, 0]; }],
  ["Run the service desk", "Customer portal", "Clients see their tickets and invoices and reply themselves, so fewer \"any update?\" calls.", "time",
    (i) => { const h = (i.endpoints * 0.4) * 12 * 0.2 * (6 / 60); return [h * i.techcost, `20% of tickets × 6 min status call avoided × 12`, h]; }],
  ["Run the service desk", "Change management", "Changes are planned, approved by someone else, done inside a window, with a rollback plan; conflicts are flagged.", "risk",
    (i) => [2 * 3 * i.downtime * 0.4, `2 failed changes/year × 3 h impact × ${money(i.downtime)}/h × 40% prevented`, 0]],
  ["Stay secure", "Privileged access and vault", "Time-limited access approved by a second person; credentials stored once and every reveal recorded.", "risk",
    (i) => [0.05 * 120000 * 0.25, `5% yearly chance of a credential-led incident × $120,000 impact × 25% reduction`, 0]],
  ["Stay secure", "Device posture and vulnerabilities", "Checks encryption, firewall and antivirus on every endpoint and matches installed software against known vulnerabilities.", "risk",
    (i) => [0.04 * 120000 * 0.2 * Math.min(1, i.endpoints / 250), `4% yearly breach chance × $120,000 × 20% reduction (scaled to fleet size)`, 0]],
  ["Prove it", "Signed, tamper-evident record of every action", "Who did what, when and who approved it. Answers audits, client disputes and insurance questions with evidence.", "time",
    (i) => { const h = 60; return [h * i.techcost, `60 h/year of audit and evidence gathering avoided`, h]; }],
  ["Prove it", "Compliance reports and audits", "Scored security, compliance and governance audits with a shareable report.", "tools",
    (i) => [1200, `Replaces a basic compliance-reporting tool (~$100/month)`, 0]],
];

// Lowest per-endpoint price whose plan includes the line; anything not listed is in Essentials.
const NEEDS = {
  "Bad updates stopped at the pilot ring": 5,
  "Logs, metrics, traces and dashboards": 7.5,
  "Remote terminal and desktop": 5,
  "Time tracking and signed invoices": 5,
  "Customer portal": 5,
  "Change management": 5,
  "Privileged access and vault": 5,
  "Device posture and vulnerabilities": 5,
  "AI ticket assistant": 5,
  "Compliance reports and audits": 5,
};
const $ = (id) => document.getElementById(id);
function inputs() {
  const n = (id) => Math.max(0, Number($(id).value) || 0);
  return { endpoints: Math.max(1, n("endpoints")), servers: n("servers"), techs: Math.max(1, n("techs")), techcost: n("techcost"),
           billrate: n("billrate"), downtime: n("downtime"), price: n("price"), risk: $("includeRisk").checked };
}
function render() {
  const i = inputs();
  const rows = LINES.filter(([, name]) => (NEEDS[name] || 0) <= i.price).map(([group, name, what, kind, fn]) => { const [value, how, hours] = fn(i); return { group, name, what, kind, value: kind === "risk" && !i.risk ? 0 : value, how, hours }; });
  const max = Math.max(...rows.map((r) => r.value), 1);
  let html = "", group = "";
  for (const r of rows) {
    if (r.group !== group) { group = r.group; html += `<tr class="group"><td colspan="2">${group}</td></tr>`; }
    html += `<tr><td><span class="what">${r.name}</span><span class="kind ${r.kind === "risk" ? "risk" : ""}">${r.kind}</span><span class="how">${r.what}</span><span class="calc">${r.how}</span>`
      + `<div class="bar" aria-hidden="true"><i style="width:${(r.value / max) * 100}%"></i></div></td>`
      + `<td class="v">${r.kind === "risk" && !i.risk ? "excluded" : money(r.value)}</td></tr>`;
  }
  $("rows").innerHTML = html;
  const total = rows.reduce((s, r) => s + r.value, 0);
  // Paid plans have a $99 monthly minimum (see Pricing); the free Community tier has none.
  const MONTHLY_MINIMUM = 99;
  const discount = i.endpoints >= 10000 ? 0.3 : i.endpoints >= 2000 ? 0.2 : i.endpoints >= 500 ? 0.1 : 0;
  const monthly = i.endpoints * i.price * (1 - discount);
  const minApplies = i.price > 0 && monthly < MONTHLY_MINIMUM;
  const cost = (minApplies ? MONTHLY_MINIMUM : monthly) * 12;
  const hours = rows.reduce((s, r) => s + r.hours, 0);
  $("t-value").textContent = money(total);
  $("t-cost").textContent = money(cost);
  $("t-cost-sub").textContent = minApplies
    ? `$99 monthly minimum × 12 (${i.endpoints} endpoints × $${i.price.toFixed(2)} would be $${monthly.toFixed(2)} a month)`
    : `${i.endpoints} endpoints × $${i.price.toFixed(2)} × 12${discount ? `, less ${discount * 100}% volume discount` : ""}`;
  $("t-cost-year").textContent = `Paid yearly: ${money((cost / 12) * 10)} (two months free)`;
  $("t-value-sub").textContent = i.risk ? "Time saved, tools replaced, outages and incidents avoided" : "Time saved and tools replaced";
  $("t-roi").textContent = cost > 0 ? `${(total / cost).toFixed(1)}×` : "—";
  $("t-hours").textContent = hrs(hours);
  $("t-hours-sub").textContent = `About ${Math.round(hours / Math.max(1, i.techs) / 47)} h per technician per week`;
  try { localStorage.setItem("proofos-value", JSON.stringify(i)); } catch (e) { /* storage unavailable */ }
}
try {
  const saved = JSON.parse(localStorage.getItem("proofos-value") || "null");
  if (saved) for (const k of ["endpoints", "servers", "techs", "techcost", "billrate", "downtime", "price"]) if (saved[k] != null && (k !== "price" || [3, 5, 7.5].includes(saved[k]))) $(k).value = saved[k];
  if (saved) $("includeRisk").checked = saved.risk === true;
} catch (e) { /* storage unavailable */ }
$("assumptions").addEventListener("input", render);
$("assumptions").addEventListener("submit", (e) => e.preventDefault());
render();
