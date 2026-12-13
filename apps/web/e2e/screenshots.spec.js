// Website screenshots from a throwaway workspace with made-up data. Run: SHOTS=1 npx playwright test screenshots
import { expect, test } from "@playwright/test";

const API = "http://127.0.0.1:8018";
const OUT = "../../docs/website-screenshots";

test.skip(!process.env.SHOTS, "only when capturing website screenshots");

test("capture website screenshots", async ({ page, request }) => {
  const session = await (await request.post(`${API}/v1/auth/bootstrap`, { data: { name: "Northwind IT (sample data)" } })).json();
  const orgId = session.org.id;
  const headers = { Authorization: `Bearer ${session.access_token}` };
  const post = async (path, data, extra) => {
    const r = await request.post(`${API}${path}`, { headers: { ...headers, ...extra }, data });
    expect(r.ok(), `${path} ${r.status()} ${await r.text()}`).toBeTruthy();
    return r.json();
  };
  const clients = {};
  for (const name of ["Bluebird Dental", "Harbor Legal", "Maple Street Clinic"]) clients[name] = (await post("/v1/customers", { name })).id;
  const fleet = [
    ["BD-FRONT-01", "Windows 11 Pro", "Bluebird Dental", "workstation", 18, 54, 47],
    ["BD-XRAY-02", "Windows 11 Pro", "Bluebird Dental", "workstation", 34, 71, 62],
    ["BD-SRV-01", "Windows Server 2025", "Bluebird Dental", "server", 41, 63, 70],
    ["HL-DC-01", "Windows Server 2022", "Harbor Legal", "server", 23, 58, 66],
    ["HL-FILES-01", "Ubuntu 24.04", "Harbor Legal", "server", 12, 93, 44],
    ["HL-MAC-03", "macOS 15", "Harbor Legal", "workstation", 9, 40, 51],
    ["MS-RECEPTION", "Windows 11 Pro", "Maple Street Clinic", "workstation", 27, 66, 58],
    ["MS-SRV-02", "Windows Server 2022", "Maple Street Clinic", "server", 55, 77, 81],
  ];
  const ids = {};
  for (const [hostname, os, client, device_type, cpu, disk, mem] of fleet) {
    const d = await post("/v1/devices", { org_id: orgId, hostname, os, device_type, customer_id: clients[client], ip: `10.20.0.${Object.keys(ids).length + 10}` });
    ids[hostname] = d.id;
    await post(`/v1/devices/${d.id}/heartbeat`, { cpu, disk, mem, agent_version: "2.11.0" }, { "X-Agent-Token": d.device_secret, Authorization: "" });
  }
  const tickets = [
    ["Disk space low on the file server", "HL-FILES-01", "Harbor Legal", "high"],
    ["Front desk printer offline", "MS-RECEPTION", "Maple Street Clinic", "normal"],
    ["New starter needs a laptop", null, "Bluebird Dental", "low"],
    ["X-ray workstation slow to open images", "BD-XRAY-02", "Bluebird Dental", "normal"],
  ];
  for (const [title, host, client, priority] of tickets) await post("/v1/tickets", { org_id: orgId, title, priority, device_id: host ? ids[host] : null, customer_id: clients[client] });

  await post("/v1/continuum/services", { name: "Practice management", tier: "warm", rto_s: 3600, rpo_s: 86400, device_ids: [ids["BD-SRV-01"]], runbook: "Restore the database, then start the application service." });
  await post("/v1/continuum/services", { name: "File shares", rto_s: 14400, device_ids: [ids["HL-FILES-01"]] });

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.addInitScript(({ access_token, org }) => {
    localStorage.setItem("proofos_token", access_token);
    localStorage.setItem("proofos_org", String(org.id));
    localStorage.setItem("proofos_orgname", org.name);
    localStorage.setItem("proofos_nav_all", "1");
  }, session);
  await page.goto("/");
  const side = page.getByRole("complementary", { name: "Main navigation" });
  await expect(side).toBeVisible();
  const shot = async (name, file) => {
    if (name) await side.getByRole("button", { name, exact: true }).click();
    await page.waitForTimeout(1200);
    await page.screenshot({ path: `${OUT}/${file}.png` });
  };
  const guide = page.getByRole("button", { name: "Hide guide" });
  await guide.click();
  await expect(guide).toHaveCount(0);
  await shot(null, "1-overview");
  await shot("Devices", "2-devices");
  await shot("Tickets", "3-tickets");
  await shot("Proof", "4-proof");
  await expect(page.getByLabel("Compliance evidence export")).toBeVisible();
  await shot("Continuum", "5-continuum");
});
