import { execFileSync } from "node:child_process";
import { inflateRawSync } from "node:zlib";
import { fileURLToPath } from "node:url";
import { test, expect } from "@playwright/test";

const APP = process.env.PROOFOS_E2E_WEB_URL.replace("127.0.0.1", "localhost"); // the WEB_URL of the test server
const API_DIR = fileURLToPath(new URL("../../../services/api", import.meta.url));
const idp = (command, input) => execFileSync("python", ["tests/saml_idp.py", command], { cwd: API_DIR, input: input ? JSON.stringify(input) : undefined }).toString();

test("an admin connects a provider, tests it, requires it, and a colleague signs in with it", async ({ page }) => {
  const tag = `${Date.now()}`;
  const admin = `sso-admin-${tag}@e2e-test.dev`;
  const colleague = `sso-pat-${tag}@e2e-test.dev`;
  const password = "At least 12 characters!";
  const made = await (await page.request.post("/v1/auth/bootstrap", { data: { name: `SSO ${tag}`, email: admin, password } })).json();
  const added = await page.request.post("/v1/auth/users", { headers: { Authorization: `Bearer ${made.access_token}` },
    data: { org_id: made.org.id, email: colleague, password, role: "engineer" } });
  expect(added.ok()).toBeTruthy();

  // The provider's own site: it signs whoever is "signed in" there and sends the reply back with a form, as the real ones do.
  const provider = JSON.parse(idp("new"));
  let here;
  let who = admin;
  // Playwright cannot catch where a redirect goes, so our redirect to the provider is turned into a page that goes there.
  await page.route("**/v1/sso/saml/*/login*", async (route) => {
    const response = await route.fetch({ maxRedirects: 0 });
    expect(response.status()).toBe(303);
    await route.fulfill({ status: 200, headers: { "set-cookie": response.headers()["set-cookie"], "content-type": "text/html" },
      body: `<script>location.replace(${JSON.stringify(response.headers().location)})</script>` });
  });
  await page.route("https://idp.example.test/**", async (route) => {
    const request = inflateRawSync(Buffer.from(new URL(route.request().url()).searchParams.get("SAMLRequest"), "base64")).toString();
    const reply = idp("reply", { ...provider, here, email: who, request_id: request.match(/ ID="([^"]+)"/)[1] }).trim();
    await route.fulfill({ contentType: "text/html", body: `<form method="post" action="${here.acs_url}"><input name="SAMLResponse" value="${reply}"><input name="RelayState" value="proofos"></form><script>document.forms[0].submit()</script>` });
  });

  await page.goto(`${APP}/app`);
  await page.getByLabel("Email", { exact: true }).fill(admin);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await page.getByRole("button", { name: "Admin", exact: true }).click();
  const card = page.getByRole("region", { name: "Single sign-on" });
  await card.getByRole("button", { name: "Set up single sign-on" }).click();
  here = { acs_url: await card.getByLabel(/^Reply URL/).inputValue(), entity_id: await card.getByLabel(/^Identifier/).inputValue() };
  expect(here.acs_url).toContain(`${APP}/v1/sso/saml/`);
  await card.getByLabel("Or paste the metadata XML").fill("not metadata");
  await card.getByRole("button", { name: "Save provider" }).click();
  await expect(card.getByRole("alert")).toContainText("The provider was not saved");
  await card.getByLabel("Or paste the metadata XML").fill(provider.metadata);
  await card.getByRole("button", { name: "Save provider" }).click();
  await expect(card.getByText("Connected to https://idp.example.test/one")).toBeVisible();
  const on = card.getByLabel("People can sign in this way");
  await expect(on).toBeDisabled(); // not tested yet

  await card.getByRole("button", { name: "Test sign-in" }).click();
  await expect(card.getByRole("status")).toContainText(`signed you in as ${admin}`);
  await expect(card.getByRole("status")).toBeInViewport();
  await on.click();
  await expect(card.getByText("Single sign-on is on.")).toBeVisible();
  await card.getByLabel("Everyone must sign in this way").click();
  await page.getByRole("button", { name: "Confirm" }).click();
  await expect(card.getByText("Everyone except administrators must use single sign-on.")).toBeVisible();
  await page.getByRole("button", { name: "Logout" }).click();

  // The colleague's password no longer works; their work account does.
  who = colleague;
  await page.getByRole("button", { name: "Continue with single sign-on" }).click();
  await expect(page.getByRole("alert")).toContainText("Enter your work email first");
  await page.getByLabel("Email", { exact: true }).fill(colleague);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("alert")).toContainText("signs in with single sign-on");
  await page.getByRole("button", { name: "Continue with single sign-on" }).click();
  await expect(page.getByRole("button", { name: "Logout" })).toBeVisible({ timeout: 15000 });
  const me = await page.evaluate(async () => (await fetch("/v1/auth/me", { headers: { Authorization: `Bearer ${localStorage.getItem("proofos_token")}` } })).json());
  expect(me.email).toBe(colleague);
  expect(page.url()).not.toContain("sso_token");
});
