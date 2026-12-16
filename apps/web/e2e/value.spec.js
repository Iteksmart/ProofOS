import { test, expect } from "@playwright/test";

test("the calculator counts only what the chosen plan includes", async ({ page }) => {
  await page.goto("/value.html");
  const rows = page.locator("#rows");
  await expect(page.locator("#t-cost")).toHaveText("$15,000");
  await expect(rows).toContainText("Customer portal");
  await expect(rows).not.toContainText("Logs, metrics, traces");
  await expect(page.locator("#t-value-sub")).toHaveText("Time saved and tools replaced");
  await page.selectOption("#price", "3");
  await expect(rows).not.toContainText("Customer portal");
  await page.selectOption("#price", "7.5");
  await expect(rows).toContainText("Logs, metrics, traces");
  await page.fill("#endpoints", "500");
  await expect(page.locator("#t-cost")).toHaveText("$40,500");
  await expect(page.locator("#t-cost-sub")).toContainText("10% volume discount");
  await page.setViewportSize({ width: 375, height: 812 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
});
