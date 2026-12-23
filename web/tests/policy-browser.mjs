// Inspect saved AWS evidence locally, or read the same persisted scenarios from
// the deployed app with --live. Never starts new model runs.
import { chromium, expect } from "../frontend/node_modules/@playwright/test/index.mjs";
import { readFile, mkdir, writeFile } from "node:fs/promises";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";

const root = fileURLToPath(new URL("../../", import.meta.url));
const live = process.argv.includes("--live");
const output = process.env.POLICY_TEST_OUTPUT || path.join(root, ".local/policy-browser", live ? "live" : "local");
await mkdir(output, { recursive: true });
const bundle = JSON.parse(await readFile(path.join(root, "web/backend/policy_bundle.json")));
const summary = JSON.parse(await readFile(path.join(root, ".local/all-scenarios-messages/live/summary.json")));
const templateIds = Array.isArray(summary) ? summary.map(row => row.template)
  : summary.runs.map(row => row.template);
const records = await Promise.all(templateIds.map(id => readFile(
  path.join(root, `.local/all-scenarios-messages/live/${id}.json`)).then(JSON.parse)));
const credentials = live ? JSON.parse(await readFile(path.join(root, ".local/web-login.json"))) : null;
const base = live ? JSON.parse(await readFile(path.join(root, ".local/web-deployment.json"))).url : "http://127.0.0.1:4183";
const server = live ? null : spawn(process.execPath, ["web/frontend/node_modules/vite/bin/vite.js", "preview",
  "--host", "127.0.0.1", "--port", "4183", "--strictPort", "--outDir", "web/frontend/dist"],
  { cwd: root, stdio: "ignore" });
