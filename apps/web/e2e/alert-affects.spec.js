import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8018";

// The page may still be refreshing when a test ends; an answer cut off then is not a failure.
test.afterEach(({ page }) => page.unrouteAll({ behavior: "ignoreErrors" }));

test("an alert says which services it takes down", async ({ page, request }) => {
  const auth = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `Alert QA ${Date.now()}` } })).json();
  const headers = { Authorization: `Bearer ${auth.access_token}` };
  const pc = await (await request.post(`${API}/v1/devices`, { headers, data: { org_id: auth.org.id, hostname: "FILES-01", os: "Windows Server 2022" } })).json();
  const text = "Affects QuickBooks (6 people), File share at Harbor Dental";
  await page.route(/\/v1\/monitor\/alerts\?/, async (route) => {
    const real = await (await route.fetch()).json();
    return route.fulfill({ json: [...real, { id: 9001, org_id: auth.org.id, device_id: pc.id, kind: "threshold_disk", severity: "critical", message: "Disk is 97% full",
      acked: false, occurrences: 1, created_at: new Date().toISOString(), last_seen_at: new Date().toISOString(), escalated_at: null,
      affects: { count: 2, text, services: ["QuickBooks", "File share"] } },
      { id: 9002, org_id: auth.org.id, device_id: pc.id, kind: "monitor.ping", severity: "warning", message: "Ping is slow", acked: false, occurrences: 1,
        created_at: new Date().toISOString(), last_seen_at: new Date().toISOString(), escalated_at: null, affects: null }] });
  });
  await page.addInitScript((a) => {
    localStorage.setItem("proofos_token", a.access_token);
    localStorage.setItem("proofos_org", String(a.org.id));
    localStorage.setItem("proofos_orgname", a.org.name);
    localStorage.setItem("proofos_nav_all", "1");
  }, auth);
  await page.goto("/app/alerts");
  const open = page.getByRole("region", { name: "Open alerts" });
  await expect(open.getByText(text)).toBeVisible();
  await expect(open.getByText("Ping is slow")).toBeVisible();
  await expect(open.getByText(/Affects/)).toHaveCount(1);
  await page.goto("/app?m=alerts");
  await expect(page.getByText(text)).toBeVisible();
});
