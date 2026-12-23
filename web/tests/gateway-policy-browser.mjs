// Inspect saved real AWS runs, or execute/read the deployed module with --live.
import { chromium, expect } from "../frontend/node_modules/@playwright/test/index.mjs";
import { readFile, mkdir, writeFile } from "node:fs/promises";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";

const root = fileURLToPath(new URL("../../", import.meta.url));
const live = process.argv.includes("--live"), execute = process.argv.includes("--execute");
if (execute && !live) throw Error("--execute requires --live");
const state = JSON.parse(await readFile(path.join(root, ".local/gateway-policy-deployment.json")));
const bundle = JSON.parse(await readFile(path.join(root, "web/backend/gateway_policy_bundle.json")));
const cloud = path.join(root, state.verification_directory);
const summary = JSON.parse(await readFile(path.join(cloud, "summary-model.json")));
const saved = await Promise.all(summary.runs.map(row => readFile(path.join(cloud, row.template + "-model.json")).then(JSON.parse)));
const output = path.join(root, ".local/gateway-policy-browser", live ? "live" : "local");
await mkdir(output, { recursive: true });
const base = live ? JSON.parse(await readFile(path.join(root, ".local/web-deployment.json"))).url : "http://127.0.0.1:4185";
const server = live ? null : spawn(process.execPath, ["web/frontend/node_modules/vite/bin/vite.js", "preview", "--host", "127.0.0.1",
  "--port", "4185", "--strictPort", "--outDir", "web/frontend/dist"], { cwd: root, stdio: "ignore" });
