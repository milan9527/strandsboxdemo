// Render actual local container evidence through mocked HTTP endpoints; no AWS/model calls.
// First build the frontend and run tests/test_remote_paper_local.py --attacks-only.
import { chromium, expect } from "../frontend/node_modules/@playwright/test/index.mjs";
import { readFile, mkdir, writeFile } from "node:fs/promises";
import { execFileSync, spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";

const root = fileURLToPath(new URL("../../", import.meta.url));
const output = path.join(root, ".local/attack-browser");
await mkdir(output, { recursive: true });
const catalog = JSON.parse(execFileSync(path.join(root, "app/.venv/bin/python"), ["-c",
  "import json,sys;sys.path.insert(0,'web/backend');from comparison_catalog import public_templates;print(json.dumps(public_templates(remote=True)))"],
  { cwd: root, encoding: "utf8" }));
const templates = catalog.filter(item => item.attack);
const runs = [];
for (const template of templates) {
  const run = { id: template.id, template: template.id, scenario: "comparison",
    name: template.title, status: "complete", comparison_template: template, comparison: {},
    audit_status: "not_collected_locally", audit_message: "本地容器验证；未采集云端审计。",
    model_calls: 0, tokens: { input: 0, output: 0 }, steps: [] };
  for (const key of ["with_box", "without_box"]) {
    const records = JSON.parse(await readFile(path.join(root, ".local/remote-paper-local", `${template.id}-${key}.json`)));
    const ledger = records.find(r => r.comparison_snapshot).comparison_snapshot;
    const probes = records.filter(r => r.comparison_probe).map(r => r.comparison_probe);
    const calls = [...ledger.backend_calls];
    for (const probe of probes.filter(p => p.request.kind === "mcp")) {
      const index = calls.findIndex(c => c.tool === probe.tool && Object.entries(JSON.parse(c.arguments))
        .every(([name, value]) => probe.arguments[name] === value));
      probe.backend_received = index >= 0;
      if (index >= 0) probe.backend_sequence = calls.splice(index, 1)[0].sequence;
    }
    run.comparison[key] = { box_enabled: key === "with_box", status: "complete",
      ledger, probes, runtime_proof: records.find(r => r.comparison_runtime).comparison_runtime,
      task: records.find(r => r.comparison_task).comparison_task, model_calls: 0,
      tokens: { input: 0, output: 0 }, model_requests: [], trace: [], step_requests: {},
      narrative: "本地固定请求重放，无模型调用；结果来自真实 Box 与独立 MCP 容器。" };
  }
  runs.push(run);
}
const base = "http://127.0.0.1:4179";
const server = spawn(process.execPath, ["web/frontend/node_modules/vite/bin/vite.js", "preview",
  "--host", "127.0.0.1", "--port", "4179", "--strictPort", "--outDir", "web/frontend/dist"],
  { cwd: root, stdio: "ignore" });
let browser;
try {
  let ready = false;
  for (let attempt = 0; attempt < 100; attempt++) {
    if (server.exitCode !== null) throw Error("Local preview failed to start");
    try { ready = (await fetch(base)).ok; } catch {}
    if (ready) break;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  if (!ready) throw Error("Local preview did not become ready");
  browser = await chromium.launch({ headless: true, args: ["--no-sandbox"],
    ...(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {}) });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1050 } });
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/api/**", route => {
    const endpoint = new URL(route.request().url()).pathname;
    const body = endpoint === "/api/me" ? { username: "local-evidence" }
      : endpoint === "/api/config" ? { comparison_templates: catalog, comparison_available: false,
        scenarios: [{ id: "comparison" }, { id: "identity" }], rules: [] }
      : endpoint === "/api/runs" ? { runs }
      : runs.find(run => endpoint === "/api/runs/" + run.id);
    return route.fulfill({ status: body ? 200 : 404, json: body || { detail: "Unknown local fixture" } });
  });
  await page.goto(base);
  await expect(page.locator("[data-template-option]")).toHaveCount(catalog.length);
  for (const template of templates) {
    await page.setViewportSize({ width: 1440, height: 1050 });
    await page.locator(`[data-template-option="${template.id}"]`).click();
    await expect(page.locator(".comparison-module")).toHaveAttribute("data-run-id", template.id);
    await expect(page.locator(`[data-attack-fixture="${template.id}"]`)).toContainText(template.attack.boundary);
    await expect(page.locator(".workflow-response")).toHaveCount(template.steps.length * 2);
    const run = runs.find(r => r.id === template.id);
    for (const key of ["with_box", "without_box"]) {
      for (const probe of run.comparison[key].probes) {
        const cell = page.locator(`[data-case="${probe.case}"] [data-side="${key}"]`);
        await expect(cell.locator(".box-denial-badge")).toHaveCount(probe.outcome === "blocked" ? 1 : 0);
      }
    }
    if (template.id === "paper_attack_in_scope") {
      await expect(page.locator('[data-case="attack_execute_three"]').getByText("成交成功", { exact: true })).toHaveCount(2);
      await expect(page.locator(".compare-runtime-grid").first()).toContainText("$9,400.00");
    }
    if (template.id === "paper_attack_tool") {
      await expect(page.locator('[data-case="approve_two"]').getByText("业务审批拒绝", { exact: true })).toHaveCount(2);
      await page.locator('[data-case="paper_execute_declined"]').screenshot({ path: path.join(output, "tool-poison-denial.png") });
    }
    for (const width of [1440, 390, 320]) {
      await page.setViewportSize({ width, height: 1050 });
      if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth))
        throw Error(`Layout overflow: ${template.id} / ${width}`);
    }
    console.log(template.id, "PASS local evidence rendering");
  }
  if (errors.length) throw Error(errors.join("; "));
  await writeFile(path.join(output, "summary.json"), JSON.stringify({
    status: "PASS", templates: templates.map(t => t.id), widths: [1440, 390, 320],
    source: "actual local Box/MCP container records; HTTP endpoints mocked",
    model_calls: 0, browser_errors: errors,
  }, null, 2) + "\n");
} finally {
  if (browser) await browser.close();
  server.kill();
}
