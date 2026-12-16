import { test, expect } from "@playwright/test";

test("the Home landing page is for families only and leads to Home signup", async ({ page }) => {
  await page.goto("/family.html");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Look after your family's computers");
  const starts = page.getByRole("link", { name: "Start free" });
  await expect(starts).toHaveCount(3);
  for (const link of await starts.all()) await expect(link).toHaveAttribute("href", "/app?kind=home");

  const text = await page.locator("body").innerText();
  expect(text).not.toMatch(/endpoint|MSP|calculat|per month|book a demo|client/i);
  await expect(page.locator('a[href*="value"], a[href*="#pricing"], a[href*="#demo"]')).toHaveCount(0);
  await expect(page.getByText("Still testing", { exact: true })).toHaveCount(3);
  await expect(page.getByRole("heading", { name: "What it doesn't look at" })).toBeVisible();
  for (const img of await page.locator("img").all()) {
    await img.scrollIntoViewIfNeeded();
    await expect.poll(() => img.evaluate((e) => e.naturalWidth)).toBeGreaterThan(0);
  }

  await page.setViewportSize({ width: 375, height: 812 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
});

test("the business homepage links to the Home landing page", async ({ page }) => {
  await page.goto("/home.html");
  await expect(page.getByRole("link", { name: "See what it does" })).toHaveAttribute("href", "/family");
});
