import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8018";

async function workspace(page, request) {
  const response = await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `Pass 10 ${Date.now()}` } });
  expect(response.ok()).toBeTruthy();
  const session = await response.json();
  await page.addInitScript(({ access_token, org }) => {
    localStorage.setItem("proofos_token", access_token);
    localStorage.setItem("proofos_org", String(org.id));
    localStorage.setItem("proofos_orgname", org.name);
    localStorage.setItem("proofos_nav_all", "1");
  }, session);
  return { orgId: session.org.id, headers: { Authorization: `Bearer ${session.access_token}` } };
}

const nav = (page, name) => page.getByRole("complementary", { name: "Main navigation" }).getByRole("button", { name, exact: true });

test("devices show loading, empty, failure and recovery with an honest Last seen value", async ({ page, request }) => {
  const { orgId, headers } = await workspace(page, request);
  const recorded = await request.post(`${API}/v1/devices`, { headers, data: { org_id: orgId, hostname: "Last-seen pilot" } });
  expect(recorded.ok()).toBeTruthy();
  const device = await recorded.json();
  const heartbeat = await request.post(`${API}/v1/devices/${device.id}/heartbeat`, { headers: { "X-Agent-Token": device.device_secret }, data: { agent_version: "2.13.0" } });
  expect(heartbeat.ok()).toBeTruthy();
  expect((await request.post(`${API}/v1/devices`, { headers, data: { org_id: orgId, hostname: "Never-seen pilot" } })).ok()).toBeTruthy();

  let showDevices;
  const delay = new Promise((resolve) => { showDevices = resolve; });
  let mode = "pending";
  await page.route(/\/v1\/devices\?org_id=/, async (route) => {
    if (mode === "pending") {
      await delay;
      return route.fulfill({ json: [] });
    }
    if (mode === "failure") return route.fulfill({ status: 503, body: "" });
    return route.continue();
  });
  await page.goto("/");
  const metrics = page.getByRole("region", { name: "Workspace metrics" });
  await expect(metrics).toHaveAttribute("aria-busy", "true");
  await expect(metrics.getByText("0", { exact: true })).toHaveCount(0);
  await nav(page, "Devices").click();
  await expect(page.getByText("Loading devices…", { exact: true })).toBeVisible();
  await expect(page.getByText(/0 of 0 endpoints|Bring your first endpoint into focus/)).toHaveCount(0);
  showDevices();
  await expect(page.getByText("Bring your first endpoint into focus")).toBeVisible();
  await expect(page.getByText("Loading workspace…", { exact: true })).toHaveCount(0);

  mode = "failure";
  await page.getByTitle("Reload workspace data").click();
  await expect(page.getByRole("alert").filter({ hasText: "Could not load devices" })).toBeVisible();
  await expect(page.getByText("Bring your first endpoint into focus")).toHaveCount(0);
  // The page also refreshes by itself, and then the button is rightly gone. So get ready to click first, and let the
  // server recover only at the moment of the click.
  const retry = page.getByRole("button", { name: "Retry devices" });
  await retry.hover();
  await page.exposeFunction("serverRecovers", () => { mode = "real"; });
  await retry.evaluate(async (button) => { await window.serverRecovers(); button.click(); });
  await expect(page.getByRole("columnheader", { name: "Last seen" })).toBeVisible();
  const never = page.getByRole("row").filter({ hasText: "Never-seen pilot" });
  await expect(never.getByText("Never seen", { exact: true })).toBeVisible();
  const row = page.getByRole("row").filter({ hasText: "Last-seen pilot" });
  const seen = await row.locator("time").getAttribute("datetime");
  expect(seen).toBeTruthy();
  await row.getByRole("button", { name: /Last-seen pilot/ }).click();
  const detail = page.getByRole("region", { name: "Device · Last-seen pilot" });
  await expect(detail.locator(`time[datetime="${seen}"]`).first()).toBeVisible();
});

