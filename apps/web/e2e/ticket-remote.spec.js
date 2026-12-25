import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8018";

// The page may still be refreshing when a test ends; an answer cut off then is not a failure.
test.afterEach(({ page }) => page.unrouteAll({ behavior: "ignoreErrors" }));

test("a technician without approval can ask for screen access from the ticket", async ({ page, request }) => {
  const auth = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `Ticket remote QA ${Date.now()}` } })).json();
  const headers = { Authorization: `Bearer ${auth.access_token}` };

  // The ticket screen is real; only the answers that need a MeshCentral server are supplied here.
  let asked = null;
  await page.route("**/v1/devices?**", (route) => route.fulfill({ json: [{ id: 4242, org_id: auth.org.id, hostname: "front-desk", os: "Windows 11", remote_node_id: "node//e2e" }] }));
  await page.route("**/remote-session", (route) => route.fulfill({ status: 403, json: { detail: "screen access needs a time-limited grant approved by a second admin or manager" } }));
  await page.route("**/v1/access", (route) => {
    if (route.request().method() !== "POST") return route.continue();
    asked = route.request().postDataJSON();
    return route.fulfill({ status: 201, json: { id: 1, status: "pending" } });
  });
  const made = await request.post(`${API}/v1/tickets`, { headers, data: { org_id: auth.org.id, title: "Front desk PC is frozen" } });
  expect(made.ok(), await made.text()).toBeTruthy();
  const ticket = await made.json();
  await page.route(/\/v1\/tickets(\?.*)?$/, async (route) => {
    if (route.request().method() !== "GET") return route.continue();
    const res = await route.fetch();
    const body = await res.json();
    const patchOne = (t) => (t.id === ticket.id ? { ...t, device_id: 4242 } : t);
    return route.fulfill({ response: res, json: Array.isArray(body) ? body.map(patchOne) : body });
  });
  await page.route(new RegExp(`/v1/tickets/${ticket.id}$`), async (route) => {
    if (route.request().method() !== "GET") return route.continue();
    const res = await route.fetch();
    return route.fulfill({ response: res, json: { ...(await res.json()), device_id: 4242 } });
  });

  await page.goto("/");
  await page.evaluate((a) => { localStorage.setItem("proofos_token", a.access_token); localStorage.setItem("proofos_org", String(a.org.id)); localStorage.setItem("proofos_orgname", a.org.name); localStorage.setItem("proofos_nav_all", "1"); }, auth);
  await page.reload();
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.getByRole("button", { name: "Tickets", exact: true }).filter({ visible: true }).first().click();
  await page.getByText("Front desk PC is frozen").first().click();
  await page.getByRole("button", { name: /front-desk.*screen/i }).click();
  await expect(page.getByText("Opening the screen needs approval from another admin or manager.")).toBeVisible();
  await page.getByLabel("Why do you need it?").fill("User reports the screen is frozen");
  await page.getByRole("button", { name: "Request 30 minutes for this ticket" }).click();
  await expect(page.getByText(/Request sent\./)).toBeVisible();
  expect(asked).toMatchObject({ capability: "desktop", target_id: 4242, ticket_id: ticket.id, minutes: 30 });
});
