import { test, expect } from "@playwright/test";

const API = "http://127.0.0.1:8018";

test("monitors, maintenance windows, posture and the change workflow work in the UI", async ({ page, request }) => {
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("dialog", (dialog) => dialog.accept());
  const confirmButton = page.locator("dialog.confirm-dialog").getByRole("button", { name: "Confirm", exact: true });
  await page.addLocatorHandler(confirmButton, () => confirmButton.click());
  const auth = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `Controls QA ${Date.now()}` } })).json();
  const headers = { Authorization: `Bearer ${auth.access_token}` };
  const dev = await (await request.post(`${API}/v1/devices`, { headers, data: { org_id: auth.org.id, hostname: "CTRL-SRV-01", os: "Windows Server 2022", ip: "127.0.0.1" } })).json();
  await request.post(`${API}/v1/devices/${dev.id}/inventory`, { headers: { "X-Agent-Token": dev.device_secret },
    data: { software: [], software_status: "complete", posture: { disk_encryption: "off", firewall: "on", antivirus: "on" } } });

  await page.goto("/");
  await page.evaluate((a) => { localStorage.setItem("proofos_token", a.access_token); localStorage.setItem("proofos_org", String(a.org.id)); localStorage.setItem("proofos_orgname", a.org.name); localStorage.setItem("proofos_nav_all", "1"); }, auth);
  await page.reload();
  await page.setViewportSize({ width: 1440, height: 1000 });
  const nav = (name) => page.getByRole("button", { name, exact: true }).filter({ visible: true }).first().click();

  // Monitors: a real ping to localhost.
  await nav("Monitor");
  const monitors = page.getByRole("region", { name: "Monitors" });
  await monitors.getByLabel("Name").fill("Loopback ping");
  await monitors.getByLabel("Host").fill("127.0.0.1");
  await monitors.getByRole("button", { name: "Add monitor" }).click();
  const row = monitors.getByRole("row").filter({ hasText: "Loopback ping" });
  await row.getByRole("button", { name: "Run now" }).click();
  await expect(row).toContainText("ok");
  await monitors.getByLabel("Reason").fill("Planned firmware upgrade");
  await monitors.getByLabel("Alerts to hold").selectOption({ label: "Grafana and Alertmanager" });
  await monitors.getByRole("button", { name: "Start maintenance window" }).click();
  await expect(monitors.getByText("Planned firmware upgrade")).toBeVisible();
  await expect(monitors.getByText(/All endpoints · Grafana and Alertmanager/)).toBeVisible();

  // An outside alert during the window waits on the list, and is raised after the window ends.
  const hook = await (await request.post(`${API}/v1/integrations/connections?org_id=${auth.org.id}`, { headers, data: { name: "Grafana QA", provider: "grafana" } })).json();
  const sent = await request.post(`${API}/v1/integrations/webhooks/${hook.id}`, { headers: { "X-Integration-Token": hook.token },
    data: { alerts: [{ status: "firing", labels: { alertname: "Queue stuck", severity: "critical" }, annotations: {} }] } });
  expect(sent.status()).toBe(202);
  await nav("Overview");
  await nav("Monitor");
  await expect(monitors.getByRole("list", { name: "Alerts waiting" })).toContainText("Queue stuck");
  await monitors.getByRole("button", { name: "End now" }).click();
  await expect(monitors.getByRole("list", { name: "Alerts waiting" })).toHaveCount(0, { timeout: 60000 });
  const raised = await (await request.get(`${API}/v1/monitor/alerts?org_id=${auth.org.id}`, { headers })).json();
  expect(raised.filter((a) => a.message.includes("Queue stuck"))).toHaveLength(1);

  // Posture: the endpoint without disk encryption is non-compliant.
  await nav("Posture");
  await expect(page.getByRole("heading", { name: "Which endpoints are safe to trust?" })).toBeVisible();
  const postureRow = page.getByRole("row").filter({ hasText: "CTRL-SRV-01" });
  await expect(postureRow).toContainText("non-compliant");
  await expect(postureRow).toContainText("Disk encryption");

  // Changes: create, submit; the requester cannot approve their own change.
  await nav("Changes");
  await page.getByLabel("Title", { exact: true }).fill("Patch CTRL-SRV-01");
  await page.getByLabel("Rollback plan").fill("Uninstall the update");
  await page.getByRole("button", { name: "Create change" }).click();
  const change = page.getByRole("row").filter({ hasText: "Patch CTRL-SRV-01" });
  await change.getByRole("button", { name: "Submit" }).click();
  await expect(change).toContainText("submitted");
  await expect(change).toContainText("Waiting for another approver");
  await expect(change.getByRole("button", { name: "Approve" })).toHaveCount(0);

  // Dashboards: create one and add a fleet panel.
  await nav("Dashboards");
  await page.getByLabel("New dashboard name").fill("NOC wall");
  await page.getByRole("button", { name: "Create dashboard" }).click();
  await expect(page.getByRole("button", { name: "NOC wall" })).toBeVisible();
  const add = page.getByRole("form", { name: "Add panel" });
  await add.getByLabel("Title").fill("Endpoints online");
  await add.getByRole("button", { name: "Add panel" }).click();
  await expect(page.locator(".dash-panel", { hasText: "Endpoints online" }).locator(".dash-number")).toHaveText(/\d+/);
  expect(errors).toEqual([]);
});
