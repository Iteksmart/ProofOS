import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8018";

test("device header and list refresh patch counts without losing the last report", async ({ page, request }) => {
  const bootstrap = await request.post(`${API}/v1/auth/bootstrap`, {
    data: { name: `Patch counts regression ${Date.now()}` },
  });
  expect(bootstrap.ok()).toBeTruthy();
  const auth = await bootstrap.json();
  const userHeaders = { Authorization: `Bearer ${auth.access_token}` };
  const registered = await request.post(`${API}/v1/devices`, {
    headers: userHeaders,
    data: { org_id: auth.org.id, hostname: "PATCH-PILOT", os: "Ubuntu 24.04" },
  });
  expect(registered.ok()).toBeTruthy();
  const device = await registered.json();
  const agentHeaders = { "X-Agent-Token": device.device_secret };
  const heartbeat = await request.post(`${API}/v1/devices/${device.id}/heartbeat`, {
    headers: agentHeaders,
    data: { agent_version: "2.6.4", status: "online" },
  });
  expect(heartbeat.ok()).toBeTruthy();

  await page.goto("/");
  await page.evaluate((session) => {
    localStorage.setItem("proofos_token", session.access_token);
    localStorage.setItem("proofos_org", String(session.org.id));
    localStorage.setItem("proofos_orgname", session.org.name);
  }, auth);
  await page.reload();
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.clock.install();

  // A temporary compliance API error must not show a false 0 or "None reported".
  const route = "**/v1/patching/compliance";
  await page.route(route, (intercept) => intercept.fulfill({ status: 503, body: "" }), { times: 1 });
  await page.locator("aside").getByRole("button", { name: "Devices", exact: true }).click();
  const deviceButton = page.getByRole("button", { name: /^PATCH-PILOT Endpoint/ });
  const column = await page.getByRole("columnheader", { name: "Pending patches" }).evaluate((cell) => cell.cellIndex);
  const patchCell = page.getByRole("row").filter({ has: deviceButton }).getByRole("cell").nth(column);
  await expect(patchCell).toHaveText("Unavailable");
  await deviceButton.click();
  const patchHeader = page.locator(".device-status-strip")
    .getByText("Pending patches", { exact: true }).locator("..").locator("strong");
  await expect(patchHeader).toHaveText("Unavailable");

  await page.getByRole("button", { name: "Refresh", exact: true }).first().click();
  await expect(patchCell).toHaveText("Not assessed");
  await expect(patchHeader).toHaveText("Not assessed");

  async function completeScan(output) {
    const queued = await request.post(`${API}/v1/patches/scan?org_id=${auth.org.id}&device_id=${device.id}`, {
      headers: userHeaders,
    });
    expect(queued.ok()).toBeTruthy();
    const { run_id: runId } = await queued.json();
    const completed = await request.post(`${API}/v1/scripts/runs/${runId}/complete`, {
      headers: agentHeaders,
      data: { exit_code: 0, output: `${output}\nPROOFOS_PATCH_SCAN_COMPLETE\n` },
    });
    expect(completed.ok()).toBeTruthy();
    await page.clock.fastForward(15100);
  }

  await completeScan("Listing... Done");
  await expect(patchCell).toHaveText("0");
  await expect(patchHeader).toHaveText("0");
  await page.getByRole("tab", { name: "Patches (0)" }).click();
  await expect(page.getByText("The latest scan reported no pending patches.")).toBeVisible();

  await completeScan("zip/noble-security 3.0-13ubuntu0.3 amd64 [upgradable from: 3.0-13ubuntu0.2]");
  await expect(patchCell).toHaveText("1");
  await expect(patchHeader).toHaveText("1");
  await expect(page.getByRole("tab", { name: "Patches (1)" })).toBeVisible();
  const endpoint = page.getByRole("region", { name: "Device · PATCH-PILOT" });
  await expect(endpoint.getByText(/^#\d+ · zip$/)).toBeVisible();
  await expect(endpoint.getByText(/3\.0-13ubuntu0\.2 → 3\.0-13ubuntu0\.3/)).toBeVisible();
  await expect(endpoint.getByRole("button", { name: "Approve", exact: true })).toBeVisible();

  const failureResponse = page.waitForResponse((response) => response.url().endsWith("/v1/patching/compliance") && response.status() === 503);
  await page.route(route, (intercept) => intercept.fulfill({ status: 503, body: "" }), { times: 1 });
  await page.clock.fastForward(15100);
  await failureResponse;
  await expect(patchCell).toHaveText("1");
  await expect(patchHeader).toHaveText("1");
});
