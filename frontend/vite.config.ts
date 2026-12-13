import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const port = Number(process.env._FAAS_RUNTIME_PORT || 8090);
if (!Number.isInteger(port) || port < 1 || port > 65535) {
  throw new Error("Invalid _FAAS_RUNTIME_PORT");
}
const backend = `http://127.0.0.1:${port}`;

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": backend,
      "/health": backend,
      "/ready": backend,
      "/v1": backend
    }
  }
});
