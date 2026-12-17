import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8018";

test("related alerts show as one incident with a timeline", async ({ page, request }) => {
  const auth = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `Incident QA ${Date.now()}` } })).json();
  const headers = { Authorization: `Bearer ${auth.access_token}` };
  const incident = { id: 7001, title: "Several problems at Harbor Dental", status: "open", severity: "critical", alerts: 15, uncleared: 15,
    assigned_to: null, acked_by: "", acked_at: null, created_at: new Date().toISOString(), resolved_at: null };
  const calls = [];
  await page.route(/\/v1\/incidents/, async (route) => {
    const url = new URL(route.request().url());
    if (route.request().method() === "POST") { calls.push(url.pathname); incident.acked_at = new Date().toISOString(); return route.fulfill({ json: incident }); }
    if (url.pathname.endsWith("/7001")) return route.fulfill({ json: { ...incident, people: [], logs_truncated: false,
      causes: [{ confidence: "Likely", title: "FRONT-SWITCH", why: "It stopped responding 2 minutes before the first alert." }],
      load: [{ hostname: "FRONT-DESK", cpu: 97, mem: 61, disk: 99, samples: 4 }],
      events: [{ at: incident.created_at, type: "alert", text: "FRONT-DESK is offline", where: "FRONT-DESK", alert_id: 1, cleared: false },
               { at: incident.created_at, type: "log", text: "spooler write failed", where: "FRONT-DESK" }] } });
    return route.fulfill({ json: [incident] });
  });
  await page.addInitScript((a) => {
    localStorage.setItem("proofos_token", a.access_token);
    localStorage.setItem("proofos_org", String(a.org.id));
    localStorage.setItem("proofos_orgname", a.org.name);
    localStorage.setItem("proofos_nav_all", "1");
  }, auth);
  await page.goto("/app?m=alerts");
  const panel = page.getByRole("region", { name: "Incidents" });
  await expect(panel.getByText("Several problems at Harbor Dental")).toBeVisible();
  await expect(panel.getByText(/15 alerts/)).toBeVisible();
  await panel.getByRole("button", { name: "Open timeline" }).click();
  await expect(panel.getByText(/spooler write failed/)).toBeVisible();
  await expect(panel.getByText(/CPU 97%/)).toBeVisible();
  await expect(panel.getByText("1. FRONT-SWITCH")).toBeVisible();
  await expect(panel.getByText(/Likely · It stopped responding 2 minutes before/)).toBeVisible();
  await panel.getByRole("button", { name: "I'm working on it" }).click();
  await expect.poll(() => calls).toContain("/v1/incidents/7001/ack");

  await page.setViewportSize({ width: 1280, height: 900 });
  await page.goto("/app/alerts");
  await expect(page.getByRole("region", { name: "Incidents" }).getByText("Several problems at Harbor Dental")).toBeVisible();
});
