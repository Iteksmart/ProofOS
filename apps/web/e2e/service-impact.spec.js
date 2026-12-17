import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8018";

test("a planned change shows what breaks before it is created", async ({ page, request }) => {
  const auth = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `Map QA ${Date.now()}` } })).json();
  const headers = { Authorization: `Bearer ${auth.access_token}` };
  const post = async (path, data) => {
    const r = await request.post(`${API}${path}`, { headers, data });
    expect(r.ok(), await r.text()).toBeTruthy();
    return r.json();
  };
  const files = await post("/v1/devices", { org_id: auth.org.id, hostname: "FILES-01", os: "Windows Server 2022" });
  const share = await post("/v1/topology/services", { name: "File share", device_id: files.id });
  const books = await post("/v1/topology/services", { name: "QuickBooks", people: 6 });
  await post("/v1/topology/dependencies", { source_id: books.id, target_id: share.id });
  await page.addInitScript((a) => {
    localStorage.setItem("proofos_token", a.access_token);
    localStorage.setItem("proofos_org", String(a.org.id));
    localStorage.setItem("proofos_orgname", a.org.name);
    localStorage.setItem("proofos_nav_all", "1");
  }, auth);

  await page.goto("/app/changes");
  await page.locator(".change-form select[multiple]").selectOption(String(files.id));
  const impact = page.getByRole("region", { name: "Service impact" });
  await expect(impact.getByText("If FILES-01 goes down, 2 services are affected, including QuickBooks (6 people).")).toBeVisible();
  await expect(impact.getByText(/needs File share/)).toBeVisible();

  await page.goto("/app/topology");
  await page.getByText("QuickBooks", { exact: true }).first().click();
  const people = page.getByLabel("People who use this");
  await people.fill("8");
  await page.getByRole("button", { name: "Save" }).click();
  await expect.poll(async () => (await (await request.get(`${API}/v1/topology`, { headers })).json()).nodes.find((n) => n.id === books.id).people).toBe(8);
});
