import { test, expect } from "@playwright/test";

test("ticket queues, saved replies and the invoice preview", async ({ page, request }) => {
  const api = "http://127.0.0.1:8018";
  const auth = await (await request.post(`${api}/v1/auth/bootstrap`, { data: { name: `PSA ${Date.now()}` } })).json();
  const headers = { Authorization: `Bearer ${auth.access_token}` };
  const made = await request.post(`${api}/v1/tickets`, { headers, data: { org_id: auth.org.id, title: "Printer jams daily" } });
  expect(made.ok()).toBeTruthy();
  await page.goto("/app");
  await page.evaluate((s) => {
    localStorage.setItem("proofos_token", s.access_token);
    localStorage.setItem("proofos_org", String(s.org.id));
    localStorage.setItem("proofos_orgname", s.org.name);
  }, auth);
  await page.reload();
  const nav = (name) => page.locator(".sidebar").getByRole("button", { name, exact: true }).click();
  await nav("Tickets");
  await expect(page.getByRole("button", { name: "Unassigned (1)" })).toBeVisible();
  await page.getByRole("button", { name: "Mine (0)" }).click();
  await expect(page.getByText("No tickets match")).toBeVisible();
  await page.getByRole("button", { name: "Unassigned (1)" }).click();
  await page.getByRole("button", { name: "Printer jams daily" }).click();
  const box = page.getByLabel("Reply or note");
  await box.fill("Thanks, we are looking into it.");
  await page.getByRole("button", { name: "Save as a reply" }).click();
  await expect(page.getByLabel("Saved replies")).toBeVisible();
  await box.fill("");
  await page.getByLabel("Saved replies").selectOption({ label: "Thanks, we are looking into it." });
  await expect(box).toHaveValue("Thanks, we are looking into it.");

  await nav("Billing");
  await expect(page.getByRole("button", { name: /Payments CSV/ })).toBeVisible();
  await page.getByText("Automatic billing").click();
  await page.getByRole("button", { name: "Preview last month's invoices" }).click();
  await expect(page.getByText(/This is a preview: nothing was issued or sent/)).toBeVisible();
});
