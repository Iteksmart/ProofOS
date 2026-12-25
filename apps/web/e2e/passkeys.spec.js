import { test, expect } from "@playwright/test";

const APP = process.env.PROOFOS_E2E_WEB_URL.replace("127.0.0.1", "localhost");

test("a person adds a passkey, signs in with it, and removes it", async ({ page }) => {
  // Chromium's own test authenticator: real keys and signatures, without a fingerprint reader.
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("WebAuthn.enable");
  const { authenticatorId } = await cdp.send("WebAuthn.addVirtualAuthenticator", { options: {
    protocol: "ctap2", transport: "internal", hasResidentKey: true, hasUserVerification: true, isUserVerified: true, automaticPresenceSimulation: true } });

  const email = `passkey-${Date.now()}@e2e-test.dev`;
  const password = "At least 12 characters!";
  expect((await page.request.post(`${APP}/v1/auth/bootstrap`, { data: { name: `Passkey ${Date.now()}`, email, password } })).ok()).toBeTruthy();
  await page.goto(`${APP}/app`);
  await page.getByLabel("Email", { exact: true }).fill(email);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("button", { name: "Admin", exact: true }).click();

  const card = page.getByRole("region", { name: "Passkeys" });
  await card.getByRole("button", { name: "Add a passkey" }).click();
  await card.getByLabel("Name, so you recognise it later").fill("Test laptop");
  await card.getByLabel("Your password", { exact: true }).fill("not my password");
  await card.getByRole("button", { name: "Continue" }).click();
  await expect(card.getByRole("alert")).toContainText("That password is not right");
  await card.getByLabel("Your password", { exact: true }).fill(password);
  await card.getByRole("button", { name: "Continue" }).click();
  await expect(card.getByText("Passkey added.")).toBeVisible();
  await expect(card.getByRole("listitem", { name: "Test laptop" })).toContainText("Last used: never");
  // The device refuses a second one for the same account.
  await card.getByRole("button", { name: "Add a passkey" }).click();
  await card.getByLabel("Your password", { exact: true }).fill(password);
  await card.getByRole("button", { name: "Continue" }).click();
  await expect(card.getByRole("alert")).toContainText("already has a passkey");
  await page.getByRole("button", { name: "Logout" }).click();

  await expect(page.getByLabel("Password", { exact: true })).toHaveValue(""); // not left behind for the next person
  await page.getByRole("button", { name: "Continue with a passkey" }).click(); // no email typed
  await expect(page.getByRole("button", { name: "Logout" })).toBeVisible({ timeout: 15000 });
  await page.getByRole("button", { name: "Admin", exact: true }).click();
  await expect(card.getByRole("listitem", { name: "Test laptop" })).not.toContainText("never");
  await card.getByRole("button", { name: "Remove" }).click();
  await page.getByRole("button", { name: "Confirm" }).click();
  await expect(card.getByText("Passkey removed.")).toBeVisible();
  await page.getByRole("button", { name: "Logout" }).click();

  // The device still has it; ProofOS no longer accepts it.
  expect((await cdp.send("WebAuthn.getCredentials", { authenticatorId })).credentials).toHaveLength(1);
  await page.getByRole("button", { name: "Continue with a passkey" }).click();
  await expect(page.getByRole("alert")).toContainText("does not know this passkey");
});
