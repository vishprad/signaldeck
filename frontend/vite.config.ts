import { defineConfig } from "vitest/config";

export default defineConfig({
  server: { proxy: { "/api": { target: "http://127.0.0.1:8123", changeOrigin: true } } },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    restoreMocks: true,
  },
});
