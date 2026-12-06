import { defineConfig } from "@playwright/test";

const ticketBaseUrl = process.env.TICKET_E2E_BASE_URL;

export default defineConfig({
  testDir: "./e2e",
  outputDir: "../output/workbench-playwright",
  use: { baseURL: ticketBaseUrl || "http://127.0.0.1:4186", viewport: { width: 1440, height: 900 } },
  webServer: ticketBaseUrl ? {
    command: "uv run --frozen --no-sync python -m tests.serve_ticket_browser",
    cwd: "..",
    url: ticketBaseUrl + "/ready",
    reuseExistingServer: false
  } : {
    command: "npm run dev -- --port 4186 --strictPort",
    url: "http://127.0.0.1:4186",
    reuseExistingServer: false
  }
});
