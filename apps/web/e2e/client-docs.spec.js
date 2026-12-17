import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8018";

test("documentation written for a client shows on that client's ticket and can be checked there", async ({ page, request }) => {
  const auth = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `Docs QA ${Date.now()}` } })).json();
  const headers = { Authorization: `Bearer ${auth.access_token}` };
  const customer = await (await request.post(`${API}/v1/customers`, { headers, data: { name: "Harbor Dental" } })).json();
  await request.post(`${API}/v1/tickets`, { headers, data: { org_id: auth.org.id, title: "Internet down at reception", customer_id: customer.id } });
  const made = await request.post(`${API}/v1/client-docs/clients/${customer.id}`, { headers, data: { title: "Internet and network", body: "Router is in the cupboard behind reception." } });
  expect(made.ok(), await made.text()).toBeTruthy();
  await page.addInitScript((a) => {
    localStorage.setItem("proofos_token", a.access_token);
    localStorage.setItem("proofos_org", String(a.org.id));
    localStorage.setItem("proofos_orgname", a.org.name);
    localStorage.setItem("proofos_nav_all", "1");
  }, auth);

  await page.goto("/app/dispatch");
  await page.getByRole("button", { name: /Internet down at reception/ }).click();
  const docs = page.getByRole("region", { name: "Client documentation" });
  await expect(docs.getByText("About Harbor Dental")).toBeVisible();
  await expect(docs.getByText(/Nobody has checked this yet/)).toBeVisible();
  await docs.getByRole("button", { name: "Read" }).click();
  await expect(docs.getByText("Router is in the cupboard behind reception.")).toBeVisible();
  await docs.getByRole("button", { name: "This is still right" }).click();
  await expect(docs.getByText(/Checked .* Check again by/)).toBeVisible();

  await docs.getByRole("button", { name: "Edit" }).click();
  await docs.getByLabel("What a technician needs to know").fill("Admin password: Hunter2!");
  await docs.getByRole("button", { name: "Save" }).click();
  await expect(docs.getByRole("alert")).toContainText("Vault");
});
