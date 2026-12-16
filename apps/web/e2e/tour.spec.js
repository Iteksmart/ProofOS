import { test, expect } from "@playwright/test";

test("the homepage tour walks from an alert to a signed record", async ({ page }) => {
  await page.goto("/home.html");
  const tour = page.locator("#tour");
  await expect(tour.getByText("Alert: disk 96% full").first()).toBeVisible();
  const next = tour.getByRole("button", { name: "Next" });
  for (let i = 0; i < 4; i++) await next.click();
  await expect(tour.getByText("signature valid")).toBeVisible();
  await tour.getByRole("button", { name: "Start over" }).click();
  await expect(tour.getByRole("tab").first()).toHaveAttribute("aria-selected", "true");
  await tour.getByRole("tab").nth(2).click();
  await expect(tour.getByText("Approved by m.chen").first()).toBeVisible();
  await page.setViewportSize({ width: 375, height: 812 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
});
