import { test, expect } from "@playwright/test";

const API = "http://127.0.0.1:8018";
test.use({ storageState: { cookies: [], origins: [] } }); // a brand-new user: no saved preferences

test("a new workspace gets a short sidebar, a setup guide, and honest device status", async ({ page, request }) => {
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  const auth = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `First run ${Date.now()}` } })).json();
  await request.post(`${API}/v1/devices`, { headers: { Authorization: `Bearer ${auth.access_token}` }, data: { org_id: auth.org.id, hostname: "NEW-PC-01", os: "Windows 11" } });
  await page.goto("/");
  await page.evaluate((a) => { localStorage.setItem("proofos_token", a.access_token); localStorage.setItem("proofos_org", String(a.org.id)); localStorage.setItem("proofos_orgname", a.org.name); }, auth);
  await page.reload();
  await page.setViewportSize({ width: 1440, height: 1000 });

  const sidebar = page.locator("aside");
  await expect(sidebar.getByRole("button", { name: "Devices", exact: true })).toBeVisible();
  await expect(sidebar.getByRole("button", { name: "Consulting", exact: true })).toHaveCount(0);
  await sidebar.getByRole("button", { name: /All tools/ }).click();
  await expect(sidebar.getByRole("button", { name: "Consulting", exact: true })).toBeVisible();
  await sidebar.getByRole("button", { name: "Show fewer tools" }).click();

  const guide = page.getByRole("region", { name: "Setup guide" });
  await expect(guide).toContainText("1 of 6 done");
  await expect(guide).toContainText("Next: install the agent");
  await guide.getByRole("button", { name: "Start" }).click();

  const row = page.getByRole("row").filter({ hasText: "NEW-PC-01" });
  await expect(row).toContainText("awaiting agent");
  await expect(row).not.toContainText("·");
  await page.getByText("NEW-PC-01").first().click();
  await expect(page.getByText("Install the agent to bring this endpoint to life.")).toBeVisible();
  await page.getByRole("tab", { name: "Operations", exact: true }).click();
  await expect(page.getByRole("region", { name: "Interactive terminal" })).toHaveCount(0);

  // Admin shows the workspace plan and the price list.
  await sidebar.getByRole("button", { name: "Admin", exact: true }).click();
  const plan = page.getByRole("region", { name: "Plan" });
  await expect(plan).toContainText("Plan: Assured");
  for (const name of ["Community", "Essentials", "Professional", "Assured"]) await expect(plan.getByRole("article", { name: `${name} plan` })).toBeVisible();
  await expect(plan).toContainText("$99 monthly minimum");
  expect(errors).toEqual([]);
});
