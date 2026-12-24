import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8018";

test("an admin changes a role, turns a person off and on, and removes them", async ({ page, request }) => {
  const errors = [];
  page.on("pageerror", (e) => errors.push(e.message));
  const auth = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `People QA ${Date.now()}` } })).json();
  const headers = { Authorization: `Bearer ${auth.access_token}` };
  const email = `tech-${Date.now()}@e2e-test.dev`;
  const password = "a-long-test-password";
  await request.post(`${API}/v1/auth/users`, { headers, data: { org_id: auth.org.id, email, password, role: "engineer" } });
  const signIn = () => request.post(`${API}/v1/auth/login`, { data: { email, password } });
  const theirs = { Authorization: `Bearer ${(await (await signIn()).json()).access_token}` };

  await page.addInitScript(([t, o]) => { localStorage.setItem("proofos_token", t); localStorage.setItem("proofos_org", o); }, [auth.access_token, String(auth.org.id)]);
  // Every change to somebody's access asks first.
  let asked = 0;
  await page.addLocatorHandler(page.locator("dialog.confirm-dialog"), async (d) => { asked += 1; await d.getByRole("button", { name: "Confirm" }).click(); });
  await page.goto("/app");
  await page.getByRole("button", { name: "Admin", exact: true }).click();
  const row = page.getByRole("listitem", { name: email });
  await expect(row).toBeVisible();
  // Nobody can lock themselves out: your own row has no controls.
  await expect(page.getByRole("listitem", { name: auth.user.email }).getByRole("button")).toHaveCount(0);

  await row.getByRole("combobox").selectOption("viewer");
  await expect(page.getByText(`${email} is now viewer.`)).toBeVisible();
  await expect(row.getByRole("combobox")).toHaveValue("viewer");
  expect((await request.get(`${API}/v1/auth/me`, { headers: theirs })).status()).toBe(401);

  await row.getByRole("button", { name: "Turn off" }).click();
  await expect(row.getByText("Turned off. Cannot sign in.")).toBeVisible();
  expect((await signIn()).status()).toBe(403);
  await row.getByRole("button", { name: "Turn on" }).click();
  await expect(page.getByText(`${email} can sign in again.`)).toBeVisible();
  expect((await signIn()).status()).toBe(200);

  await row.getByRole("button", { name: "Remove" }).click();
  await expect(page.getByText(`${email} was removed.`)).toBeVisible();
  await expect(row).toHaveCount(0);
  expect((await signIn()).status()).toBe(401);

  await page.setViewportSize({ width: 375, height: 800 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBeTruthy();
  expect(asked).toBe(3); // role, turn off, remove; turning back on needs no question
  expect(errors).toEqual([]);
});
