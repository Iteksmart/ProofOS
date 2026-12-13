import { test, expect } from "@playwright/test";

const API = "http://127.0.0.1:8018";

test("app catalogue shows coverage and a staged rollout starts with the pilot ring", async ({ page, request }) => {
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("dialog", (dialog) => dialog.accept());
  const confirmButton = page.locator("dialog.confirm-dialog").getByRole("button", { name: "Confirm", exact: true });
  await page.addLocatorHandler(confirmButton, () => confirmButton.click());
  const auth = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `Apps QA ${Date.now()}` } })).json();
  const headers = { Authorization: `Bearer ${auth.access_token}` };
  for (const [name, version] of [["APP-WS-01", "120.0.1"], ["APP-WS-02", "131.0.2"], ["APP-WS-03", "131.0.2"]]) {
    const d = await (await request.post(`${API}/v1/devices`, { headers, data: { org_id: auth.org.id, hostname: name, os: "Windows 11" } })).json();
    const agent = { "X-Agent-Token": d.device_secret };
    await request.post(`${API}/v1/devices/${d.id}/heartbeat`, { headers: agent, data: { agent_version: "2.3.0" } });
    await request.post(`${API}/v1/devices/${d.id}/inventory`, { headers: agent, data: { software_status: "complete", software: [{ name: "Google Chrome", version }] } });
  }
  await page.goto("/");
  await page.evaluate((a) => { localStorage.setItem("proofos_token", a.access_token); localStorage.setItem("proofos_org", String(a.org.id)); localStorage.setItem("proofos_orgname", a.org.name); }, auth);
  await page.reload();
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.getByRole("button", { name: "Apps", exact: true }).filter({ visible: true }).first().click();
  await expect(page.getByRole("heading", { name: "Apps and staged rollouts" })).toBeVisible();

  const chrome = page.getByRole("row").filter({ hasText: "Google Chrome" });
  await expect(chrome).toContainText("3 endpoints");
  await expect(chrome).toContainText("1 behind");
  await chrome.getByRole("button", { name: "Roll out update" }).click();
  const form = page.getByRole("form", { name: "Staged rollout" });
  await expect(form).toContainText("3 endpoints");
  await form.getByRole("button", { name: "Start rollout" }).click();

  const card = page.getByRole("article", { name: /Rollout Update Google Chrome/ });
  await expect(card).toContainText("running");
  await expect(card).toContainText("Ring 1");
  await expect(card).toContainText("0/1 finished");
  await expect(card).toContainText("Not started");
  expect(errors).toEqual([]);
});
