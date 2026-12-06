import react from "@vitejs/plugin-react";
import type { ProxyOptions } from "vite";
import { defineConfig } from "vitest/config";

/** Keep the browser Host and Origin so owner mutations are not 403 in dev. */
const apiProxy: ProxyOptions = {
  target: "http://127.0.0.1:8000",
  changeOrigin: false,
  configure(proxy) {
    proxy.on("proxyReq", (proxyReq, req) => {
      const host = req.headers.host;
      const origin = req.headers.origin;
      if (typeof host === "string") {
        proxyReq.setHeader("host", host);
      }
      if (typeof origin === "string") {
        proxyReq.setHeader("origin", origin);
      }
    });
  },
};

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": apiProxy,
      "/health": apiProxy,
    },
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    exclude: ["**/node_modules/**", "**/dist/**", "**/e2e/**"],
  },
});
