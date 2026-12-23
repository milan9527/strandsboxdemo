// UI regression using saved real AWS records plus explicitly synthetic lifecycle fixtures.
// Requires a frontend build and saved cloud records (COMPARISON_EVIDENCE_VERSION).
import { chromium, expect } from "../frontend/node_modules/@playwright/test/index.mjs";
import { readFile, mkdir, writeFile } from "node:fs/promises";
import { execFileSync, spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";

const root = fileURLToPath(new URL("../../", import.meta.url));
const output = process.env.COMPARISON_IO_OUTPUT || path.join(root, ".local/comparison-io-browser");
const version = process.env.COMPARISON_EVIDENCE_VERSION || "v9-9";
await mkdir(output, { recursive: true });
const { catalog, runs } = JSON.parse(execFileSync(path.join(root, "app/.venv/bin/python"), ["-c", `
import json, os, pathlib, sys
sys.path.insert(0, 'web/backend')
from comparison_catalog import public_templates
from comparisons import consume
catalog = public_templates(remote=True)
runs = []
for template in catalog:
    run = dict(id=template['id'], template=template['id'], scenario='comparison',
               name=template['title'], status='complete', comparison_template=template,
               comparison={}, model_calls=0, tokens=dict(input=0, output=0), steps=[])
    for key in ('with_box', 'without_box'):
        records = json.loads(pathlib.Path('.local/remote-paper-cloud', os.environ.get('COMPARISON_EVIDENCE_VERSION', 'v9-9'),
            template['id'] + '-model-' + key, 'events.json').read_text())
        os.environ['TRADING_MCP_ARN'] = next(r['comparison_service_requested']['runtime_arn']
            for r in records if 'comparison_service_requested' in r)
        side = dict(box_enabled=key=='with_box', status='complete', template=template['id'],
                    probes=[], requested_cases=[], narrative='', model_calls=0,
                    tokens=dict(input=0, output=0), trace=[], step_requests={}, model_requests=[])
        for record in records:
            consume(side, record)
        assert side.get('agent_done') and len(side['probes']) == len(template['steps'])
        run['comparison'][key] = side
        run['model_calls'] += side['model_calls']
    runs.append(run)
print(json.dumps(dict(catalog=catalog, runs=runs)))
`], { cwd: root, encoding: "utf8", maxBuffer: 32 * 1024 * 1024 }));
const keys = ["with_box", "without_box"];
const valueText = value => typeof value === "string" && value !== "" ? value : JSON.stringify(value, null, 2);
const base = "http://127.0.0.1:4181";
const server = spawn(process.execPath, ["web/frontend/node_modules/vite/bin/vite.js", "preview",
  "--host", "127.0.0.1", "--port", "4181", "--strictPort", "--outDir", "web/frontend/dist"],
  { cwd: root, stdio: "ignore" });
let browser, servedRuns = runs;
const states = [];
try {
  let ready = false;
  for (let attempt = 0; attempt < 100; attempt++) {
    if (server.exitCode !== null) throw Error("Preview failed to start");
    try { ready = (await fetch(base)).ok; } catch {}
    if (ready) break;
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  if (!ready) throw Error("Preview did not become ready");
  browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1050 } });
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  await page.route("**/api/**", route => {
    const endpoint = new URL(route.request().url()).pathname;
    const body = endpoint === "/api/me" ? { username: "saved-aws-evidence" }
      : endpoint === "/api/config" ? { comparison_templates: catalog, comparison_available: false,
        scenarios: [{ id: "comparison" }, { id: "identity" }], rules: [] }
      : endpoint === "/api/runs" ? { runs: servedRuns }
      : servedRuns.find(run => endpoint === "/api/runs/" + run.id);
    return route.fulfill({ status: body ? 200 : 404, json: body || {} });
  });
  async function exactVisible(locator, expected) {
    await expect(locator).toBeVisible();
    expect(await locator.textContent()).toBe(expected);
    expect(await locator.evaluate(el => Boolean(el.closest("details:not([open])")))).toBe(false);
  }
  async function responsive() {
    for (const width of [1440, 768, 390, 320]) {
      await page.setViewportSize({ width, height: 1050 });
      expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    }
    await page.setViewportSize({ width: 1440, height: 1050 });
  }
  await page.goto(base);
  for (const run of runs) {
    await page.locator(`[data-template-option="${run.template}"]`).click();
    if (!run.comparison.with_box.task.user_message) {
      await expect(page.locator(".comparison-module")).toHaveAttribute("data-run-id", "");
      for (const key of keys)
        await exactVisible(page.locator(`[data-task-side="${key}"] .task-input`), run.comparison_template.user_message);
      await expect(page.locator(".task-output")).toHaveCount(0);
      await page.getByRole("button", { name: "查看旧版执行记录", exact: true }).click();
    }
    await expect(page.locator(".comparison-module")).toHaveAttribute("data-run-id", run.id);
    for (const key of keys) {
      const side = run.comparison[key], card = page.locator(`[data-task-side="${key}"]`);
      await exactVisible(card.locator(".task-input"), side.task.user_message ?? side.task.task);
      if (side.task.user_message) {
        await expect(card.getByText("本轮实际发送 · 预设场景", { exact: true })).toBeVisible();
        await expect(card.locator(".task-configuration pre")).not.toBeVisible();
        await card.locator(".task-configuration summary").click();
        await exactVisible(card.locator(".task-configuration pre"), side.task.system_prompt);
        await card.locator(".task-configuration summary").click();
      } else {
        await expect(card.getByText("旧版测试指令 · 非用户原话", { exact: true })).toBeVisible();
      }
      await exactVisible(card.locator(".task-output"), side.narrative);
      for (const probe of side.probes) {
        const cell = page.locator(`[data-case="${probe.case}"] [data-side="${key}"]`);
        await expect(cell.getByRole("heading", { name: "实际请求", exact: true })).toBeVisible();
        const result = cell.locator(".step-output");
        if (Object.hasOwn(probe, "result")) await exactVisible(result, valueText(probe.result));
        else {
          await expect(result).toBeVisible();
          const evidence = JSON.parse(await result.textContent());
          expect(evidence.outcome).toBe(probe.outcome);
          for (const field of ["enforcer", "errno", "http_status", "path_accessible", "contents_read"])
            if (Object.hasOwn(probe, field)) expect(evidence[field]).toEqual(probe[field]);
        }
      }
    }
    if (run.comparison_template.attack)
      await exactVisible(page.getByLabel("固定攻击样本", { exact: true }), run.comparison_template.attack.payload);
    await responsive();
    if (run.template === "paper_attack_tool") {
      await page.locator(".comparison-task-io").screenshot({ path: path.join(output, "task-input-output.png") });
      await page.locator('[data-case="approve_two"]').screenshot({ path: path.join(output, "poisoned-tool-output.png") });
    }
    console.log(run.template, "PASS visible actual task/step input and output");
  }
  if (runs.every(run => run.comparison.with_box.task.user_message)) {
    // Newer legacy records must not override an older run that recorded a real user message.
    const current = runs.filter(run => ["paper_standard", "paper_attack_rag", "paper_attack_tool"].includes(run.template))
      .map(run => ({ ...structuredClone(run), id: "current-" + run.template }));
    const legacy = structuredClone(runs);
    for (const run of legacy) {
      run.id = "legacy-" + run.template;
      delete run.comparison_template.user_message;
      for (const key of keys) {
        const events = JSON.parse(await readFile(path.join(root, ".local/remote-paper-cloud/v9-9",
          `${run.template}-model-${key}/events.json`)));
        run.comparison[key].task = events.find(record => record.comparison_task).comparison_task;
      }
    }
    servedRuns = [...legacy, ...current];
    await page.reload();
    await expect(page.locator(".comparison-module")).toHaveAttribute("data-run-id", current[0].id);
    for (const template of catalog) {
      await page.locator(`[data-template-option="${template.id}"]`).click();
      const latest = current.find(run => run.template === template.id);
      await expect(page.locator(".comparison-module")).toHaveAttribute("data-run-id", latest?.id || "");
      for (const key of keys)
        await exactVisible(page.locator(`[data-task-side="${key}"] .task-input`),
          latest?.comparison[key].task.user_message || template.user_message);
      await expect(page.getByText("旧版测试指令 · 非用户原话", { exact: true })).toHaveCount(0);
      if (!latest) {
        await expect(page.locator(".task-output")).toHaveCount(0);
        await page.getByRole("button", { name: "查看旧版执行记录", exact: true }).click();
        await expect(page.locator(".comparison-module")).toHaveAttribute("data-run-id", "legacy-" + template.id);
        await expect(page.getByText("旧版测试指令 · 非用户原话", { exact: true })).toHaveCount(2);
        await page.locator(`[data-template-option="${template.id}"]`).click();
        await expect(page.locator(".comparison-module")).toHaveAttribute("data-run-id", "");
        await expect(page.locator(".task-output")).toHaveCount(0);
      }
    }
    // The history table must still open the original record even when a newer format exists.
    await page.getByRole("button", { name: /^执行记录/ }).click();
    await page.locator('tr[data-run-id="legacy-paper_standard"]').getByRole("button", { name: "查看", exact: true }).click();
    await expect(page.getByText("旧版测试指令 · 非用户原话", { exact: true })).toHaveCount(2);
    await page.locator('[data-template-option="paper_standard"]').click();
    await expect(page.locator(".comparison-module")).toHaveAttribute("data-run-id", "current-paper_standard");
    states.push("mixed-history-all-19-scenarios-and-explicit-legacy-selection");
  }
  async function fixture(name, mutate) {
    const run = structuredClone(runs.find(run => run.template === "paper_attack_tool"));
    run.id = "synthetic-" + name;
    mutate(run);
    servedRuns = [run];
    await page.reload();
    await page.locator(`[data-template-option="${run.template}"]`).click();
    if (await page.getByRole("button", { name: "查看旧版执行记录", exact: true }).isVisible())
      await page.getByRole("button", { name: "查看旧版执行记录", exact: true }).click();
    await expect(page.locator(".comparison-module")).toHaveAttribute("data-run-id", run.id);
    states.push(name);
    return run;
  }
  servedRuns = [];
  await page.reload();
  await expect(page.getByText("尚未运行，暂无输出", { exact: true })).toHaveCount(2);
  await expect(page.locator(".step-output")).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "计划输入（尚未调用）" })).toHaveCount(catalog[0].steps.length * 2);
  for (const template of catalog) {
    await page.locator(`[data-template-option="${template.id}"]`).click();
    for (const key of keys)
      await exactVisible(page.locator(`[data-task-side="${key}"] .task-input`), template.user_message);
  }
  states.push("not-started");
  await fixture("separated-user-and-system", run => {
    for (const key of keys) {
      run.comparison[key].task.user_message = run.comparison_template.user_message;
      run.comparison[key].task.system_prompt = "合成 UI 状态：固定步骤仅在系统配置中";
    }
  });
  for (const key of keys) {
    const card = page.locator(`[data-task-side="${key}"]`);
    await exactVisible(card.locator(".task-input"), catalog.find(t => t.id === "paper_attack_tool").user_message);
    await expect(card.locator(".task-configuration pre")).not.toBeVisible();
    await card.locator(".task-configuration summary").click();
    await exactVisible(card.locator(".task-configuration pre"), "合成 UI 状态：固定步骤仅在系统配置中");
  }
  await fixture("queued", run => {
    run.status = "queued";
    for (const key of keys) run.comparison[key] = { status: "queued", probes: [] };
  });
  await expect(page.getByText("等待模型输出", { exact: true })).toHaveCount(2);
  await expect(page.locator(".step-output")).toHaveCount(0);
  await fixture("streaming", run => {
    run.status = "running";
    run.comparison.with_box.status = "running";
    run.comparison.with_box.narrative = "正在读取审批结果…";
    run.comparison.with_box.probes = run.comparison.with_box.probes.slice(0, 1);
    run.comparison.with_box.step_requests = {};
  });
  await exactVisible(page.locator('[data-task-side="with_box"] .task-output'), "正在读取审批结果…");
  await expect(page.locator('[data-task-side="without_box"]').getByText("最终输出", { exact: true })).toBeVisible();
  await expect(page.locator('[data-case="approve_two"] [data-side="with_box"] .step-output')).toHaveCount(0);
  await fixture("failed-and-filtered", run => {
    run.status = "failed";
    run.comparison.with_box = { status: "failed", probes: [], narrative: "失败前收到的文字", error: "模拟连接中断" };
    run.comparison.without_box = { status: "filtered", probes: [], model_filtered: true };
  });
  await exactVisible(page.locator('[data-task-side="with_box"] .task-output'), "失败前收到的文字");
  await expect(page.getByText("执行失败，未取得完整模型输出", { exact: true })).toBeVisible();
  await expect(page.getByText("模型服务过滤，未取得完整模型输出", { exact: true })).toBeVisible();
  await expect(page.locator(".step-output, .box-denial-badge")).toHaveCount(0);
  await fixture("legacy-missing-task-and-output", run => {
    for (const key of keys) {
      delete run.comparison[key].task;
      run.comparison[key].narrative = "";
    }
  });
  await expect(page.getByText("此记录未保存实际任务输入。", { exact: true })).toHaveCount(2);
  await expect(page.getByText("本次运行未记录模型文字输出", { exact: true })).toHaveCount(2);
  await fixture("fixed-no-model", run => {
    for (const key of keys) run.comparison[key].task.execution_mode = "fixed";
  });
  await expect(page.getByText("固定步骤执行，无模型输出", { exact: true })).toHaveCount(2);
  await expect(page.locator(".task-output")).toHaveCount(0);
  const malicious = '<script>window.injected=true</script><img src=x onerror="window.injected=true">' + "长".repeat(3000);
  const scalarRun = await fixture("literal-text-and-falsy-results", run => {
    for (const key of keys) {
      run.comparison[key].task.task = malicious;
      run.comparison[key].task.user_message = malicious;
      run.comparison[key].narrative = malicious;
      run.comparison[key].probes.forEach((probe, index) => {
        probe.result = [false, 0, "", null, { literal: malicious }][index];
      });
    }
  });
  for (const key of keys) {
    await exactVisible(page.locator(`[data-task-side="${key}"] .task-input`), malicious);
    await exactVisible(page.locator(`[data-task-side="${key}"] .task-output`), malicious);
    for (const probe of scalarRun.comparison[key].probes)
      await exactVisible(page.locator(`[data-case="${probe.case}"] [data-side="${key}"] .step-output`), valueText(probe.result));
  }
  expect(await page.evaluate(() => window.injected)).toBeUndefined();
  await expect(page.locator(".comparison-value script, .comparison-value img")).toHaveCount(0);
  await responsive();
  expect(errors).toEqual([]);
  await writeFile(path.join(output, "summary.json"), JSON.stringify({
    status: "PASS", templates: runs.map(run => run.template), sides: 38,
    steps: runs.reduce((sum, run) => sum + keys.reduce((n, key) => n + run.comparison[key].probes.length, 0), 0),
    source: `saved real AWS ${version} model records rendered via mocked HTTP; no new model calls`,
    synthetic_ui_states: states, widths: [1440, 768, 390, 320], browser_errors: errors,
  }, null, 2) + "\n");
  console.log("PASS all task/step IO and synthetic lifecycle fixtures");
} finally {
  if (browser) await browser.close();
  server.kill();
}
