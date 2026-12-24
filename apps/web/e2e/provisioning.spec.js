import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8018";

test("an admin connects an identity provider, maps a group to a role, and a leaver is turned off", async ({ page, request }) => {
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const auth = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `SCIM QA ${Date.now()}` } })).json();
  await page.addInitScript(([t, o]) => { localStorage.setItem("proofos_token", t); localStorage.setItem("proofos_org", o); }, [auth.access_token, String(auth.org.id)]);
  await page.addLocatorHandler(page.locator("dialog.confirm-dialog"), (d) => d.getByRole("button", { name: "Confirm" }).click());
  const openAdmin = async () => { await page.goto("/app"); await page.getByRole("button", { name: "Admin", exact: true }).click(); };

  await openAdmin();
  const card = page.getByRole("region", { name: "Provisioning" });
  await card.getByLabel("Role for new people").selectOption("engineer");
  await card.getByRole("button", { name: "Connect", exact: true }).click();
  const key = await card.getByLabel("Secret token").inputValue();
  expect(key).toMatch(/^pscim_/);
  await expect(card.getByLabel("Tenant URL")).toHaveValue(/\/v1\/scim\/v2$/);

  // What the identity provider does.
  const headers = { Authorization: `Bearer ${key}`, "Content-Type": "application/scim+json" };
  const send = async (method, path, data) => {
    const r = await request.fetch(`${API}/v1/scim/v2${path}`, { method, headers, data: JSON.stringify(data) });
    expect(r.ok(), await r.text()).toBeTruthy();
    return r.json();
  };
  const email = `ana-${Date.now()}@e2e-test.dev`;
  const ana = await send("POST", "/Users", { userName: email, displayName: "Ana Silva", active: true });
  await send("POST", "/Groups", { displayName: "Service leads", members: [{ value: ana.id }] });

  await openAdmin();
  await expect(card.getByLabel("Secret token")).toHaveCount(0); // shown once
  await expect(card.getByText("1 person managed.")).toBeVisible();
  const row = page.getByRole("listitem", { name: email });
  await expect(row.getByText("Ana Silva")).toBeVisible();
  await expect(row.getByRole("combobox")).toHaveValue("engineer");

  await card.getByLabel("Role for the group Service leads").selectOption("manager");
  await expect(card.getByText("Service leads is saved.")).toBeVisible();
  await expect(row.getByRole("combobox")).toHaveValue("manager");
  await expect(row.getByRole("combobox")).toBeDisabled(); // the group decides now

  await send("PATCH", `/Users/${ana.id}`, { Operations: [{ op: "Replace", path: "active", value: "False" }] });
  await openAdmin();
  await expect(row.getByText("Turned off by your identity provider.")).toBeVisible();
  await expect(row.getByRole("button", { name: "Turn on" })).toHaveCount(0);

  await page.setViewportSize({ width: 375, height: 800 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBeTruthy();
  await card.getByRole("button", { name: "Disconnect" }).click();
  await expect(card.getByText("Disconnected. You manage people by hand again.")).toBeVisible();
  await expect(row.getByRole("button", { name: "Turn on" })).toBeVisible();
  expect(errors).toEqual([]);
});
