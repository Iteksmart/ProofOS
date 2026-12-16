import { test, expect } from "@playwright/test";

test("admins see who has MFA and choose how long recordings are kept", async ({ page, request }) => {
  const auth = await (await request.post("http://127.0.0.1:8018/v1/auth/bootstrap", { data: { name: `Sec ${Date.now()}` } })).json();
  await page.goto("/app");
  await page.evaluate((s) => {
    localStorage.setItem("proofos_token", s.access_token);
    localStorage.setItem("proofos_org", String(s.org.id));
    localStorage.setItem("proofos_orgname", s.org.name);
  }, auth);
  await page.reload();
  await page.locator(".sidebar").getByRole("button", { name: "Admin", exact: true }).click();
  await expect(page.getByTestId("mfa-coverage")).toContainText("0 of 1 person has it on");
  const card = page.getByRole("region", { name: "Recording retention" });
  await card.getByLabel("Keep recordings").selectOption("90");
  await page.getByText(/will be permanently deleted/).waitFor();
  await page.getByRole("button", { name: /^(Confirm|Continue|OK|Yes)/ }).click();
  await expect(card.getByText("Saved.")).toBeVisible();
  await page.reload();
  await page.locator(".sidebar").getByRole("button", { name: "Admin", exact: true }).click();
  await expect(page.getByRole("region", { name: "Recording retention" }).getByLabel("Keep recordings")).toHaveValue("90");
});
