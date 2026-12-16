import { test, expect } from "@playwright/test";

test("VYBE counts nine questions and says how many are left", async ({ page }) => {
  await page.goto("/vybe-check.html");
  await expect(page.locator("header")).toContainText("Nine plain-language questions, plus one optional");
  await expect(page.getByRole("link", { name: "Start free" })).toHaveAttribute("href", "/app");
  await page.locator('label:has(input[name="q1"][value="Yes"])').click();
  await expect(page.locator("#helperText")).toContainText("8 more questions");
});

test("demo consent text stays together and the tour command can be copied", async ({ page, context }) => {
  await context.grantPermissions(["clipboard-read", "clipboard-write"]);
  await page.goto("/home.html");
  await expect(page.locator(".demo-form .check > span")).toContainText("privacy policy");
  await page.locator("#tour-tab-2").click();
  await page.getByRole("button", { name: "Copy command" }).click();
  await expect(page.getByRole("button", { name: "Copied" })).toBeVisible();
  expect(await page.evaluate(() => navigator.clipboard.readText())).toContain("Get-ChildItem $env:TEMP");
});

test("the calculator shows the yearly price", async ({ page }) => {
  await page.goto("/value.html");
  await expect(page.locator("#t-cost-year")).toHaveText("Paid yearly: $12,500 (two months free)");
});
