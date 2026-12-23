// Render saved real AWS evidence, or run the deployed backend with --live.
import { chromium, expect } from "../frontend/node_modules/@playwright/test/index.mjs";
import { readFile, mkdir, writeFile } from "node:fs/promises";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";
const root = fileURLToPath(new URL("../../", import.meta.url));
const read = async file => JSON.parse(await readFile(path.join(root, file)));
const state = await read(".local/greenlight-deployment.json");
const live = process.argv.includes("--live");
const replay = process.argv.includes("--replay");
if (replay && !live) throw Error("--replay requires --live and saved live runs");
const targetFilter = process.env.GREENLIGHT_TEST_TARGET;
const saved = [];
for (const target of ["box", "agentcore"]) for (const scenario of ["trade", "payment", "refund"])
  saved.push(await read(`${state.verification_report}/${scenario}-${target}.json`));
const base = live ? (await read(".local/web-deployment.json")).url : "http://127.0.0.1:4187";
const output = path.join(root, ".local/greenlight-browser", live ? "live" : "local");
await mkdir(output, { recursive: true });
const server = live ? null : spawn(process.execPath, ["web/frontend/node_modules/vite/bin/vite.js", "preview", "--host", "127.0.0.1",
  "--port", "4187", "--strictPort", "--outDir", "web/frontend/dist"], { cwd: root, stdio: "ignore" });
