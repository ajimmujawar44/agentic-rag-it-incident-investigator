import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "0.0.0.0",
    port: 5173,
    strictPort: true,
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes("/node_modules/recharts/") || id.includes("/node_modules/d3-") || id.includes("/node_modules/victory-vendor/")) {
            return "charts";
          }
          if (/\/node_modules\/(react|react-dom|react-router|react-router-dom|scheduler)\//.test(id)) {
            return "framework";
          }
          if (id.includes("/node_modules/axios/")) return "network";
        },
      },
    },
  },
  test: {
    environment: "jsdom",
    clearMocks: true,
    setupFiles: ["./src/test/setup.js"],
  },
});