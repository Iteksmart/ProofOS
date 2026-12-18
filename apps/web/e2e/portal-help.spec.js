import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8018";

test("a client's staff member asks Vybe, then hands it to the IT team", async ({ page, request }) => {
  const auth = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `Portal help QA ${Date.now()}` } })).json();
  const headers = { Authorization: `Bearer ${auth.access_token}` };
  const call = async (method, path, data) => {
    const r = await request.fetch(`${API}${path}`, { method, headers, data });
    expect(r.ok(), await r.text()).toBeTruthy();
    return r.json();
  };
  const customer = await call("POST", "/v1/customers", { name: "Harbor Dental" });
  await call("PUT", `/v1/portal/help-settings/${customer.id}`, { enabled: true });
  const link = await call("POST", "/v1/portal/links", { customer_id: customer.id, contact_email: "pat@e2e-test.dev" });

  await page.goto(`/portal#${link.token}`);
  const help = page.getByRole("region", { name: "Get help now" });
  await help.getByLabel("What's going wrong?").fill("There is smoke coming out of my laptop");
  await help.getByRole("button", { name: "Send", exact: true }).click();
  await expect(help.getByText(/Please stop using it/)).toBeVisible();
  await help.getByRole("button", { name: "Send to my IT team" }).click();
  await expect(help.getByText(/Sent to your IT team as ticket #/)).toBeVisible();
  await expect(page.getByRole("region", { name: "Ticket conversation" }).getByText(/Vybe \(AI helper\)/)).toBeVisible();
});
