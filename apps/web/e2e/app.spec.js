import { test, expect } from "@playwright/test";

async function bootstrap(page, org = "E2E Org") {
  await page.goto("/");
  const unique = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  // The signup form lives in a collapsed <details> panel on the sign-in page.
  await page.locator("summary", { hasText: "New to ProofOS?" }).click();
  await page.getByLabel("Workspace name").fill(`${org} ${unique}`);
  await page.getByLabel("Administrator email").fill(`admin-${unique}@e2e-test.dev`);
  await page.getByLabel("Administrator password").fill("At least 12 characters!");
  await page.getByRole("button", { name: "Create workspace and sign in" }).click();
  // Dashboard loads after the explicit first-run workspace setup.
  await expect(page.getByText("Device health")).toBeVisible({ timeout: 25000 });
}

test("bootstrap and render the one-pane dashboard", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "ProofOS" }).first()).toBeVisible();
  await bootstrap(page);
  await expect(page.getByText("Device health")).toBeVisible();
  await expect(page.getByText("Quick actions")).toBeVisible();
  await expect(page.getByRole("button", { name: "Run audit" }).first()).toBeVisible();
});

test("create a device and a ticket", async ({ page }) => {
  await bootstrap(page);

  await page.getByRole("button", { name: "Devices", exact: true }).click();
  await page.locator("summary", { hasText: "Register an endpoint" }).click();
  await page.getByPlaceholder("hostname", { exact: true }).fill("e2e-ws-01");
  await page.getByPlaceholder("os", { exact: true }).fill("Linux");
  await page.getByPlaceholder("ip", { exact: true }).fill("10.0.0.11");
  await page.getByRole("button", { name: "Register" }).click();
  await expect(page.getByText("e2e-ws-01").first()).toBeVisible({ timeout: 15000 });

  await page.getByRole("button", { name: "Tickets", exact: true }).click();
  await page.getByPlaceholder("Title e.g. printer offline").fill("E2E: server down");
  await page.getByRole("button", { name: "Create ticket" }).click();
  await expect(page.getByText("E2E: server down")).toBeVisible({ timeout: 15000 });
});

test("navigate every primary view", async ({ page }) => {
  await bootstrap(page);
  const views = [
    "Analytics", "Devices", "Tickets", "Monitor", "Scripts", "Automations",
    "Proof", "AI Copilot", "Admin", "CMDB", "Knowledge", "Vault", "Changes",
    "Time", "VMs", "Patches", "Workspaces", "iTechSmart", "Audit", "Onboarding", "Consulting",
  ];
  for (const v of views) {
    await page.getByRole("button", { name: v, exact: true }).click();
    await expect(page.locator("main")).toBeVisible();
    await page.waitForTimeout(250);
  }
});

test("a failed workspace request or receipt chain leaves other data available", async ({ page, request }) => {
  const api = "http://127.0.0.1:8018";
  const auth = await (await request.post(`${api}/v1/auth/bootstrap`, { data: { name: `Partial outage ${Date.now()}` } })).json();
  const headers = { Authorization: `Bearer ${auth.access_token}` };
  const registered = await request.post(`${api}/v1/devices`, { headers, data: { org_id: auth.org.id, hostname: "OUTAGE-PILOT", os: "Ubuntu 24.04" } });
  expect(registered.ok()).toBeTruthy();

  await page.goto("/");
  await page.evaluate((session) => {
    localStorage.setItem("proofos_token", session.access_token);
    localStorage.setItem("proofos_org", String(session.org.id));
    localStorage.setItem("proofos_orgname", session.org.name);
    localStorage.setItem("proofos_nav_all", "1");
  }, auth);
  await page.route("**/v1/tickets?*", (route) => route.fulfill({ status: 502, contentType: "text/html", body: "<!DOCTYPE html><h1>502 Bad Gateway</h1>" }));
  await page.route("**/v1/itechsmart/status", (route) => route.fulfill({ json: { mcp: { ok: true, body: { service: "MCP test service" } } } }));
  await page.route("**/v1/itechsmart/tools", (route) => route.fulfill({ json: { count: 1, tools: ["query_uaio_status"] } }));
  await page.route("**/v1/itechsmart/chain", (route) => route.fulfill({ status: 502, body: "" }));
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.reload();
  const warning = page.getByText(/Could not refresh Tickets/);
  await expect(warning).toBeVisible();
  const sidebar = page.locator("aside[aria-label='Main navigation']");
  await sidebar.getByRole("button", { name: "Devices", exact: true }).click();
  await expect(page.getByRole("row").filter({ hasText: "OUTAGE-PILOT" })).toBeVisible();
  await expect(warning).toHaveCount(0);
  await sidebar.getByRole("button", { name: "iTechSmart", exact: true }).click();
  await expect(page.getByText("MCP test service", { exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "MCP tools (1)" })).toBeVisible();
  await expect(page.getByText("The ProofLink Plus receipt chain is unavailable.", { exact: true })).toBeVisible();
});

test("the left navigation collapses to icons, stays usable and is remembered", async ({ page }) => {
  await bootstrap(page);
  await page.setViewportSize({ width: 1440, height: 1000 });
  const sidebar = page.locator("aside[aria-label='Main navigation']");
  const wide = (await sidebar.boundingBox()).width;
  await sidebar.getByRole("button", { name: "Collapse navigation" }).click();
  await expect.poll(async () => (await sidebar.boundingBox()).width).toBeLessThan(wide / 2); // width animates
  const narrow = (await sidebar.boundingBox()).width;
  await expect(sidebar.getByRole("button", { name: "Expand navigation" })).toHaveAttribute("aria-expanded", "false");
  await sidebar.getByRole("button", { name: "Devices", exact: true }).click(); // still reachable by its accessible name
  await expect(page.locator("main")).toBeVisible();
  await page.reload();
  await expect(sidebar.getByRole("button", { name: "Expand navigation" })).toBeVisible(); // remembered
  await sidebar.getByRole("button", { name: "Expand navigation" }).click();
  await expect.poll(async () => (await sidebar.boundingBox()).width).toBeGreaterThan(narrow * 2);
});
