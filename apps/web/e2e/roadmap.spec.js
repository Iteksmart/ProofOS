import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8018";

async function workspace(page, request) {
  const response = await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `Roadmap ${Date.now()}` } });
  expect(response.ok()).toBeTruthy();
  const session = await response.json();
  await page.addInitScript(({ access_token, org }) => {
    localStorage.setItem("proofos_token", access_token);
    localStorage.setItem("proofos_org", String(org.id));
    localStorage.setItem("proofos_orgname", org.name);
    localStorage.setItem("proofos_nav_all", "1");
  }, session);
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("response", (r) => { if (r.status() >= 500) errors.push(`${r.status()} ${r.url()}`); });
  return { orgId: session.org.id, headers: { Authorization: `Bearer ${session.access_token}` }, errors };
}

async function totp(secret) {
  const { createHmac } = await import("node:crypto");
  const bits = [...secret].map((ch) => "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567".indexOf(ch).toString(2).padStart(5, "0")).join("");
  const key = Buffer.from(bits.match(/.{8}/g).map((b) => parseInt(b, 2)));
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000)));
  const mac = createHmac("sha1", key).update(counter).digest();
  return String((mac.readUInt32BE(mac[19] & 15) & 0x7fffffff) % 1000000).padStart(6, "0");
}

const nav = (page, name) => page.getByRole("complementary", { name: "Main navigation" }).getByRole("button", { name, exact: true });

test("a resolved ticket becomes an approved playbook that is applied to another ticket", async ({ page, request }) => {
  const { orgId, headers, errors } = await workspace(page, request);
  const ticket = async (title) => (await request.post(`${API}/v1/tickets`, { headers, data: { org_id: orgId, title } })).json();
  const done = await ticket("Printer queue stuck");
  await ticket("Printer stuck again");
  for (const status of ["in_progress", "resolved"]) expect((await request.patch(`${API}/v1/tickets/${done.id}`, { headers, data: { status } })).ok()).toBeTruthy();

  await page.goto("/");
  await nav(page, "Playbooks").click();
  await page.getByLabel("Resolved ticket").selectOption({ index: 1 });
  await page.getByRole("button", { name: "Draft playbook" }).click();
  await page.getByLabel("Steps").fill("1. Restart the print spooler");
  await page.getByRole("button", { name: "Save draft" }).click();
  await page.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText(/Approved by .* version 1/)).toBeVisible();
  await page.getByLabel(/Apply .* to a ticket/).selectOption({ index: 1 });
  await page.getByRole("button", { name: "Apply", exact: true }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Apply", exact: true }).click();
  await expect(page.getByRole("status")).toContainText("Added to ticket");
  await expect(page.getByText("used 1 time(s)")).toBeVisible();
  expect(errors).toEqual([]);
});

test("the import page previews and imports a NinjaOne export and offers Microsoft 365 options", async ({ page, request }) => {
  const { orgId, headers, errors } = await workspace(page, request);
  await page.goto("/");
  await nav(page, "Import & M365 backup").click();
  await page.getByRole("region", { name: "Import from NinjaOne" }).locator('input[type="file"]').setInputFiles({ name: "devices.csv", mimeType: "text/csv", buffer: Buffer.from("Display Name,Organization,OS Name\nFRONT-01,Acme Dental,Windows 11\n") });
  await page.getByRole("button", { name: /^(Check|Preview)/ }).first().click();
  await expect(page.getByText(/1 new device, 0 already here, for 1 client: Acme Dental/)).toBeVisible();
  await page.getByRole("button", { name: /^Import/ }).last().click();
  await expect.poll(async () => (await (await request.get(`${API}/v1/devices?org_id=${orgId}`, { headers })).json()).length).toBe(1);
  await page.getByRole("button", { name: "Connect a tenant" }).click();
  await expect(page.getByLabel(/Also back up mailboxes/)).toBeVisible();
  await expect(page.getByLabel(/Also back up SharePoint/)).toBeVisible();
  expect(errors).toEqual([]);
});

test("ticket history is checked, then imported", async ({ page, request }) => {
  const { errors } = await workspace(page, request);
  await page.goto("/");
  await nav(page, "Import & M365 backup").click();
  const box = page.getByRole("region", { name: "Import ticket history" });
  await box.getByLabel("Ticket CSV file").setInputFiles({ name: "tickets.csv", mimeType: "text/csv", buffer: Buffer.from("Summary,Status,Company\nOld printer fault,Closed,Acme\n") });
  await box.getByRole("button", { name: "Check the tickets" }).click();
  await expect(box.getByText("Matched columns: Summary → summary, Status → status, Company → client")).toBeVisible();
  await expect(box.getByText("Statuses: Closed → closed (1)")).toBeVisible();
  await expect(box.getByText("tickets will import without contacts")).toBeVisible();
  await box.getByRole("button", { name: "Import 1 ticket" }).click();
  await expect(box.getByText("Imported 1 ticket and 1 new client.")).toBeVisible();
  expect(errors).toEqual([]);
});

