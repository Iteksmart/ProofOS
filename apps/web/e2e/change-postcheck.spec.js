import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8018";

test("a change that was carried out shows the check made afterwards", async ({ page, request }) => {
  const auth = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: `Change QA ${Date.now()}` } })).json();
  const base = { description: "", risk: "medium", impact: "medium", plan: "", rollback_plan: "", ticket_id: null, requester_id: 1, approver_id: 2, conflicts: [],
    allowed_transitions: [], window_start: null, window_end: null, outcome_notes: "", created_at: new Date().toISOString() };
  const waiting = { ...base, id: 11, title: "Patch the file server", status: "implemented", device_ids: [], postcheck: null, postcheck_due_at: new Date(Date.now() + 600000).toISOString() };
  const failed = { ...base, id: 12, title: "Move the print queue", status: "implemented", device_ids: [], postcheck_due_at: null,
    postcheck: { status: "failed", at: new Date().toISOString(), summary: "At least one computer has a problem since the change.",
      computers: [{ device_id: 5, hostname: "PRINT-01", state: "failed", problems: ["has not reported in since the change"], good: [], unchecked: [] }] } };
  const calls = [];
  await page.route(/\/v1\/changes/, async (route) => {
    const url = new URL(route.request().url());
    if (route.request().method() === "POST") {
      calls.push(url.pathname);
      Object.assign(waiting, { postcheck_due_at: null, postcheck: { status: "passed", at: new Date().toISOString(), summary: "Every computer that could be measured is healthy.",
        computers: [{ device_id: 4, hostname: "FILES-01", state: "passed", problems: [], good: ["reported in after the change"], unchecked: [] }] } });
      return route.fulfill({ json: waiting });
    }
    return route.fulfill({ json: [waiting, failed] });
  });
  await page.addInitScript((a) => {
    localStorage.setItem("proofos_token", a.access_token);
    localStorage.setItem("proofos_org", String(a.org.id));
    localStorage.setItem("proofos_orgname", a.org.name);
    localStorage.setItem("proofos_nav_all", "1");
  }, auth);
  await page.goto("/app/changes");
  const pending = page.getByLabel("Check after change 11");
  await expect(pending.getByText(/Not checked yet/)).toBeVisible();
  const bad = page.getByLabel("Check after change 12");
  await expect(bad.getByText("Checked afterwards: a problem")).toBeVisible();
  await expect(bad.getByText("has not reported in since the change")).toBeVisible();
  await pending.getByRole("button", { name: "Check now" }).click();
  await expect.poll(() => calls).toContain("/v1/changes/11/postcheck");
  await expect(pending.getByText("Checked afterwards: healthy")).toBeVisible();
  await expect(pending.getByText("reported in after the change")).toBeVisible();
});
