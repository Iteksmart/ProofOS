import { test, expect } from "@playwright/test";

test("the VYBE Check scores answers and sends a lead only with consent", async ({ page }) => {
  const posted = [];
  await page.route("**/v1/leads", (route) => { posted.push(route.request().postDataJSON()); return route.fulfill({ status: 201, json: { ok: true } }); });
  await page.goto("/vybe-check.html");
  for (let i = 1; i <= 9; i++) await page.locator(`input[name=q${i}][value=Yes]`).check({ force: true });
  await page.getByRole("button", { name: "See My Results" }).click();
  await expect(page.getByText(/Overall technology health: \d+\/100/)).toBeVisible();
  await page.locator("#fName").fill("Pat Quiz");
  await page.locator("#fEmail").fill("pat@e2e-test.dev");
  const send = page.getByRole("button", { name: "Send My Results to iTechSmart" });
  await send.click();
  await expect(page.locator("#sendStatus")).toContainText("tick the box");
  expect(posted).toHaveLength(0);
  await page.locator("#fConsent").check();
  await send.click();
  await expect(page.locator("#sendStatus")).toContainText("Thank you");
  expect(posted).toHaveLength(1);
  expect(posted[0]).toMatchObject({ source: "vybe-check", consent: true, email: "pat@e2e-test.dev" });
  expect(posted[0].message).toContain("Recommended program:");
});
