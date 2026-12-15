import { test, expect } from "@playwright/test";

test("the Home buttons open signup with Home selected; other ways in stay on Business", async ({ page }) => {
  await page.goto("/home.html");
  const homeLinks = page.getByRole("link", { name: /Home free/ });
  await expect(homeLinks).toHaveCount(2);
  for (const link of await homeLinks.all()) await expect(link).toHaveAttribute("href", "/app?kind=home");
  await expect(page.getByRole("link", { name: "Choose Professional" })).toHaveAttribute("href", "/app");

  await page.goto("/app?kind=home");
  await expect(page.locator('input[name="workspace-kind"][value="home"]').first()).toBeChecked();
  await page.getByText("New to ProofOS?").click();
  await expect(page.getByLabel("Household name")).toBeVisible();
  await expect(page.getByLabel("Your email")).toBeVisible();
  await expect(page.getByText("ProofOS Home is free for up to 25 devices")).toBeVisible();
  await expect(page.getByText(/company workspace|to your business/i)).toHaveCount(0);
  await expect(page.getByPlaceholder("Your company name")).toHaveCount(0);
  await page.goto("/app"); // back from Google, same tab: still Home
  await expect(page.locator('input[name="workspace-kind"][value="home"]').first()).toBeChecked();
  await page.goto("/app?kind=business");
  await expect(page.locator('input[name="workspace-kind"][value="business"]').first()).toBeChecked();
  await expect(page.getByRole("link", { name: /worth to your business/ })).toBeVisible();
});
