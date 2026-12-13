import { test, expect } from "@playwright/test";

const API = "http://127.0.0.1:8018";

test("connect Ansible from the Integrations page and see its token and addresses once", async ({ page, request }) => {
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  page.on("dialog", (dialog) => dialog.accept());
  const confirmButton = page.locator("dialog.confirm-dialog").getByRole("button", { name: "Confirm", exact: true });
  await page.addLocatorHandler(confirmButton, () => confirmButton.click());
  const auth = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `Connectors QA ${Date.now()}` } })).json();
  await page.goto("/");
  await page.evaluate((a) => { localStorage.setItem("proofos_token", a.access_token); localStorage.setItem("proofos_org", String(a.org.id)); localStorage.setItem("proofos_orgname", a.org.name); }, auth);
  await page.reload();
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.getByRole("button", { name: "Integrations", exact: true }).filter({ visible: true }).first().click();
  const panel = page.getByRole("region", { name: "Connectors" });
  await panel.getByRole("button", { name: /^Ansible/ }).click();
  await panel.getByRole("form", { name: "Connect Ansible" }).getByRole("button", { name: "Connect" }).click();
  await expect(panel).toContainText("Copy this token now");
  await expect(panel).toContainText("/ansible/inventory");
  const token = await panel.locator("code").first().innerText();
  expect(token.length).toBeGreaterThan(30);
  await panel.getByRole("button", { name: "Done" }).click();
  await expect(panel.getByRole("row").filter({ hasText: "Ansible" })).toContainText("not used yet");
  await expect(panel).not.toContainText(token);
  await panel.getByRole("row").filter({ hasText: "Ansible" }).getByRole("button", { name: "Remove" }).click();
  await expect(panel).toContainText("No connectors yet");
  expect(errors).toEqual([]);
});