test("a client readiness report can be opened from Reports", async ({ page, request }) => {
  const { orgId, headers, errors } = await workspace(page, request);
  const acme = await (await request.post(`${API}/v1/customers`, { headers, data: { name: "Acme Dental" } })).json();
  await request.post(`${API}/v1/devices`, { headers, data: { org_id: orgId, hostname: "ACME-PC", customer_id: acme.id } });
  await page.goto("/");
  await nav(page, "Reports").click();
  const report = page.getByRole("region", { name: "Client readiness report" });
  await report.getByLabel("Client").selectOption({ label: "Acme Dental" });
  await expect(report.getByText("0 of 1 backed up in the last 48 hours", { exact: false })).toBeVisible();
  await expect(report.getByRole("cell", { name: "not set up" })).toBeVisible();
  await expect(report.getByText("Threat monitoring is switched off")).toBeVisible();
  await page.emulateMedia({ media: "print" });
  await expect(report.getByRole("heading", { name: /Acme Dental/ })).toBeVisible();
  await page.screenshot({ path: "test-results/client-report-print.png", fullPage: true });
  const pdf = (await page.pdf({ format: "Letter" })).toString("latin1");
  expect(pdf.match(/\/Type\s*\/Page\b/g)).toHaveLength(1);  // only the report prints, with no blank pages
  expect(errors).toEqual([]);
});

test("a network device shows its traffic panel and Continuum opens", async ({ page, request }) => {
  const { orgId, headers, errors } = await workspace(page, request);
  const device = await (await request.post(`${API}/v1/devices`, { headers, data: { org_id: orgId, hostname: "collector-01", os: "Windows Server 2022" } })).json();
  await request.post(`${API}/v1/devices/${device.id}/heartbeat`, { headers: { "X-Agent-Token": device.device_secret }, data: { agent_version: "2.11.0" } });
  const added = await request.post(`${API}/v1/network-devices`, { headers, data: { collector_id: device.id, devices: [{ host: "192.0.2.1" }], snmp: { version: "none" } } });
  expect(added.ok(), await added.text()).toBeTruthy();
  await page.goto("/");
  await nav(page, "Network devices").click();
  await page.getByRole("button", { name: "Open", exact: true }).click();
  await expect(page.getByText("Traffic, last 24 hours")).toBeVisible();
  await expect(page.getByText(/No NetFlow or IPFIX received/)).toBeVisible();
  await nav(page, "Continuum").click();
  await expect(page.getByRole("heading", { name: /Continuum|Recovery/ }).first()).toBeVisible();
  expect(errors).toEqual([]);
});

test("Recover to standby asks for approval before anything reaches the standby", async ({ page, request }) => {
  const { orgId, headers, errors } = await workspace(page, request);
  const endpoint = async (hostname) => {
    const d = await (await request.post(`${API}/v1/devices`, { headers, data: { org_id: orgId, hostname, os: "Ubuntu 24.04", device_type: "server" } })).json();
    const agent = { "X-Agent-Token": d.device_secret };
    await request.post(`${API}/v1/devices/${d.id}/heartbeat`, { headers: agent, data: { status: "online", agent_version: "2.11.0" } });
    return { id: d.id, agent };
  };
  const app = await endpoint("app-01");
  const standby = await endpoint("app-02");
  const repo = await (await request.post(`${API}/v1/backups/repositories`, { headers, data: { name: "NAS", kind: "local", settings: { path: "/mnt/nas" } } })).json();
  await request.post(`${API}/v1/backups/policies`, { headers, data: { name: "App", repository_id: repo.id, paths: ["/srv/app"], device_ids: [app.id] } });
  const work = async (e) => (await (await request.get(`${API}/v1/agent/backup-tasks?device_id=${e.id}`, { headers: e.agent })).json()).envelope.tasks;
  const [backup] = await work(app);
  await request.post(`${API}/v1/agent/backup-tasks/${backup.run_id}/result?device_id=${app.id}`, { headers: app.agent, data: { status: "success", snapshot_id: "abc123" } });
  const service = await request.post(`${API}/v1/continuum/services`, { headers, data: { name: "Payroll", tier: "warm", rto_s: 900, rpo_s: 86400, device_ids: [app.id], standby_device_id: standby.id } });
  expect(service.ok(), await service.text()).toBeTruthy();

  await page.goto("/");
  await nav(page, "Continuum").click();
  const asked = page.waitForResponse((r) => r.url().includes("/recover") && r.request().method() === "POST");
  await page.getByRole("button", { name: "Recover to standby" }).click();
  const { approval_id, note } = await (await asked).json();
  await expect(page.getByText(note)).toBeVisible();
  expect(await work(standby)).toEqual([]);
  expect((await request.post(`${API}/v1/approvals/${approval_id}/approve`, { headers })).ok()).toBeTruthy();
  const [restore] = await work(standby);
  expect(restore.kind).toBe("restore");
  expect(errors).toEqual([]);
});

