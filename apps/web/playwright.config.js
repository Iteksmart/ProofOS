import { defineConfig } from "@playwright/test";

// 5184 and 5390 fell inside Windows reserved port ranges; override with PROOFOS_E2E_WEB_PORT if 15390 is taken.
const WEB_PORT = process.env.PROOFOS_E2E_WEB_PORT || "15390";
process.env.PROOFOS_E2E_WEB_URL = `http://127.0.0.1:${WEB_PORT}`;
const APP_URL = `http://localhost:${WEB_PORT}`; // the same server by name: browsers refuse passkeys on a bare IP address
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
    storageState: { cookies: [], origins: [process.env.PROOFOS_E2E_WEB_URL, APP_URL].map((origin) => ({ origin, localStorage: [{ name: "proofos_nav_all", value: "1" }] })) },
  },
  webServer: [
    {
      // This also empties the database. Do not reset it in a global setup: Playwright starts this server first, so that
      // deletes the database under it (Windows refuses; Linux allows it, and every test then fails).
      command: "python tests/e2e_server.py",
      cwd: fileURLToPath(new URL("../../services/api", import.meta.url)),
      url: "http://127.0.0.1:8018/health",
      env: {
        ...process.env,
        DATABASE_URL: "sqlite:///./e2e.db",
        JWT_SECRET: "e2e-secret-with-at-least-32-characters",
        PROOF_SIGNING_SEED_HEX: "00".repeat(32),
        ENV: "development",
        ALLOW_BOOTSTRAP: "true",
        WEB_URL: APP_URL, // sign-in at a provider returns here, and passkeys belong to it
        PROOFOS_PLATFORM_ADMINS: "plans-operator@e2e-test.dev",
        GOOGLE_CLIENT_ID: "",
        GOOGLE_CLIENT_SECRET: "",
      },
      reuseExistingServer: false,
      timeout: 90000,
    },
    {
      // The built files, as released: screens are separate downloads there, which the development server does not show.
      command: `npm run build -- --outDir dist-e2e --emptyOutDir && npm run preview -- --outDir dist-e2e --host 127.0.0.1 --port ${WEB_PORT} --strictPort`,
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
