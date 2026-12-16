import { expect, test } from "@playwright/test";

test("demo creates a correlated incident that can be investigated", async ({ page }, info) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Operations overview" })).toBeVisible();
  await page.getByRole("button", { name: "Start demo" }).click();
  await expect(page.getByLabel("Data mode")).toHaveValue("demo");
  await expect(page.getByRole("button", { name: "Run scenario" })).toBeEnabled();
  await page.getByLabel("Time window").selectOption("60");
  await expect(page.getByText("Events per 2 min")).toBeVisible();
  await page.getByLabel("Time window").selectOption("15");
  await page.getByRole("button", { name: "Run scenario" }).click();
  await expect(page.getByRole("status").filter({ hasText: "queued" })).toBeVisible();
  await expect(page.getByRole("button", { name: /Database errors.*15 signals/ })).toBeVisible({ timeout: 12_000 });
  await page.screenshot({ path: info.outputPath("overview-desktop.png"), fullPage: true });
  await page.getByRole("button", { name: /Database errors.*15 signals/ }).click();
  await expect(page.getByRole("heading", { name: "Incident timeline" })).toBeVisible();
  await expect(page.getByRole("button", { name: /SQLite database connection failed/ }).first()).toBeVisible();
  await page.getByRole("button", { name: /SQLite database connection failed/ }).first().click();
  await expect(page.getByRole("dialog", { name: "Log evidence" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Raw evidence" })).toBeVisible();
  await page.getByRole("button", { name: "Close", exact: true }).click();
  await page.getByRole("button", { name: "Investigate with AI" }).click();
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.getByText("Local analysis model unavailable")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Retrieved references" })).toBeVisible();
  await expect(page.getByText("inspect incident", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Clear incident" }).click();
  await page.getByRole("textbox", { name: "Ask a question" }).fill("How many database errors occurred?");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.getByText("10 matching log entries.", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Log explorer", exact: true }).click();
  await page.getByRole("combobox", { name: "Log severity" }).selectOption("ERROR");
  await expect(page.getByText("Order request failed").first()).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole("button", { name: "Open navigation" }).click();
  await page.getByRole("button", { name: "Overview", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Operations overview" })).toBeVisible();
  const fits = await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth);
  expect(fits).toBe(true);
  await page.screenshot({ path: info.outputPath("overview-mobile.png"), fullPage: true });
});

test("history import and replay keep historical data labelled", async ({ page }) => {
  await page.goto("/#sources");
  await page.getByLabel("Log file", { exact: true }).setInputFiles({
    name: "historical.log",
    mimeType: "text/plain",
    buffer: Buffer.from("2026-11-01T10:00:00Z INFO test: ready\n2026-11-01T10:00:02Z ERROR test: database is unavailable\n"),
  });
  await page.getByRole("button", { name: "Import logs", exact: true }).click();
  await expect(page.getByText("2 records imported.")).toBeVisible();
  await page.getByRole("button", { name: "Replay", exact: true }).click();
  await expect(page.getByLabel("Data mode")).toHaveValue("replay");
  await expect(page.getByText("Replay started.")).toBeVisible();
  await page.getByRole("button", { name: "Log explorer", exact: true }).click();
  await expect(page.getByText("database is unavailable")).toBeVisible();
});
