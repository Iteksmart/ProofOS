import { test, expect } from "@playwright/test";

const API = "http://127.0.0.1:8018";

test("access map traces people to what they can reach, inspects records, and has a list view", async ({ page, request }) => {
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const auth = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `Access map QA ${Date.now()}` } })).json();
  const headers = { Authorization: `Bearer ${auth.access_token}` };
  const org = auth.org.id;
  const srv = await (await request.post(`${API}/v1/devices`, { headers, data: { org_id: org, hostname: "MAP-SRV-01", os: "Ubuntu 24.04", device_type: "server" } })).json();
  await request.post(`${API}/v1/devices`, { headers, data: { org_id: org, hostname: "MAP-WS-01", os: "Windows 11", device_type: "workstation" } });
  const engEmail = `eng-${Date.now()}@e2e-test.dev`;
  await request.post(`${API}/v1/auth/users`, { headers, data: { org_id: org, email: engEmail, password: "Engineer-pass-1234", role: "engineer" } });
  const eng = await (await request.post(`${API}/v1/auth/login`, { data: { email: engEmail, password: "Engineer-pass-1234" } })).json();
  const grant = await (await request.post(`${API}/v1/access`, { headers: { Authorization: `Bearer ${eng.access_token}` },
    data: { capability: "terminal", target_id: srv.id, reason: "Disk is full on the file server", minutes: 30 } })).json();
  await request.post(`${API}/v1/access/${grant.id}/approve`, { headers });

  await page.goto("/");
  await page.evaluate((a) => { localStorage.setItem("proofos_token", a.access_token); localStorage.setItem("proofos_org", String(a.org.id)); localStorage.setItem("proofos_orgname", a.org.name); localStorage.setItem("proofos_nav_all", "1"); }, auth);
  await page.reload();
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.getByRole("button", { name: "Access map", exact: true }).filter({ visible: true }).first().click();
  await expect(page.getByRole("heading", { name: "Access map" })).toHaveCount(1);

  const map = page.getByRole("region", { name: "Access map diagram" });
  await expect(map.getByRole("button", { name: /Servers, 1 records/ })).toBeVisible();
  await expect(map.getByRole("button", { name: /Workstations, 1 records/ })).toBeVisible();

  // Hovering the engineer lights their path (temporary access -> servers) and dims what they cannot reach.
  const person = map.getByRole("button", { name: new RegExp(engEmail.split("@")[0]) });
  await person.hover();
  await expect(map.getByRole("button", { name: /Servers/ })).not.toHaveClass(/dim/);
  await expect(map.getByRole("button", { name: /Full control/ })).toHaveClass(/dim/);

  // Selecting shows the records behind the card.
  await person.click();
  const panel = page.getByRole("complementary", { name: /Records for/ });
  await expect(panel).toContainText("terminal on MAP-SRV-01");
  await expect(panel).toContainText("Disk is full on the file server");

  // Keyboard: cards are focusable buttons.
  await map.getByRole("button", { name: /Servers/ }).focus();
  await expect(map.getByRole("button", { name: /Servers/ })).toBeFocused();

  await page.getByRole("button", { name: "List view" }).click();
  await expect(page.getByRole("region", { name: "Access list" })).toContainText(engEmail);
  expect(errors).toEqual([]);
});
