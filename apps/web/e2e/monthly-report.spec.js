import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8018";

// The page may still be refreshing when a test ends; an answer cut off then is not a failure.
test.afterEach(({ page }) => page.unrouteAll({ behavior: "ignoreErrors" }));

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
  await expect(page.getByRole("region", { name: "Uptime and response time" }).getByText(/nothing to report on availability/)).toBeVisible();
  await expect(page.getByRole("link", { name: "Check the report's signature" })).toBeVisible();
  const [download] = await Promise.all([page.waitForEvent("download"), page.getByRole("button", { name: "Download the evidence file" }).click()]);
  expect(download.suggestedFilename()).toMatch(/evidence\.json$/);

  await page.setViewportSize({ width: 375, height: 800 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
});

test("the report shows availability, outages and response time", async ({ page, request }) => {
  const auth = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `Uptime QA ${Date.now()}` } })).json();
  const headers = { Authorization: `Bearer ${auth.access_token}` };
  const customer = await (await request.post(`${API}/v1/customers`, { headers, data: { org_id: auth.org.id, name: "Harbor Dental" } })).json();
  const made = await request.post(`${API}/v1/client-reports`, { headers, data: { customer_id: customer.id, month: new Date().toISOString().slice(0, 7) } });
  const path = (await made.json()).path;
  await page.route(/\/v1\/client-report-view$/, async (route) => {
    const real = await (await route.fetch()).json();
    real.report.availability = { overall: { checks: 4320, availability: 99.93, outages: 2, downtime_minutes: 3, targets: 1 }, truncated: false,
      note: "Availability is the share of checks that passed.",
      targets: [{ name: "FILES-01: Ping 10.0.0.5", checks: 4320, availability: 99.93, p95_ms: 41, outages: 2, longest_outage_minutes: 2, downtime_minutes: 3, still_down: false, minutes_between_checks: 10 }] };
    await route.fulfill({ json: real });
  });
  await page.goto(path);
  const region = page.getByRole("region", { name: "Uptime and response time" });
  await expect(region.getByText("99.93%", { exact: false }).first()).toBeVisible();
  await expect(region.getByText(/2 outages totalling about 3 minutes/)).toBeVisible();
  await expect(region.getByText(/slowest 5% of answers took 41 ms or more/)).toBeVisible();
  await page.setViewportSize({ width: 375, height: 800 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
});
