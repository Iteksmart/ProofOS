import { test, expect } from "@playwright/test";

test("the patching page shows failure reasons and agent check-ins", async ({ page, request }) => {
  const auth = await (await request.post("http://127.0.0.1:8018/v1/auth/bootstrap", { data: { name: `Patch ${Date.now()}` } })).json();
  await page.route("**/v1/patching/insights", (route) => route.fulfill({ json: {
    failures: { days: 90, runs: 12, failed: 2, reasons: [{ code: "disk_full", reason: "Not enough disk space", what_to_do: "Free up space on the computer, then try again.", count: 2, endpoints: ["FIN-07"] }] },
    catalog: [{ name: "KB5050001", installed: 10, failed: 2, waiting: 0, success_percent: 83.3 }],
    agents: { installed: 5, checked_in_24h: 4, silent: [{ hostname: "OLD-PC" }], versions: [{ version: "1.4", count: 5 }] },
  } }));
  await page.goto("/app");
  await page.evaluate((s) => {
    localStorage.setItem("proofos_token", s.access_token);
    localStorage.setItem("proofos_org", String(s.org.id));
    localStorage.setItem("proofos_orgname", s.org.name);
  }, auth);
  await page.reload();
  await page.locator(".sidebar").getByRole("button", { name: /^Patch/ }).click();
  const why = page.getByRole("region", { name: "Why installs failed" });
  await expect(why).toContainText("2 of 12 patch jobs failed");
  await expect(why).toContainText("Free up space on the computer");
  await expect(page.getByRole("region", { name: "Agent check-ins" })).toContainText("4 of 5 agents checked in");
  await page.getByText("Results by update (1)").click();
  await expect(page.getByText("83.3%")).toBeVisible();
});
