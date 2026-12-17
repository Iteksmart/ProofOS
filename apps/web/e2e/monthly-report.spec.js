import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8018";

test("a client reads their monthly report from a private link, without an account", async ({ page, request }) => {
  const auth = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `Report QA ${Date.now()}` } })).json();
  const headers = { Authorization: `Bearer ${auth.access_token}` };
  const customer = await (await request.post(`${API}/v1/customers`, { headers, data: { org_id: auth.org.id, name: "Harbor Dental" } })).json();
  const ticket = await (await request.post(`${API}/v1/tickets`, { headers, data: { org_id: auth.org.id, title: "Front desk printer offline", customer_id: customer.id } })).json();
  expect((await request.post(`${API}/v1/tickets/${ticket.id}/close`, { headers })).ok()).toBeTruthy();
  const made = await request.post(`${API}/v1/client-reports`, { headers, data: { customer_id: customer.id, month: new Date().toISOString().slice(0, 7) } });
  expect(made.ok(), await made.text()).toBeTruthy();

  await page.goto((await made.json()).path);
  await expect(page.getByRole("heading", { name: /Harbor Dental:/ })).toBeVisible();
  await expect(page.getByText("Front desk printer offline")).toBeVisible();
  await expect(page.getByText("No updates were installed through ProofOS this month.")).toBeVisible();
  await expect(page.getByRole("link", { name: "Check the report's signature" })).toBeVisible();
  const [download] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: "Download the evidence file" }).click()]);
  expect(download.suggestedFilename()).toMatch(/evidence\.json$/);

  await page.setViewportSize({ width: 375, height: 800 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
});
