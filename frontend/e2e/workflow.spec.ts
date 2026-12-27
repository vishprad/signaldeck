import { expect, test } from "@playwright/test";
import { appendFile, readFile, writeFile } from "node:fs/promises";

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
  const firstTimelineEvent = page.getByRole("button", { name: /SQLite database connection failed/ }).first();
  await firstTimelineEvent.press("Enter");
  await expect(page.getByRole("dialog", { name: "Log evidence" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Raw evidence" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Close", exact: true })).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog", { name: "Log evidence" })).toHaveCount(0);
  await expect(firstTimelineEvent).toBeFocused();
  await page.getByRole("button", { name: "Investigate with AI" }).click();
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  if (!process.env.SIGNALDECK_E2E_MODEL) {
    await expect(page.locator(".answer").getByText("Local analysis model unavailable", { exact: true })).toBeVisible();
  }
  await page.getByText("Retrieved references", { exact: false }).click();
  await expect(page.getByText("Opening a database file", { exact: true })).toBeVisible();
  await page.getByText("Execution trace", { exact: false }).click();
  await expect(page.getByText("inspect incident", { exact: true })).toBeVisible();
  await expect(page.getByRole("textbox", { name: "Ask a question" })).toBeInViewport();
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

test("live file tails recover after browser reconnect", async ({ page, context }, info) => {
  const file = info.outputPath("watched.log");
  await writeFile(file, "INFO reconnect-test: Worker ready\n");
  await page.goto("/#sources");
  await page.getByLabel("File or directory").fill(file);
  await page.getByRole("button", { name: "Add source" }).click();
  await expect(page.getByText("Log source added.")).toBeVisible();
  await expect(page.getByText("monitoring", { exact: true })).toBeVisible();
  await page.getByLabel("Data mode").selectOption("live");
  await page.getByRole("button", { name: "Log explorer", exact: true }).click();
  await expect(page.getByText("Worker ready", { exact: true })).toBeVisible();
  await expect(page.getByText("Connected", { exact: true })).toBeVisible();
  // Abort a connection attempt while allowing the page and API to stay available.
  const stream = "**/api/updates";
  await context.route(stream, route => route.abort("internetdisconnected"));
  await page.reload();
  await expect(page.getByText("Connecting", { exact: true })).toBeVisible();
  const reconnectStart = Date.now();
  await appendFile(file, "ERROR reconnect-test: Database connection failed request_id=offline-1\n");
  await expect.poll(async () => {
    const response = await page.request.get("/api/logs?mode=live&service=reconnect-test");
    return (await response.json()).length;
  }).toBe(2);
  await context.unroute(stream);
  await expect(page.getByText("Connected", { exact: true })).toBeVisible({ timeout: 8_000 });
  await page.getByLabel("Data mode").selectOption("live");
  await expect(page.getByText(/Database connection failed request_id=offline-1/)).toBeVisible();
  await appendFile(file, "INFO reconnect-test: Update received on the restored connection\n");
  await expect(page.getByText("Update received on the restored connection", { exact: true }))
    .toBeVisible({ timeout: 6_000 });
  await info.attach("reconnect-visibility", {
    body: JSON.stringify({ elapsed_ms: Date.now() - reconnectStart }), contentType: "application/json",
  });
  await expect(page.getByText("Connected", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Incidents", exact: true }).click();
  await page.getByRole("button", { name: /Database errors.*reconnect-test/ }).click();
  await expect(page.getByRole("heading", { name: "Incident timeline" })).toBeVisible();
});

test("uses the installed local model and verifies evidence-backed citations", async ({ page }, info) => {
  test.skip(!process.env.SIGNALDECK_E2E_MODEL, "Enable the installed Ollama model with SIGNALDECK_E2E_MODEL.");
  test.setTimeout(65_000);
  const status = await (await page.request.get("/api/status")).json();
  expect(status.ollama.generation).toBe(true);
  const file = info.outputPath("model-evidence.log");
  const message = "SQLite database connection failed: unable to open database file";
  await writeFile(file, `ERROR model-evidence: ${message}\n`);
  await page.goto("/#sources");
  await page.getByLabel("File or directory").fill(file);
  await page.getByRole("button", { name: "Add source" }).click();
  await expect(page.getByText("Log source added.")).toBeVisible();
  await page.getByLabel("Data mode").selectOption("live");
  await page.getByRole("button", { name: "Incidents", exact: true }).click();
  await page.getByRole("button", { name: /Database errors.*model-evidence/ }).click();
  const stored = await (await page.request.get(`/api/incidents/${new URL(page.url()).hash.split("/").at(-1)}`)).json();
  await page.getByRole("button", { name: "Investigate with AI" }).click();
  const pending = page.waitForResponse(response => response.url().endsWith("/api/assistant") &&
    response.request().method() === "POST", { timeout: 55_000 });
  const analysisStart = Date.now();
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  const answer = await (await pending).json();
  expect(answer.generation).toBe("Local Llama analysis");
  const evidence = stored.events.find((event: { message: string }) => event.message === message);
  expect(answer.analysis.summary).toContain(`“${message}” [E-${evidence.id}]`);
  expect(answer.analysis.evidence).toContain(`E-${evidence.id}`);
  expect(answer.analysis.sources).toHaveLength(1);
  const citation = answer.sources.find((source: { id: string }) => source.id === answer.analysis.sources[0]);
  expect(citation.heading).toBe("Opening a database file");
  expect(answer.analysis.next_check).toMatch(/path|parent|file exists|permissions/i);
  expect(citation.text).toContain(answer.analysis.next_check);
  await expect(page.getByRole("heading", { name: "Next check" })).toBeVisible();
  await expect(page.getByText(answer.analysis.next_check, { exact: true })).toBeVisible();
  await page.getByText("Cited IDs", { exact: true }).click();
  await expect(page.locator(".analysis-body .data-id").filter({ hasText: `E-${evidence.id}` })).toBeVisible();
  await info.attach("browser-analysis-visibility", {
    body: JSON.stringify({ elapsed_ms: Date.now() - analysisStart }), contentType: "application/json",
  });
  await page.getByText("Retrieved references", { exact: false }).click();
  await page.getByText(citation.heading, { exact: true }).click();
  await expect(page.getByRole("link", { name: "Open source" }).first()).toHaveAttribute("href", citation.url);
  await page.goto(`/#incidents/${stored.id}`);
  await expect(page.getByRole("heading", { name: "Next check" })).toBeVisible();
  await page.getByLabel("Change incident status").selectOption("investigating");
  await expect(page.getByLabel("Change incident status")).toHaveValue("investigating");
  await page.getByLabel("Change incident status").selectOption("resolved");
  await expect(page.getByLabel("Change incident status")).toHaveValue("resolved");
  const report = page.waitForEvent("download");
  await page.getByRole("link", { name: "Report", exact: true }).click();
  const localFile = await (await report).path();
  const saved = JSON.parse(await readFile(localFile!, "utf8"));
  expect(saved.status).toBe("resolved");
  expect(saved.analysis.analysis).toEqual(answer.analysis);
});

test("history import and replay keep historical data labelled", async ({ page }) => {
  await page.goto("/#sources");
  await page.getByRole("button", { name: "Import", exact: true }).click();
  await page.getByLabel("Log file", { exact: true }).setInputFiles({
    name: "historical.log",
    mimeType: "text/plain",
    buffer: Buffer.from("2026-11-01T10:00:00Z INFO test: ready\n2026-11-01T10:00:02Z ERROR test: database is unavailable\n"),
  });
  await page.getByRole("button", { name: "Import logs", exact: true }).click();
  await expect(page.getByText("2 records imported.")).toBeVisible();
  await page.getByLabel("Replay speed").selectOption("5");
  await page.getByRole("button", { name: "Replay", exact: true }).click();
  await expect(page.getByLabel("Data mode")).toHaveValue("replay");
  await expect(page.getByText("Replay started.")).toBeVisible();
  await page.getByRole("button", { name: "Log explorer", exact: true }).click();
  await expect(page.getByText("database is unavailable")).toBeVisible();
});

test("evaluation view shows the served benchmark artifacts", async ({ page }) => {
  const metrics = await (await page.request.get("/api/evaluation")).json();
  expect(metrics.ml.pre_hash_overlap.strict.full.signatures_across_partitions).toBe(0);
  await page.goto("/#evaluation");
  await expect(page.getByRole("heading", { name: "Live detection and grouping" })).toBeVisible();
  await expect(page.getByRole("row", { name: /Hadoop job · diagnostic message/ }).getByRole("cell").first())
    .toHaveText(String(metrics.live.hadoop.diagnostic_signals.true_positives));
  await expect(page.getByRole("row", { name: /OpenStack instance · any signal/ }).getByRole("cell").first())
    .toHaveText(String(metrics.live.openstack.any_observed_signal.true_positives));
  await expect(page.getByRole("row", { name: /Statistical anomalies/ }).getByRole("cell").first())
    .toHaveText(String(metrics.live.controlled.statistical_anomaly.true_positives));
  await page.getByRole("button", { name: "Benchmarks", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Hadoop job-model comparison" })).toBeVisible();
  await page.getByText("Split methodology and leakage checks", { exact: true }).click();
  await expect(page.getByText(/Strict split overlap is/)).toBeVisible();
  await page.getByRole("button", { name: "Retrieval & AI", exact: true }).click();
  await expect(page.getByText(`${metrics.investigation.queries.correct}/${metrics.investigation.queries.cases} answers correct`, { exact: false })).toBeVisible();
  await page.getByText("Local explanation checks", { exact: true }).click();
  const withRetrieval = metrics.rag.llm["With retrieval"];
  await expect(page.getByRole("row", { name: /^With retrieval/ }).getByRole("cell").nth(1))
    .toHaveText(`${withRetrieval.valid_citations}/${withRetrieval.cases}`);
  await page.getByRole("button", { name: "System", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Processing performance" })).toBeVisible();
});

test("signal drill-down opens the matching logs and inline evidence", async ({ page }, info) => {
  const file = info.outputPath("chart-evidence.log");
  const message = "Search index responded";
  await writeFile(file, `INFO chart-workflow: ${message}\n`);
  await page.goto("/#sources");
  await page.getByLabel("File or directory").fill(file);
  await page.getByRole("button", { name: "Add source" }).click();
  await expect(page.getByText("Log source added.")).toBeVisible();
  const source = page.getByRole("row").filter({ hasText: "chart-evidence" });
  await source.getByRole("button", { name: "Pause" }).click();
  await expect(source.getByRole("button", { name: "Resume" })).toBeVisible();
  await source.getByRole("button", { name: "Resume" }).click();
  await expect(source.getByRole("button", { name: "Pause" })).toBeVisible();
  await expect.poll(async () => {
    const events = await (await page.request.get("/api/logs?mode=live&service=chart-workflow")).json();
    return events.length;
  }).toBe(1);
  await page.getByLabel("Data mode").selectOption("live");
  await page.getByRole("button", { name: "Overview", exact: true }).click();
  await expect(page.getByRole("button", { name: "chart-workflow", exact: true })).toBeVisible();
  const errors = page.getByRole("button", { name: "Errors", exact: true });
  await errors.click();
  await expect(errors).toHaveAttribute("aria-pressed", "false");
  await errors.click();
  const graph = page.getByRole("button", { name: /Signal timeline/ });
  await graph.press("ArrowLeft");
  await graph.press("Enter");
  await expect(page.getByRole("heading", { name: "Log explorer" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Clear time filter" })).toBeVisible();
  await page.getByRole("button", { name: "Clear time filter" }).click();
  await page.getByLabel("Filter by service").fill("chart-workflow");
  const log = page.getByRole("row").filter({ hasText: message });
  const trigger = log.getByRole("button", { name: /Open log/ });
  await trigger.press("Enter");
  const evidence = page.getByRole("complementary", { name: "Selected log" });
  await expect(evidence).toBeFocused();
  await expect(evidence.getByRole("heading", { name: "Raw evidence" })).toBeVisible();
  await expect(evidence.getByText(`INFO chart-workflow: ${message}`, { exact: true })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(evidence).toHaveCount(0);
  await expect(trigger).toBeFocused();
  await page.setViewportSize({ width: 390, height: 844 });
  await trigger.click();
  await expect(evidence.getByRole("heading", { name: "Raw evidence" })).toBeInViewport();
  const tableFits = await log.evaluate(row => {
    const scroller = row.closest(".table-scroll")!;
    return scroller.scrollWidth <= scroller.clientWidth;
  });
  expect(tableFits).toBe(true);
});

test("theme choice applies at once and survives a reload", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await page.goto("/");
  const root = page.locator("html");
  await expect(root).toHaveAttribute("data-theme", "light");
  const theme = page.getByRole("group", { name: "Theme" });
  await theme.getByRole("button", { name: "Dark" }).click();
  await expect(root).toHaveAttribute("data-theme", "dark");
  await expect(theme.getByRole("button", { name: "Dark" })).toHaveAttribute("aria-pressed", "true");
  await page.reload();
  await expect(root).toHaveAttribute("data-theme", "dark");
  await theme.getByRole("button", { name: "Auto" }).click();
  await expect(root).toHaveAttribute("data-theme", "light");
  await page.emulateMedia({ colorScheme: "dark" });
  await expect(root).toHaveAttribute("data-theme", "dark");
});