test("first click acknowledges an alert before a slow workspace refresh finishes", async ({ page, request }) => {
  const { orgId, headers } = await workspace(page, request);
  const registered = await request.post(`${API}/v1/devices`, { headers, data: { org_id: orgId, hostname: "Ack pilot" } });
  expect(registered.ok()).toBeTruthy();
  const device = await registered.json();
  const recorded = await request.post(`${API}/v1/monitor`, { headers, data: { org_id: orgId, device_id: device.id, kind: "ping", target: "Ack regression fixture", status: "critical" } });
  expect(recorded.ok()).toBeTruthy();
  const alerts = await (await request.get(`${API}/v1/monitor/alerts?org_id=${orgId}`, { headers })).json();
  const id = alerts.find((alert) => alert.message.includes("Ack regression fixture")).id;

  await page.goto("/");
  await nav(page, "Alerts").click();
  const row = page.getByRole("row").filter({ hasText: "Ack regression fixture" });
  await expect(row).toBeVisible();
  let finishRefresh;
  const delay = new Promise((resolve) => { finishRefresh = resolve; });
  await page.route(/\/v1\/tickets\?org_id=/, async (route) => { await delay; await route.continue(); });
  try {
    await row.getByRole("button", { name: "Acknowledge" }).click();
    await expect(row).toHaveCount(0);
    await expect(page.getByText(`Alert #${id} acknowledged.`, { exact: true })).toBeVisible();
  } finally { finishRefresh(); }

  const confirmed = await (await request.get(`${API}/v1/monitor/alerts?org_id=${orgId}`, { headers })).json();
  expect(confirmed.find((alert) => alert.id === id).acked).toBe(true);
});

test("ticket form can cancel without a write and saves the customer, owner and category", async ({ page, request }) => {
  const { orgId, headers } = await workspace(page, request);
  const owner = "pass10-owner@e2e-test.dev";
  const person = await request.post(`${API}/v1/auth/users`, { headers, data: { org_id: orgId, email: owner, password: "isolated test password", role: "engineer" } });
  expect(person.ok()).toBeTruthy();
  const customer = await request.post(`${API}/v1/customers`, { headers, data: { name: "Pass 10 Customer" } });
  expect(customer.ok()).toBeTruthy();
  const endpoint = await request.post(`${API}/v1/devices`, { headers, data: { org_id: orgId, hostname: "Linked ticket pilot" } });
  expect(endpoint.ok()).toBeTruthy();
  const endpointId = (await endpoint.json()).id;

  await page.goto("/");
  await nav(page, "Tickets").click();
  const form = page.getByRole("form", { name: "New ticket" });
  await expect(form.getByText("Within 24 hours")).toBeVisible();
  await form.getByLabel("Title").fill("Unsaved draft");
  await form.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(form).toHaveCount(0);
  expect(await (await request.get(`${API}/v1/tickets?org_id=${orgId}`, { headers })).json()).toEqual([]);

  await page.getByRole("button", { name: "New ticket", exact: true }).click();
  await expect(form.getByLabel("Title")).toHaveValue("");
  await form.getByLabel("Title").fill("Network uplink problem");
  await form.getByLabel("Priority").selectOption("urgent");
  await form.getByLabel("Ticket customer").selectOption({ label: "Pass 10 Customer" });
  await form.getByLabel("Owner").selectOption(owner);
  await form.getByLabel("Category").selectOption("network");
  await expect(form.getByText("Within 1 hour")).toBeVisible();
  await form.getByRole("button", { name: "Create ticket", exact: true }).click();
  await page.getByRole("button", { name: "Network uplink problem", exact: true }).click();
  const detail = page.getByRole("region", { name: /^Ticket \d+$/ });
  await expect(detail.getByLabel("Owner")).toHaveValue(owner);
  await expect(detail.getByLabel("Category")).toHaveValue("network");
  await expect(detail.getByLabel("Customer").locator("option:checked")).toHaveText("Pass 10 Customer");

  await nav(page, "Devices").click();
  await page.getByRole("button", { name: /Linked ticket pilot Endpoint/ }).click();
  await page.getByRole("button", { name: "Create linked incident ticket" }).click();
  await expect(form.getByLabel("Title")).toHaveValue("Linked ticket pilot: ");
  await expect(form.getByLabel("Linked device")).toHaveValue(String(endpointId));
  await form.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(form).toHaveCount(0);
  expect(await (await request.get(`${API}/v1/tickets?org_id=${orgId}`, { headers })).json()).toHaveLength(1);
});
