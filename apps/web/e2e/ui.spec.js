import { test, expect } from "@playwright/test";

async function bootstrap(page, org = "E2E UI Org") {
  await page.goto("/");
  const unique = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
  // The signup form lives in a collapsed <details> panel on the sign-in page.
  await page.locator("summary", { hasText: "New to ProofOS?" }).click();
  await page.getByLabel("Workspace name").fill(`${org} ${unique}`);
  await page.getByLabel("Administrator email").fill(`admin-${unique}@e2e-test.dev`);
  await page.getByLabel("Administrator password").fill("At least 12 characters!");
  await page.getByRole("button", { name: "Create workspace and sign in" }).click();
  await expect(page.getByText("Device health")).toBeVisible({ timeout: 25000 });
}

async function registerDevice(page, hostname) {
  await page.getByRole("button", { name: "Devices", exact: true }).click();
  await page.locator("summary", { hasText: "Register an endpoint" }).click();
  await page.getByPlaceholder("hostname", { exact: true }).fill(hostname);
  await page.getByPlaceholder("os", { exact: true }).fill("Linux");
  await page.getByPlaceholder("ip", { exact: true }).fill("10.2.2.2");
  await page.getByRole("button", { name: "Register" }).click();
  await expect(page.getByText(hostname).first()).toBeVisible({ timeout: 15000 });
}

function trackErrors(page) {
  const errors = [];
  page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
  page.on("console", (m) => {
    if (m.type() === "error" && !/Failed to load resource/.test(m.text())) {
      errors.push(`console.error: ${m.text()}`);
    }
  });
  return errors;
}

test("bad credentials do not create or enter a workspace", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Email", { exact: true }).fill("wrong@e2e-test.dev");
  await page.getByLabel("Password", { exact: true }).fill("not-the-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toContainText("Email or password is incorrect");
  await expect(page.getByRole("button", { name: "Logout" })).toHaveCount(0);
});

const nav = (name) => page => page.getByRole("button", { name, exact: true }).click();

