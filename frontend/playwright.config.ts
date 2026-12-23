import { defineConfig } from "@playwright/test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const storage = mkdtempSync(join(tmpdir(), "signaldeck-e2e-"));
const model = process.env.SIGNALDECK_E2E_MODEL;

export default defineConfig({
  testDir: "./e2e",
  use: { channel: "chrome", baseURL: "http://127.0.0.1:8124", viewport: { width: 1440, height: 900 } },
  webServer: {
    command: "../.venv/bin/python -m uvicorn signaldeck.app:create_app --factory --host 127.0.0.1 --port 8124 --app-dir ..",
    url: "http://127.0.0.1:8124/api/status",
    env: { SIGNALDECK_DATA: storage, SIGNALDECK_MODEL: model || "e2e-offline" },
    timeout: 20_000,
    reuseExistingServer: false,
  },
});
