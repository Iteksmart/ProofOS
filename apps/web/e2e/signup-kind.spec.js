import { test, expect } from "@playwright/test";

test("the Home buttons open signup with Home selected; other ways in stay on Business", async ({ page }) => {
  await page.goto("/home.html");
  const homeLinks = page.getByRole("link", { name: /Home free/ });
  await expect(homeLinks).toHaveCount(2);
  for (const link of await homeLinks.all()) await expect(link).toHaveAttribute("href", "/app?kind=home");
  await expect(page.getByRole("link", { name: "Choose Professional" })).toHaveAttribute("href", "/app");

  await page.goto("/app?kind=home");
  await expect(page.locator('input[name="workspace-kind"][value="home"]').first()).toBeChecked();
  await page.goto("/app"); // back from Google, same tab: still Home
  await expect(page.locator('input[name="workspace-kind"][value="home"]').first()).toBeChecked();
  await page.goto("/app?kind=business");
  await expect(page.locator('input[name="workspace-kind"][value="business"]').first()).toBeChecked();
});