test("dashboard renders cleanly with no errors", async ({ page }) => {
  const errors = trackErrors(page);
  await page.goto("/");
  await bootstrap(page);
  await expect(page.getByText("Quick actions")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Open alerts", exact: true })).toBeVisible();
  await expect(page.getByText("Proof records")).toBeVisible();
  // Exec/Operations toggle exists and switches
  await page.getByRole("button", { name: "Operations view", exact: true }).click();
  await page.getByRole("button", { name: "Executive view", exact: true }).click();
  expect(errors).toEqual([]);
});

test("devices: register, search, open, run command", async ({ page }) => {
  const errors = trackErrors(page);
  await bootstrap(page);
  await nav("Devices")(page);
  await page.locator("summary", { hasText: "Register an endpoint" }).click();
  await page.getByPlaceholder("hostname", { exact: true }).fill("ui-ws-01");
  await page.getByPlaceholder("os", { exact: true }).fill("Linux");
  await page.getByPlaceholder("ip", { exact: true }).fill("10.1.1.1");
  await page.getByRole("button", { name: "Register" }).click();
  await expect(page.getByText("ui-ws-01").first()).toBeVisible({ timeout: 15000 });
  // close the enrollment panel so the table is the only "ui-ws-01"
  await page.getByRole("button", { name: "Close", exact: true }).first().click();
  // search
  await page.getByPlaceholder("Search hostname…").fill("ui-ws");
  await expect(page.getByText("ui-ws-01").first()).toBeVisible();
  await page.getByPlaceholder("Search hostname…").fill("");
  // open detail + run command
  // Scope to the table: a "Registered ui-ws-01." notice banner also contains the hostname.
  await page.getByRole("button", { name: /^ui-ws-01 Endpoint/ }).click();
  await expect(page.getByText("Device · ui-ws-01")).toBeVisible({ timeout: 10000 });
  await page.getByRole("tab", { name: "Operations", exact: true }).click();
  const consoleBox = page.getByRole("region", { name: "Command console" });
  await consoleBox.getByLabel("Command").fill("echo hi");
  await consoleBox.getByRole("button", { name: "Run" }).click();
  await expect(consoleBox.getByText("waiting for agent")).toBeVisible();
  expect(errors).toEqual([]);
});

test("tickets: resolve a past-due ticket and list it in Vybe", async ({ page }) => {
  const errors = trackErrors(page);
  await bootstrap(page);
  await nav("Tickets")(page);
  await page.getByPlaceholder("Title e.g. printer offline").fill("UI: printer down");
  await page.getByPlaceholder("Details").fill("needs attention");
  const created = page.waitForResponse((r) => new URL(r.url()).pathname === "/v1/tickets" && r.request().method() === "POST" && r.ok());
  await page.getByRole("button", { name: "Create ticket" }).click();
  const ticket = await (await created).json();
  const accessToken = await page.evaluate(() => localStorage.getItem("proofos_token"));
  const update = await page.request.patch(`/v1/tickets/${ticket.id}`, {
    headers: { Authorization: `Bearer ${accessToken}` },
    data: { due_at: new Date(Date.now() - 3600000).toISOString() },
  });
  expect(update.ok()).toBeTruthy();
  await page.reload();
  await nav("Tickets")(page);
  await expect(page.getByRole("button", { name: "Past SLA (1)", exact: true })).toBeVisible();
  await expect(page.getByText("UI: printer down")).toBeVisible({ timeout: 15000 });
  await page.getByText("UI: printer down").first().click();
  await page.getByPlaceholder("Add a comment…").fill("looking into it");
  await page.getByRole("button", { name: "Post", exact: true }).click();
  await expect(page.getByText("looking into it")).toBeVisible({ timeout: 10000 });
  const detail = page.getByRole("region", { name: `Ticket ${ticket.id}` });
  await expect(detail.getByText(/^Breached /)).toBeVisible();
  const status = detail.getByLabel("Status");
  await status.selectOption("in_progress");
  await detail.getByRole("button", { name: "Save status" }).click();
  await expect(status).toHaveValue("in_progress");
  await status.selectOption("resolved");
  await detail.getByRole("button", { name: "Save status" }).click();
  await expect(status).toHaveValue("resolved");
  await expect(page.getByRole("button", { name: "Past SLA (0)", exact: true })).toBeVisible();
  await expect(detail.getByText(/^Breached /)).toHaveCount(0);
  await nav("Vybe assistant")(page);
  await page.getByRole("tab", { name: "Knowledge from tickets" }).click();
  const knowledge = page.getByRole("region", { name: "Knowledge from tickets" });
  const row = knowledge.getByRole("row").filter({ hasText: "UI: printer down" });
  await expect(row.getByRole("button", { name: "Write article" })).toBeVisible();
  await expect(knowledge.getByRole("alert")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("monitor + scripts + automations", async ({ page }) => {
  const errors = trackErrors(page);
  await bootstrap(page);
  await registerDevice(page, "monitor-ws-01");
  await nav("Monitor")(page);
  await page.getByLabel(/^Device/).selectOption({ index: 1 });
  await page.getByPlaceholder("10.0.0.1:443").fill("10.1.1.1:80");
  await page.getByRole("button", { name: "Add check" }).click();
  await expect(page.getByText("10.1.1.1:80")).toBeVisible({ timeout: 10000 });

  await nav("Scripts")(page);
  await page.getByPlaceholder("name e.g. disk-check").fill("ui-script");
  await page.getByPlaceholder("body e.g. echo ok").fill("echo ok");
  await page.getByRole("button", { name: "Create script" }).click();
  await expect(page.getByText("ui-script")).toBeVisible({ timeout: 10000 });

  await nav("Automations")(page);
  await page.getByPlaceholder("name").fill("ui-auto");
  await page.getByRole("button", { name: "Create rule" }).click();
  await expect(page.getByText("ui-auto")).toBeVisible({ timeout: 10000 });
  await page.getByRole("button", { name: "Simulate" }).click();

  // The offline trigger offers only what it can do, and the simulation uses a real endpoint.
  const rule = page.getByRole("form", { name: "New automation rule" });
  await rule.getByLabel(/^Do/).selectOption("raise_ticket_priority");
  await rule.getByLabel(/^When/).selectOption("device.offline");
  await expect(rule.getByLabel(/^Do/)).toHaveValue("notify");
  await expect(rule.getByText("Fires once when an agent has been silent for 10 minutes")).toBeVisible();
  await rule.getByPlaceholder("name").fill("offline-servers");
  await rule.getByLabel(/^Only if/).fill('{"field":"hostname","op":"eq","value":"monitor-ws-01"}');
  await rule.getByRole("button", { name: "Create rule" }).click();
  await expect(page.getByRole("row").filter({ hasText: "offline-servers" })).toContainText("An endpoint goes offline");
  await rule.getByLabel(/^When/).selectOption("device.offline");
  await rule.getByRole("button", { name: "Simulate" }).click();
  await expect(page.getByText(/offline-servers → notify/)).toBeVisible();
  expect(errors).toEqual([]);
});

test("AI copilot + admin (user, push)", async ({ page }) => {
  const errors = trackErrors(page);
  await bootstrap(page);
  await nav("AI Copilot")(page);
  await page.getByPlaceholder("e.g. offline devices").fill("offline devices");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.getByText(/engine:/)).toBeVisible({ timeout: 15000 });

  await nav("Admin")(page);
  const newUserEmail = `engineer-${Date.now()}-${Math.random().toString(36).slice(2, 8)}@e2e-test.dev`;
  await page.getByPlaceholder("email").fill(newUserEmail);
  await page.getByPlaceholder("password (min 8)").fill("password123");
  await page.getByRole("button", { name: "Add user" }).click();
  await expect(page.getByText(newUserEmail)).toBeVisible({ timeout: 10000 });
  expect(errors).toEqual([]);
});

test("CMDB + knowledge + vault + changes + time", async ({ page }) => {
  const errors = trackErrors(page);
  await bootstrap(page);
  await nav("CMDB")(page);
  await page.getByPlaceholder("name").fill("core-switch");
  await page.getByRole("button", { name: "Add CI" }).click();
  await expect(page.getByText("core-switch")).toBeVisible({ timeout: 10000 });

  await nav("Knowledge")(page);
  await page.getByPlaceholder("title", { exact: true }).fill("How to reset VPN");
  await page.getByRole("button", { name: "Add article" }).click();
  await expect(page.getByText("How to reset VPN")).toBeVisible({ timeout: 10000 });

  await nav("Vault")(page);
  await page.getByPlaceholder("name").fill("db-pass");
  await page.getByPlaceholder("value").fill("s3cret");
  await page.getByPlaceholder("category").fill("database");
  await page.getByRole("button", { name: "Store secret" }).click();
  await expect(page.getByText("db-pass")).toBeVisible({ timeout: 10000 });

  await nav("Changes")(page);
  await page.getByLabel("Title", { exact: true }).fill("upgrade db");
  await page.getByRole("button", { name: "Create change" }).click();
  await expect(page.getByText("upgrade db")).toBeVisible({ timeout: 10000 });

  await nav("Time")(page);
  await page.getByLabel("Minutes").fill("90");
  await page.getByLabel("Notes").fill("onboarding time entry");
  await page.getByRole("button", { name: "Log time" }).click();
  // Scope to <main> to avoid matching the "Onboarding" nav links (desktop + mobile).
  await expect(page.locator("main").getByText("onboarding time entry")).toBeVisible({ timeout: 10000 });
  expect(errors).toEqual([]);
});

test("VMs + patches + onboarding + consulting + audit", async ({ page }) => {
  const errors = trackErrors(page);
  await bootstrap(page);
  await registerDevice(page, "vm-host-01");
  await nav("VMs")(page);
  await page.getByPlaceholder("VM name").fill("dc-01");
  await page.locator("main select").first().selectOption({ index: 1 });
  await page.getByRole("button", { name: "Register VM" }).click();
  await expect(page.getByText("dc-01").first()).toBeVisible({ timeout: 10000 });

  await nav("Patches")(page);
  await page.getByPlaceholder("name e.g. openssl").fill("openssl");
  await page.locator("main select").first().selectOption({ index: 1 });
  await page.getByRole("button", { name: "Register patch" }).click();
  await expect(page.getByText("openssl").filter({ visible: true }).first()).toBeVisible({ timeout: 10000 });

  await nav("Onboarding")(page);
  await page.getByRole("button", { name: "Init checklist" }).click();
  await expect(page.getByRole("heading", { name: "Client onboarding" })).toBeVisible({ timeout: 10000 });

  await nav("Consulting")(page);
  await page.getByLabel("Name", { exact: true }).fill("net-migration");
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page.getByText("net-migration").first()).toBeVisible({ timeout: 10000 });

  await nav("Audit")(page);
  await page.getByRole("button", { name: "Run audit" }).first().click();
  await expect(page.getByText(/score|findings/i)).toBeVisible({ timeout: 15000 });
  expect(errors).toEqual([]);
});

test("a screen that cannot be downloaded says so and can be tried again", async ({ page, context }) => {
  await context.addInitScript(() => Object.defineProperty(navigator, "connection", { value: { saveData: true } }));  // no fetching ahead
  await bootstrap(page);
  const asked = [];
  page.on("request", (r) => { if (/\/assets\/.*\.js/.test(r.url())) asked.push(r.url()); });
  await page.route(/\/assets\/Agents-.*\.js/, (route) => route.abort());
  await page.getByRole("button", { name: "Agents", exact: true }).click();
  await expect(page.getByText("This part of ProofOS did not load")).toBeVisible();
  await expect(page.getByRole("button", { name: "Devices", exact: true })).toBeVisible();  // the rest keeps working
  await page.unroute(/\/assets\/Agents-.*\.js/);
  await page.getByRole("button", { name: "Try again" }).click();
  await expect(page.getByText("This part of ProofOS did not load")).toHaveCount(0);
  await expect(page.getByRole("heading", { name: /agent/i }).first()).toBeVisible();
  expect(asked.some((u) => u.includes("/Power-"))).toBe(false);  // screens nobody opened are not fetched on this connection
});

test("other screens are fetched in the background, so they still open with the files gone", async ({ page }) => {
  const errors = trackErrors(page);
  const fetched = page.waitForResponse(/\/assets\/Playbooks-.*\.js/);  // near the end of the list
  await bootstrap(page);
  await fetched;
  await page.waitForLoadState("networkidle");
  await page.route(/\/assets\/.*\.js/, (route) => route.fulfill({ status: 404, body: "" }));  // what a new release does
  for (const [name, heading] of [["Agents", /agent/i], ["Tickets", /ticket/i]]) {
    await page.getByRole("button", { name, exact: true }).click();
    await expect(page.getByRole("heading", { name: heading }).first()).toBeVisible();
  }
  await expect(page.getByText("This part of ProofOS did not load")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("the client portal and public pages do not download the console", async ({ page }) => {
  const asked = [];
  page.on("request", (r) => { if (/\/assets\/.*\.js/.test(r.url())) asked.push(r.url()); });
  for (const path of ["/portal", "/verify/none", "/help", "/report"]) { await page.goto(path); await page.waitForLoadState("networkidle"); }
  expect(asked.some((u) => /\/assets\/VerifyPage-/.test(u))).toBe(true);
  expect(asked.some((u) => /\/assets\/App-/.test(u))).toBe(false);
});
