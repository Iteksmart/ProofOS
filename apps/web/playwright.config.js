import { defineConfig } from "@playwright/test";

// 5184 and 5390 fell inside Windows reserved port ranges; override with PROOFOS_E2E_WEB_PORT if 15390 is taken.
const WEB_PORT = process.env.PROOFOS_E2E_WEB_PORT || "15390";
process.env.PROOFOS_E2E_WEB_URL = `http://127.0.0.1:${WEB_PORT}`;
import { fileURLToPath } from "node:url";

export default defineConfig({
  testDir: "./e2e",
  timeout: 60000,
  retries: 0,
  workers: 1,
  reporter: [["list"]],
  use: {
    baseURL: process.env.PROOFOS_E2E_WEB_URL,
    trace: "on-first-retry",
    screenshot: "only-on-failure",
    reducedMotion: "reduce",
    // Tests reach every view from the sidebar, so show all tools (users start with the everyday set).
    storageState: { cookies: [], origins: [{ origin: process.env.PROOFOS_E2E_WEB_URL, localStorage: [{ name: "proofos_nav_all", value: "1" }] }] },
  },
  webServer: [
    {
      // Reset the database here and nowhere else. Playwright starts this server before any global setup, so a reset there
      // deletes the database under the running server (Windows refuses; Linux allows it, and every test then fails).
      command: "python -c \"import os; [os.remove(f) for f in ('e2e.db', 'e2e.db-journal') if os.path.exists(f)]\" && python -m uvicorn app.main:app --host 127.0.0.1 --port 8018",
      cwd: fileURLToPath(new URL("../../services/api", import.meta.url)),
      url: "http://127.0.0.1:8018/health",
      env: {
        ...process.env,
        DATABASE_URL: "sqlite:///./e2e.db",
        JWT_SECRET: "e2e-secret-with-at-least-32-characters",
        PROOF_SIGNING_SEED_HEX: "00".repeat(32),
        ENV: "development",
        ALLOW_BOOTSTRAP: "true",
        PROOFOS_PLATFORM_ADMINS: "plans-operator@e2e-test.dev",
        GOOGLE_CLIENT_ID: "",
        GOOGLE_CLIENT_SECRET: "",
      },
      reuseExistingServer: false,
      timeout: 90000,
    },
    {
      command: `npm run dev -- --host 127.0.0.1 --port ${WEB_PORT} --strictPort`,
      url: process.env.PROOFOS_E2E_WEB_URL,
      env: {
        ...process.env,
        VITE_API_URL: "",
        PROOFOS_API_PROXY_TARGET: "http://127.0.0.1:8018",
      },
      reuseExistingServer: false,
      timeout: 90000,
    },
  ],
});