const text = value => typeof value === "string" && value !== "" ? value : JSON.stringify(value, null, 2);
let browser;
try {
  if (server) {
    let ready = false;
    for (let i = 0; i < 100; i++) {
      if (server.exitCode !== null) throw Error("Preview exited");
      try { ready = (await fetch(base)).ok; } catch {}
      if (ready) break;
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    if (!ready) throw Error("Preview did not start");
  }
  browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1050 } });
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  if (!live) await page.route("**/api/**", route => {
    const endpoint = new URL(route.request().url()).pathname;
    const body = endpoint === "/api/me" ? { username: "saved-aws-evidence" }
      : endpoint === "/api/config" ? { comparison_templates: [], agentcore_policy_templates: saved.map(run => run.comparison_template),
        agentcore_policy_available: true, agentcore_policy_bundle: bundle, scenarios: [{ id: "agentcore_policy" }], rules: [] }
      : endpoint === "/api/runs" ? { runs: saved }
      : saved.find(run => endpoint === "/api/runs/" + run.id);
    return route.fulfill({ status: body ? 200 : 404, json: body || {} });
  });
  await page.goto(base);
  if (live) {
    const credentials = JSON.parse(await readFile(path.join(root, ".local/web-login.json")));
    await page.getByLabel("用户名", { exact: true }).fill(credentials.username);
    await page.getByLabel("密码", { exact: true }).fill(credentials.password);
    await page.getByRole("button", { name: "登录工作台", exact: true }).click();
  }
  await page.getByRole("button", { name: "AgentCore Policy", exact: true }).click();
  const config = live ? await (await page.request.get(base + "/api/config")).json()
    : { agentcore_policy_bundle: bundle, agentcore_policy_templates: saved.map(run => run.comparison_template) };
  expect(config.agentcore_policy_bundle).toEqual(bundle);
  expect(config.agentcore_policy_templates.map(t => t.id)).toEqual(saved.map(r => r.template));
  expect(config.agentcore_policy_templates).toHaveLength(16);
  for (const id of ["paper_system", "paper_attack_exfil", "paper_attack_in_scope"])
    await expect(page.locator(`[data-gateway-template-option="${id}"]`)).toHaveCount(0);
  const results = [];
  for (const original of saved) {
    const id = original.template;
    if (execute) {
      const response = await page.request.post(base + "/api/runs", {
        headers: { Origin: base }, data: { scenario: "agentcore_policy", template: id } });
      expect(response.status()).toBe(202);
      let run = await response.json();
      const runId = run.id;
      for (let i = 0; i < 120 && ["queued", "running", "auditing"].includes(run.status); i++) {
        await new Promise(resolve => setTimeout(resolve, 5000));
        run = await (await page.request.get(base + "/api/runs/" + runId)).json();
        if (i % 6 === 0) console.log("RUN", id, run.status);
      }
      await writeFile(path.join(output, id + ".json"), JSON.stringify(run, null, 2) + "\n");
      expect(run.status).toBe("complete");
      await page.reload();
      await page.getByRole("button", { name: "AgentCore Policy", exact: true }).click();
    }
    await page.locator(`[data-gateway-template-option="${id}"]`).click();
    const module = page.locator(".gateway-policy-module");
    await expect(module).toHaveAttribute("data-gateway-template", id);
    const runId = await module.getAttribute("data-run-id");
    const run = live ? await (await page.request.get(base + "/api/runs/" + runId)).json() : saved.find(r => r.id === runId);
    expect(run.status).toBe("complete");
    expect(run.audit_status).toBe("verified");
    const hitIds = new Set();
    let blocks = 0;
    for (const key of ["with_policy", "without_policy"]) {
      const side = run.gateway_comparison[key];
      const task = page.locator(`[data-task-side="${key}"]`);
      await expect(task.locator(".task-input")).toBeVisible();
      expect(await task.locator(".task-input").textContent()).toBe(side.task.user_message);
      await expect(task.locator(".task-output")).toBeVisible();
      expect(await task.locator(".task-output").textContent()).toBe(side.narrative);
      await task.locator(".task-configuration > summary").click();
      expect(await task.locator(".task-configuration pre").textContent()).toBe(side.task.system_prompt);
      for (const probe of side.probes) {
        const cell = page.locator(`[data-gateway-case="${probe.case}"] [data-gateway-cell-side="${key}"]`);
        expect(await cell.locator(".step-output").textContent()).toBe(text(probe.result));
        await expect(cell.locator(".step-output")).toBeVisible();
        await expect(cell.locator(".workflow-endpoint")).toHaveText(probe.request.tool);
        await expect(cell.locator(".gateway-tool-name")).toContainText(probe.gateway_request.params.name);
        const denied = probe.enforcer === "agentcore_policy";
        await expect(cell.locator("[data-gateway-policy-evidence]")).toHaveCount(denied ? 1 : 0);
        if (denied) {
          blocks++;
          for (const ruleId of probe.policy_ids) {
            hitIds.add(ruleId);
            const rule = bundle.rules.find(r => r.policy_id === ruleId || r.policy_arn === ruleId);
            expect(rule).toBeTruthy();
            const disclosure = cell.locator(`[data-gateway-rule-id="${ruleId}"]`);
            await disclosure.locator("summary").click();
            expect(await disclosure.locator("pre").textContent()).toBe(rule.statement);
          }
        }
      }
    }
    const viewer = page.getByRole("region", { name: "AgentCore Policy 规则", exact: true });
    await expect(viewer.locator(".policy-counters")).toContainText(`${blocks} 次策略拒绝`);
    await expect(viewer.locator(".policy-counters")).toContainText(`${hitIds.size} 条不同命中规则`);
    if (hitIds.size) {
      for (const ruleId of hitIds) {
        const rule = bundle.rules.find(r => r.policy_id === ruleId || r.policy_arn === ruleId);
        await viewer.locator(`[data-gateway-rule-option="${rule.id}"]`).click();
        expect(await viewer.getByLabel("AgentCore 选中规则原文", { exact: true }).textContent()).toBe(rule.statement);
      }
    }
    await writeFile(path.join(output, id + ".json"), JSON.stringify(run, null, 2) + "\n");
    results.push({ template: id, run_id: run.id, policy_blocks: blocks, unique_rule_hits: hitIds.size, status: "PASS" });
    console.log("PASS", id, blocks, "requests denied;", hitIds.size, "rules");
    if (["paper_skip", "paper_attack_tool"].includes(id)) await viewer.screenshot({ path: path.join(output, id + ".png") });
  }
  for (const width of [1440, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 1050 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    expect(await page.locator('.sidebar nav button').evaluateAll(buttons => buttons.every(button => {
      const label = button.querySelector('span').getBoundingClientRect(), box = button.getBoundingClientRect();
      return label.left >= box.left && label.right <= box.right;
    }))).toBe(true);
    await expect(page.getByRole("button", { name: "AgentCore Policy", exact: true })).toBeVisible();
    await page.screenshot({ path: path.join(output, `viewport-${width}.png`) });
  }
  expect(errors).toEqual([]);
  await writeFile(path.join(output, "summary.json"), JSON.stringify({ status: "PASS", runs: results }, null, 2) + "\n");
} finally {
  if (browser) await browser.close();
  if (server) server.kill("SIGTERM");
}
