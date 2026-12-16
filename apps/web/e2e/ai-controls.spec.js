import { test, expect } from "@playwright/test";

test("a client can be set to ask first", async ({ page, request }) => {
  const auth = await (await request.post("http://127.0.0.1:8018/v1/auth/bootstrap", { data: { name: `AI ${Date.now()}` } })).json();
  const headers = { Authorization: `Bearer ${auth.access_token}` };
  const created = await request.post("http://127.0.0.1:8018/v1/customers", { headers, data: { name: "Acme Dental" } });
  expect(created.ok()).toBeTruthy();
  const { id } = await created.json();
  const set = await request.put(`http://127.0.0.1:8018/v1/customers/${id}/ai-autonomy`, { headers, data: { level: "ask" } });
  expect(await set.json()).toEqual({ ai_autonomy: "ask" });
  const read = await (await request.get(`http://127.0.0.1:8018/v1/customers/${id}`, { headers })).json();
  expect(read.ai_autonomy).toBe("ask");
});
