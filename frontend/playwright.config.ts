import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  outputDir: "../output/workbench-playwright",
  use: { baseURL: "http://127.0.0.1:4186", viewport: { width: 1440, height: 900 } },
  webServer: {
    command: "npm run dev -- --port 4186 --strictPort",
    url: "http://127.0.0.1:4186",
    reuseExistingServer: false
  }
});
