import { test, expect } from "@playwright/test";

const API = "http://127.0.0.1:8018";

test("free plan counts endpoints and opens the upgrade window at the limit", async ({ page, request }) => {
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  let auditCalls = 0;  // the free plan has no audits, so the dashboard must not ask for them
  page.on("request", (r) => { if (r.url().includes("/v1/audits")) auditCalls += 1; });
  const auth = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `Upgrade QA ${Date.now()}` } })).json();
  const headers = { Authorization: `Bearer ${auth.access_token}` };
  // A platform operator moves this workspace to the free Community plan.
  await request.post(`${API}/v1/auth/users`, { headers, data: { org_id: auth.org.id, email: "plans-operator@e2e-test.dev", password: "a-long-test-password", role: "admin" } });
  const op = await (await request.post(`${API}/v1/auth/login`, { data: { email: "plans-operator@e2e-test.dev", password: "a-long-test-password" } })).json();
  const put = await request.put(`${API}/v1/plans/current`, { headers: { Authorization: `Bearer ${op.access_token}` }, data: { plan: "community", reason: "e2e" } });
  expect(put.ok(), `${put.status()} ${await put.text()}`).toBeTruthy();
  const firstEndpoint = await (await request.post(`${API}/v1/devices`, { headers, data: { org_id: auth.org.id, hostname: "free-0", os: "Windows 11" } })).json();
  for (let i = 1; i < 24; i++) await request.post(`${API}/v1/devices`, { headers, data: { org_id: auth.org.id, hostname: `free-${i}`, os: "Windows 11" } });

  await page.goto("/");
  await page.evaluate((a) => { localStorage.setItem("proofos_token", a.access_token); localStorage.setItem("proofos_org", String(a.org.id)); localStorage.setItem("proofos_orgname", a.org.name); }, auth);
  await page.reload();
  await page.setViewportSize({ width: 1440, height: 1000 });
  await expect(page.getByText("24 of 25 endpoints used")).toBeVisible();
  auditCalls = 0;
  await page.reload();
  await expect(page.getByText("24 of 25 endpoints used")).toBeVisible();
  await page.waitForLoadState("networkidle").catch(() => {});
  expect(auditCalls).toBe(0);

  await page.getByRole("button", { name: "Devices", exact: true }).filter({ visible: true }).first().click();
  await page.locator("summary", { hasText: "Register an endpoint" }).click();
  await page.getByPlaceholder("hostname", { exact: true }).fill("free-24");
  await page.getByRole("button", { name: "Register", exact: true }).click();
  await expect(page.getByText("25 of 25 endpoints used")).toBeVisible();
  await page.getByPlaceholder("hostname", { exact: true }).fill("free-25");  // the form stays open
  await page.getByRole("button", { name: "Register", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Upgrade your plan" });
  await expect(dialog).toBeVisible();
  await expect(dialog).toContainText("covers up to 25 endpoints");
  await expect(dialog).toContainText("You are on Community with 25 endpoints");
  await expect(dialog.getByRole("article", { name: "Upgrade to Professional" })).toContainText("$125");  // 25 x $5
  await dialog.getByRole("article", { name: "Upgrade to Professional" }).getByRole("button", { name: "Request upgrade" }).click();
  await expect(dialog).toContainText("Request recorded");
  await dialog.getByRole("button", { name: "Not now" }).click();
  await expect(dialog).toHaveCount(0);
  const conn = await request.post(`${API}/v1/integrations/connections?org_id=${auth.org.id}`, { headers, data: { name: "Pilot metrics", provider: "metrics" } });
  expect(conn.ok()).toBeTruthy();
  await page.getByRole("button", { name: "Overview", exact: true }).filter({ visible: true }).first().click();
  const showAll = page.getByRole("button", { name: /Show all \d+ steps/ });
  await expect(showAll.or(page.getByRole("button", { name: "Show only the next step" }))).toBeVisible();
  if (await showAll.isVisible()) await showAll.click();
  await expect(page.locator(".setup-steps li.done", { hasText: "Connect alerts and data" })).toBeVisible();
  // The upgrade request above created a real workspace ticket.
  await expect(page.locator(".setup-steps li.done", { hasText: "Create your first ticket" })).toBeVisible();
  await expect(page.getByText("3 of 5 done.", { exact: false })).toBeVisible();
  await page.getByRole("button", { name: "Hide guide", exact: true }).click();
  expect((await request.post(`${API}/v1/devices/${firstEndpoint.id}/heartbeat`, { headers: { "X-Agent-Token": firstEndpoint.device_secret }, data: { agent_version: "2.6.4" } })).ok()).toBeTruthy();
  expect((await request.post(`${API}/v1/monitor/definitions`, { headers, data: { name: "Pilot ping", kind: "ping", host: "127.0.0.1" } })).ok()).toBeTruthy();
  expect((await request.post(`${API}/v1/tickets`, { headers, data: { org_id: auth.org.id, title: "Pilot ticket" } })).ok()).toBeTruthy();
  await page.getByRole("button", { name: "Refresh", exact: true }).first().click();
  await page.getByRole("button", { name: "Onboarding", exact: true }).filter({ visible: true }).first().click();
  const guide = page.getByRole("region", { name: "Setup guide" });
  await expect(guide).toContainText("Workspace setup complete");
  await expect(guide).toContainText("5 of 5 done");
  await expect(guide.getByText("Invite a teammate", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "Init checklist", exact: true })).toHaveCount(0);
  await expect(page.getByText(/client onboarding checklist is available on Professional/)).toBeVisible();
  await page.getByRole("button", { name: "Tickets", exact: true }).filter({ visible: true }).first().click();
  await page.getByRole("button", { name: "New ticket", exact: true }).click();
  const ticketForm = page.getByRole("form", { name: "New ticket" });
  await expect(ticketForm.getByLabel("Ticket customer").locator("option:checked")).toHaveText("Available on Professional");
  await expect(ticketForm.getByLabel("Ticket customer")).toBeDisabled();
  for (const name of ["Time", "Dashboards", "Access", "Audit"]) {
    await page.getByRole("button", { name, exact: true }).filter({ visible: true }).first().click();
    await expect(page.getByRole("region", { name: "Plan required" })).toBeVisible();
    await expect(page.getByRole("region", { name: "Plan required" })).toContainText("This workspace is on Community");
    await expect(page.locator("#workspace-main form")).toHaveCount(0);
  }
  expect(errors).toEqual([]);
});
