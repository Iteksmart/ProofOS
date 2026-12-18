import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8018";

test("a page linked to a computer shows first on its ticket and on the computer", async ({ page, request }) => {
  const auth = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `Doc links QA ${Date.now()}` } })).json();
  const headers = { Authorization: `Bearer ${auth.access_token}` };
  const post = async (path, data) => {
    const r = await request.post(`${API}${path}`, { headers, data });
    expect(r.ok(), await r.text()).toBeTruthy();
    return r.json();
  };
  const customer = await post("/v1/customers", { name: "Harbor Dental" });
  const pc = await post("/v1/devices", { org_id: auth.org.id, hostname: "FILES-01", os: "Windows Server 2022", customer_id: customer.id });
  await post("/v1/tickets", { org_id: auth.org.id, title: "Files will not open", customer_id: customer.id, device_id: pc.id });
  await post(`/v1/customers/${customer.id}/sites`, { name: "Main Street office" });
  await post(`/v1/client-docs/clients/${customer.id}`, { title: "Alarm and door codes", body: "Ask the owner." });
  await post(`/v1/client-docs/clients/${customer.id}`, { title: "Zebra restore steps", body: "Call the owner, then restore last night's copy." });
  await page.addInitScript((a) => {
    localStorage.setItem("proofos_token", a.access_token);
    localStorage.setItem("proofos_org", String(a.org.id));
    localStorage.setItem("proofos_orgname", a.org.name);
    localStorage.setItem("proofos_nav_all", "1");
  }, auth);

  await page.goto("/app/dispatch");
  await page.getByRole("button", { name: /Files will not open/ }).click();
  const docs = page.getByRole("region", { name: "Client documentation" });
  await docs.getByRole("listitem").filter({ hasText: "Zebra restore steps" }).getByRole("button", { name: "Read" }).click();
  await docs.getByRole("button", { name: "Link to computers, services or sites" }).click();
  await docs.getByLabel("Main Street office").check();
  await docs.getByLabel("FILES-01").check();
  await docs.getByRole("button", { name: "Save links" }).click();
  await expect(docs.getByText("Applies to: Main Street office, FILES-01")).toBeVisible();

  await page.reload();
  await page.getByRole("button", { name: /Files will not open/ }).click();
  const again = page.getByRole("region", { name: "Client documentation" });
  await expect(again.getByRole("listitem").first()).toContainText("Zebra restore steps");
  await expect(again.getByText("Applies to this ticket's computer")).toBeVisible();
  await expect(again.getByText("Call the owner, then restore last night's copy.")).toBeVisible();

  await page.goto("/app/devices");
  await page.getByText("FILES-01").first().click();
  const onComputer = page.getByRole("region", { name: "Written down for this computer" });
  await expect(onComputer.getByText("Zebra restore steps")).toBeVisible();
  await expect(onComputer.getByText(/linked to FILES-01/)).toBeVisible();
});