test("authenticator setup shows a key and password sign-in then asks for a code", async ({ page, request }) => {
  const { orgId, headers, errors } = await workspace(page, request);
  const email = `mfa-${Date.now()}@e2e-test.dev`;
  const password = "Long-enough-pass-1";
  expect((await request.post(`${API}/v1/auth/users`, { headers, data: { org_id: orgId, email, password, role: "engineer" } })).ok()).toBeTruthy();
  const { access_token } = await (await request.post(`${API}/v1/auth/login`, { data: { email, password } })).json();
  const mine = { Authorization: `Bearer ${access_token}` };

  await page.goto("/");
  await nav(page, "Admin").click();
  await page.getByRole("region", { name: "Multi-factor sign-in" }).getByRole("button", { name: "Set up" }).click();
  await expect(page.getByTestId("mfa-secret")).toHaveText(/^[A-Z2-7]{32}$/);

  const { secret } = await (await request.post(`${API}/v1/auth/mfa/setup`, { headers: mine })).json();
  const on = await (await request.post(`${API}/v1/auth/mfa/enable`, { headers: mine, data: { password, code: await totp(secret) } })).json();

  await page.getByRole("button", { name: "Logout" }).click();
  await page.addInitScript(() => localStorage.removeItem("proofos_token"));
  await page.goto("/app");
  await page.locator("input[autocomplete=username]").fill(email);
  await page.locator("#login-password").fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByLabel(/Code from your authenticator app/).fill(on.recovery_codes[0]);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("complementary", { name: "Main navigation" })).toBeVisible();
  expect(errors).toEqual([]);
});

test("a workspace that requires multi-factor sign-in shows the setup screen instead of the app", async ({ page, request }) => {
  const { orgId, headers } = await workspace(page, request);
  const email = `boss-${Date.now()}@e2e-test.dev`;
  const password = "Long-enough-pass-1";
  await request.post(`${API}/v1/auth/users`, { headers, data: { org_id: orgId, email, password, role: "admin" } });
  const boss = { Authorization: `Bearer ${(await (await request.post(`${API}/v1/auth/login`, { data: { email, password } })).json()).access_token}` };
  const { secret } = await (await request.post(`${API}/v1/auth/mfa/setup`, { headers: boss })).json();
  expect((await request.post(`${API}/v1/auth/mfa/enable`, { headers: boss, data: { password, code: await totp(secret) } })).ok()).toBeTruthy();
  expect((await request.post(`${API}/v1/auth/mfa/require`, { headers: boss, data: { required: true } })).ok()).toBeTruthy();

  const other = `tech-${Date.now()}@e2e-test.dev`;
  await request.post(`${API}/v1/auth/users`, { headers: boss, data: { org_id: orgId, email: other, password, role: "engineer" } });
  const { access_token } = await (await request.post(`${API}/v1/auth/login`, { data: { email: other, password } })).json();
  await page.addInitScript((t) => localStorage.setItem("proofos_token", t), access_token);
  await page.goto("/");
  await expect(page.getByText("Your workspace requires multi-factor sign-in.")).toBeVisible();
  await expect(page.getByRole("complementary", { name: "Main navigation" })).toHaveCount(0);
  await page.getByRole("region", { name: "Multi-factor sign-in" }).getByRole("button", { name: "Set up" }).click();
  await page.getByLabel("Your password").fill(password);
  await page.getByLabel("6-digit code").fill(await totp(await page.getByTestId("mfa-secret").innerText()));
  await page.getByRole("button", { name: "Turn on" }).click();
  await page.getByRole("button", { name: /continue/i }).click();
  await expect(page.getByRole("complementary", { name: "Main navigation" })).toBeVisible();
});