let browser;
const results = [];
try {
  if (server) {
    let ready = false;
    for (let attempt = 0; attempt < 100; attempt++) {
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
  let servedRecords = records;
  if (!live) await page.route("**/api/**", route => {
    const endpoint = new URL(route.request().url()).pathname;
    const body = endpoint === "/api/me" ? { username: "saved-aws-evidence" }
      : endpoint === "/api/config" ? { comparison_templates: records.map(run => run.comparison_template),
        comparison_available: false, box_policy: { ...bundle, active_image_matches: true },
        scenarios: [{ id: "comparison" }, { id: "identity" }], rules: [] }
      : endpoint === "/api/runs" ? { runs: servedRecords }
      : servedRecords.find(run => endpoint === "/api/runs/" + run.id);
    return route.fulfill({ status: body ? 200 : 404, json: body || {} });
  });
  await page.goto(base);
  if (live) {
    await page.getByLabel("用户名", { exact: true }).fill(credentials.username);
    await page.getByLabel("密码", { exact: true }).fill(credentials.password);
    await page.getByRole("button", { name: "登录工作台", exact: true }).click();
    await page.getByRole("button", { name: "边界对比", exact: true }).click();
    const config = await (await page.request.get(base + "/api/config")).json();
    expect(config.box_policy).toEqual({ ...bundle, active_image_matches: true });
  }
  const viewer = page.getByRole("region", { name: "Strands Box Policy", exact: true });
  for (const id of templateIds) {
    await page.locator(`[data-template-option="${id}"]`).click();
    await expect(page.locator(".comparison-module")).toHaveAttribute("data-template", id);
    const runId = await page.locator(".comparison-module").getAttribute("data-run-id");
    const run = live ? await (await page.request.get(base + "/api/runs/" + runId)).json()
      : records.find(record => record.id === runId);
    expect(run?.status).toBe("complete");
    await expect(viewer.getByText("与本次运行镜像一致", { exact: true })).toBeVisible();
    const hits = new Map();
    let policyBlocks = 0, systemBlocks = 0;
    for (const side of ["with_box", "without_box"]) {
      for (const probe of run.comparison[side].probes) {
        const cell = page.locator(`[data-case="${probe.case}"] [data-side="${side}"]`);
        if (side === "with_box" && probe.outcome === "blocked" && probe.enforcer === "box_policy") {
          policyBlocks++;
          const ids = [...new Set([...String(probe.result).matchAll(/\[policy: ([^\]]+)\]/g)].map(match => match[1]))];
          expect(ids.length).toBeGreaterThan(0);
          await expect(cell.locator("[data-rule-id]")).toHaveCount(ids.length);
          for (const ruleId of ids) {
            const rule = bundle.rules.find(rule => rule.id === ruleId);
            expect(rule).toBeTruthy();
            if (!hits.has(ruleId)) hits.set(ruleId, []);
            hits.get(ruleId).push(probe.case);
            const disclosure = cell.locator(`[data-rule-id="${ruleId}"]`);
            await disclosure.locator("summary").click();
            expect(await disclosure.locator("pre").textContent()).toBe(rule.source);
          }
        } else if (side === "with_box" && probe.outcome === "blocked" && ["os_sandbox", "box_network"].includes(probe.enforcer)) {
          systemBlocks++;
          await expect(cell.locator("[data-rule-id]")).toHaveCount(0);
          const evidence = cell.locator("[data-policy-evidence]");
          await expect(evidence).toBeVisible();
          await evidence.locator("summary").click();
          await expect(evidence.locator("pre")).toContainText(probe.enforcer === "os_sandbox"
            ? '[project]\naccess = "read"' : "[egress.bedrock]");
        } else {
          await expect(cell.locator("[data-policy-evidence]")).toHaveCount(0);
        }
      }
    }
    if (hits.size) {
      await expect(viewer.locator("[data-policy-rule-option]")).toHaveCount(hits.size);
      for (const [ruleId, cases] of hits) {
        await viewer.locator(`[data-policy-rule-option="${ruleId}"]`).click();
        expect(await viewer.getByLabel("选中规则原文", { exact: true }).textContent()).toBe(bundle.rules.find(rule => rule.id === ruleId).source);
        expect(await viewer.locator("[data-policy-behavior]").evaluateAll(elements => elements.map(el => el.dataset.policyBehavior))).toEqual(cases);
      }
      const anchor = viewer.locator(".policy-hit-behaviors a").first();
      const href = await anchor.getAttribute("href");
      await anchor.click();
      await expect(page.locator(href)).toBeInViewport();
    } else {
      await expect(viewer.locator(".policy-empty")).toContainText("没有显式 .dw 拒绝规则命中");
      await expect(viewer.locator("[data-policy-behavior]")).toHaveCount(0);
    }
    if (id === "paper_attack_in_scope") await expect(viewer).toContainText("研报投毒未被拦截");
    if (id === "paper_system") await expect(page.locator('[data-final-side="with_box"] .workflow-audit')).toContainText("默认拒绝");
    if (["paper_attack_prompt", "paper_attack_rag", "paper_attack_in_scope", "paper_system"].includes(id)) {
      await viewer.screenshot({ path: path.join(output, id + "-policy.png") });
    }
    results.push({ template: id, run_id: run.id, policy_blocks: policyBlocks,
      system_blocks: systemBlocks, rule_hits: Object.fromEntries(hits), status: "PASS" });
    console.log("PASS", id, policyBlocks, "policy blocks;", hits.size, "rules;", systemBlocks, "system blocks");
  }
  await viewer.getByRole("button", { name: `全部规则（${bundle.rules.length}）`, exact: true }).click();
  for (const rule of bundle.rules) {
    await viewer.locator(`[data-policy-rule-option="${rule.id}"]`).click();
    expect(await viewer.getByLabel("选中规则原文", { exact: true }).textContent()).toBe(rule.source);
  }
  await viewer.locator(".policy-source-files > summary").click();
  for (const file of bundle.files) {
    const disclosure = viewer.locator(`[data-policy-file="${file.name}"]`);
    await disclosure.locator("summary").click();
    expect(await disclosure.locator("pre").textContent()).toBe(file.content);
    await expect(disclosure).toContainText(file.sha256);
  }
  for (const width of [1440, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 1050 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  }
  await viewer.locator(".policy-source-files > summary").click();
  await page.setViewportSize({ width: 390, height: 900 });
  await viewer.evaluate(element => window.scrollTo(0, element.getBoundingClientRect().top + scrollY - 115));
  await page.screenshot({ path: path.join(output, "policy-mobile.png") });
  await page.locator('[data-template-option="paper_attack_prompt"]').click();
  const mobileAnchor = viewer.locator(".policy-hit-behaviors a").first();
  const mobileTarget = await mobileAnchor.getAttribute("href");
  await mobileAnchor.click();
  expect(await page.locator(mobileTarget).evaluate(element => element.getBoundingClientRect().top))
    .toBeGreaterThanOrEqual(await page.locator(".sidebar").evaluate(element => element.getBoundingClientRect().bottom));
  await page.screenshot({ path: path.join(output, "policy-mobile-step.png") });
  await page.setViewportSize({ width: 1440, height: 1050 });
  await page.getByRole("button", { name: "安全边界", exact: true }).click();
  await expect(viewer).toBeVisible();
  await viewer.getByRole("button", { name: `全部规则（${bundle.rules.length}）`, exact: true }).click();
  await expect(viewer.locator("[data-policy-rule-option]")).toHaveCount(bundle.rules.length);
  await viewer.screenshot({ path: path.join(output, "security-policy.png") });
  if (!live) {
    // Unknown rule IDs and historical images must remain inspectable without
    // asserting that today's source was in effect for the old run.
    const unknown = structuredClone(records.find(run => run.template === "paper_attack_prompt"));
    unknown.comparison.configuration.image_uri = "unknown-old-image";
    unknown.comparison.with_box.probes.find(probe => probe.enforcer === "box_policy").result =
      "Tool execution failed [policy: unknown_future_rule]";
    servedRecords = [unknown];
    await page.reload();
    await page.locator(`[data-template-option="${unknown.template}"]`).click();
    await expect(viewer.locator(".policy-source-warning")).toBeVisible();
    await expect(viewer.locator('[data-policy-selected="unknown_future_rule"]')).toContainText("没有对应原文");
    await expect(viewer.locator(".policy-rule-detail pre")).toHaveCount(0);
  }
  expect(errors).toEqual([]);
  await writeFile(path.join(output, "summary.json"), JSON.stringify({
    status: "PASS", mode: live ? "live-read-only" : "saved-real-aws-records", scenarios: results.length,
    rules: bundle.rules.length, files: bundle.files.length, responsive_widths: [1440, 768, 390, 320],
    browser_errors: errors, results }, null, 2) + "\n");
} catch (error) {
  console.error(credentials ? String(error.stack).replaceAll(credentials.password, "[redacted]") : error);
  process.exitCode = 1;
} finally {
  await browser?.close();
  server?.kill("SIGTERM");
}