let browser;
try {
  if (server) for (let i = 0; i < 100; i++) {
    try { if ((await fetch(base)).ok) break; } catch {}
    await new Promise(resolve => setTimeout(resolve, 100));
  }
  browser = await chromium.launch({ headless: true, args: ["--no-sandbox"],
    ...(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {}) });
  const page = await browser.newPage({ viewport: { width: 1440, height: 1050 } });
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  if (!live) await page.route("**/api/**", route => {
    const endpoint = new URL(route.request().url()).pathname;
    const value = endpoint === "/api/me" ? { username: "saved-aws-evidence" }
      : endpoint === "/api/config" ? { scenarios: [{ id: "greenlight" }], comparison_templates: [], rules: [],
        greenlight_available: true, greenlight_scenarios: saved.slice(0, 3).map(r => r.greenlight.scenario) }
      : endpoint === "/api/runs" ? { runs: saved } : saved.find(r => endpoint === "/api/runs/" + r.id);
    return route.fulfill({ status: value ? 200 : 404, json: value || {} });
  });
  await page.goto(base);
  if (live) {
    const credentials = await read(".local/web-login.json");
    await page.getByLabel("用户名", { exact: true }).fill(credentials.username);
    await page.getByLabel("密码", { exact: true }).fill(credentials.password);
    await page.getByRole("button", { name: "登录工作台", exact: true }).click();
  }
  await page.getByRole("button", { name: "Greenlight", exact: true }).click();
  await expect(page.locator(".gl-choice")).toHaveCount(3);
  for (const scenario of saved.slice(0, 3).map(run => run.greenlight.scenario)) {
    await page.locator(".gl-choice").filter({ hasText: scenario.title }).click();
    await page.getByLabel("单笔上限（USD）", { exact: true }).fill("650.25");
    const expected = scenario.requirements_template.replaceAll("{limit_usd}", "650.25");
    expect(await page.locator(".gl-requirements p").textContent()).toBe(expected);
    expect(expected).not.toMatch(/approved|request_id|account_id|amount_cents|context\./);
  }
  const results = [];
  for (const original of saved.filter(r => (!live || r.template === "refund") && (!targetFilter || r.target === targetFilter))) {
    let run = original;
    if (live && replay) {
      const savedRun = JSON.parse(await readFile(path.join(output, `${original.template}-${original.target}.json`)));
      run = await (await page.request.get(base + "/api/runs/" + savedRun.id)).json();
      expect(run.status, run.error).toBe("complete");
      expect(run.limit_cents).toBe(65025);
    }
    if (live && !replay) {
      await page.getByRole("button", { name: /客户订单退款.*退款账户/ }).click();
      await page.getByRole("radio", { name: original.target === "box" ? "Strands Box" : "AgentCore Policy", exact: true }).check();
      await page.getByLabel("单笔上限（USD）", { exact: true }).fill("650.25");
      const created = page.waitForResponse(r => r.url().endsWith("/api/runs") && r.request().method() === "POST");
      await page.getByRole("button", { name: "生成、验证并应用", exact: true }).click();
      const response = await created;
      expect(response.status()).toBe(202);
      run = await response.json();
      for (let i = 0; i < 600 && ["queued", "running", "auditing"].includes(run.status); i++) {
        await new Promise(resolve => setTimeout(resolve, 5000));
        run = await (await page.request.get(base + "/api/runs/" + run.id)).json();
        if (i % 6 === 0) console.log("RUN", original.target, run.greenlight?.phase || run.status);
      }
      await writeFile(path.join(output, `${run.template}-${run.target}.json`), JSON.stringify(run, null, 2));
      expect(run.status, run.error).toBe("complete");
      expect(run.limit_cents).toBe(65025);
      await page.reload();
      await page.getByRole("button", { name: "Greenlight", exact: true }).click();
    }
    await page.getByLabel("Greenlight 执行记录", { exact: true }).selectOption(run.id);
    expect(run.greenlight.proposal.provenance.generator).toBe("AWS Greenlight for Agents");
    expect(run.greenlight.proposal.provenance.runtime_version).toBe(state.author.runtime_version);
    expect(run.greenlight.proposal.input.requirements).toBe(run.greenlight.scenario.requirements);
    expect(await page.locator(".gl-requirements p").textContent()).toBe(run.greenlight.proposal.input.requirements);
    await page.locator(".gl-requirements").screenshot({ path: path.join(output, `${run.template}-${run.target}-business.png`) });
    await expect(page.getByText(/生成来源：AWS Greenlight 官方插件/)).toBeVisible();
    await expect(page.locator(".gl-case")).toHaveCount(10);
    await expect(page.locator(".gl-call")).toHaveCount(14);
    await expect(page.locator(".gl-property")).toHaveCount(10);
    await expect(page.locator(".gl-rule")).toHaveCount(run.greenlight.proposal.policies.length);
    await expect(page.locator(".gl-call-heading .gl-denied")).toHaveCount(8);
    await expect(page.locator(".gl-call-heading .gl-pass")).toHaveCount(6);
    expect(await page.locator(".gl-business p").nth(1).textContent()).toBe(run.greenlight.task.user_message);
    for (const [index, probe] of run.greenlight.probes.entries()) {
      const call = page.locator(".gl-call").nth(index);
      expect(await call.locator(".gl-io pre").nth(0).textContent()).toBe(JSON.stringify(probe.request.arguments, null, 2));
      expect(await call.locator(".gl-io pre").nth(1).textContent()).toBe(JSON.stringify(probe.result, null, 2));
      await expect(call.locator(".gl-rule-links a")).toHaveCount(probe.policy_ids.length);
      if (probe.default_deny) await expect(call.getByText(/默认拒绝：审计确认 DENY/)).toBeVisible();
    }
    const firstLink = page.locator(".gl-rule-links a").first();
    const href = await firstLink.getAttribute("href");
    await firstLink.click();
    const rule = run.greenlight.proposal.policies.find(r => href === `#gl-rule-${r.id}`);
    expect(await page.locator(href + " > pre").textContent()).toBe(rule.statement);
    results.push({ target: run.target, scenario: run.template, status: "PASS", run_id: run.id });
    console.log("PASS", run.template, run.target, `${run.greenlight.proposal.policies.length} policies, 10 proofs, 14 request/response pairs, 8 enforced denials`);
    await page.screenshot({ path: path.join(output, `${run.template}-${run.target}.png`), fullPage: false });
  }
  for (const width of [1440, 768, 390, 320]) {
    await page.setViewportSize({ width, height: 1050 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `overflow at ${width}`).toBe(true);
    await page.screenshot({ path: path.join(output, `viewport-${width}.png`) });
    await page.locator(".gl-requirements").screenshot({ path: path.join(output, `business-viewport-${width}.png`) });
  }
  expect(errors).toEqual([]);
  await writeFile(path.join(output, "summary.json"), JSON.stringify({ status: "PASS", results, browser_errors: errors }, null, 2));
} finally { await browser?.close(); server?.kill(); }
