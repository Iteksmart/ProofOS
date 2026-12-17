import { test, expect } from "@playwright/test";

test("a household sees the safety check and can ask if a message is a scam", async ({ page, request }) => {
  const made = await request.post("http://127.0.0.1:8018/v1/auth/bootstrap", { data: { name: `Safety ${Date.now()}`, kind: "home" } });
  expect(made.ok()).toBeTruthy();
  const auth = await made.json();
  await page.route("**/v1/home/scam-check", (route) => route.fulfill({ json: {
    verdict: "likely_scam", headline: "This looks like a scam", why: ["It talks about gift cards."], do: ["Don't reply, click or pay."], ai_used: true,
  } }));
  await page.setViewportSize({ width: 390, height: 560 });
  await page.goto("/app");
  await page.evaluate((s) => {
    localStorage.setItem("proofos_token", s.access_token);
    localStorage.setItem("proofos_org", String(s.org.id));
    localStorage.setItem("proofos_orgname", s.org.name);
  }, auth);
  await page.reload();
  const card = page.getByRole("region", { name: "Home Safety Check" });
  await expect(card.getByText("Add your first computer")).toBeVisible();
  const scam = page.getByRole("region", { name: "Is this a scam?" });
  await scam.getByLabel("The message to check").fill("Buy gift cards for your boss");
  await scam.getByRole("button", { name: "Check this message" }).click();
  await expect(scam.getByText("This looks like a scam")).toBeInViewport();
  await expect(scam.getByText("Don't reply, click or pay.")).toBeVisible();
  await page.unroute("**/v1/home/scam-check");
  await page.route("**/v1/home/scam-check", (route) => route.fulfill({ json: {} }));
  await scam.getByRole("button", { name: "Check this message" }).click();
  await expect(scam.getByRole("alert")).toContainText("We couldn't check that message");
  await expect(scam.getByRole("alert")).toBeInViewport();
});
