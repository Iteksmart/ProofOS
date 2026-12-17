import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8018";

test("time goes from a ticket to approval, and the dispatcher assigns the ticket", async ({ page, request }) => {
  const auth = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `Desk QA ${Date.now()}` } })).json();
  const headers = { Authorization: `Bearer ${auth.access_token}` };
  const ticket = await (await request.post(`${API}/v1/tickets`, { headers, data: { org_id: auth.org.id, title: "Reception scanner jams" } })).json();
  await page.addInitScript((a) => {
    localStorage.setItem("proofos_token", a.access_token);
    localStorage.setItem("proofos_org", String(a.org.id));
    localStorage.setItem("proofos_orgname", a.org.name);
    localStorage.setItem("proofos_nav_all", "1");
  }, auth);

  await page.goto("/app/dispatch");
  const unassigned = page.getByRole("region", { name: "Unassigned" });
  await expect(unassigned.getByText(/Reception scanner jams/)).toBeVisible();
  await unassigned.getByRole("button", { name: /Reception scanner jams/ }).click();

  const money = page.getByRole("region", { name: "Time and billing" });
  await expect(money.getByText(/has no client, so its time cannot be invoiced/)).toBeVisible();
  await money.getByLabel("Minutes").fill("45");
  await money.getByLabel("What you did").fill("Replaced the pickup roller");
  await money.getByRole("button", { name: "Log time" }).click();
  await expect(money.getByText(/45 min · Replaced the pickup roller/)).toBeVisible();
  await money.getByRole("button", { name: "Reject" }).click();
  await expect(money.getByText(/Rejected/)).toBeVisible();

  await page.goto("/app/dispatch");
  const select = page.getByLabel(`Owner of ticket ${ticket.id}`);
  const owner = await select.locator("option").nth(1).textContent();
  await select.selectOption(owner);
  await expect(page.getByRole("region", { name: owner }).getByText(/Reception scanner jams/)).toBeVisible();
  await expect(page.getByText("Every open ticket has an owner.")).toBeVisible();
});
