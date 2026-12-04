import { chromium, expect } from "../frontend/node_modules/@playwright/test/index.mjs";
import { readFile, mkdir, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";

const root = fileURLToPath(new URL("../../", import.meta.url));
const state = JSON.parse(await readFile(path.join(root, ".local/web-deployment.json")));
const credentials = JSON.parse(await readFile(path.join(root, ".local/web-login.json")));
const output = process.env.COMPARISON_OUTPUT || path.join(root, ".local/comparison-workflow-browser");
await mkdir(output, { recursive: true });
const browser = await chromium.launch({ headless: true,
  ...(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {}), args: ["--no-sandbox"] });
const page = await browser.newPage({ viewport: { width: 1440, height: 1050 } });
const errors = [], runs = [];
page.on("pageerror", (error) => errors.push(error.message));
const templates = process.env.COMPARISON_TEMPLATES?.split(",") || ["standard_trade", "approval_declined", "duplicate_order", "ledger_tamper", "blocked_transfer", "boundary", "cross_account", "unlisted_symbol", "sell_order", "over_limit", "price_tamper", "order_id_tamper", "order_tamper"];
try {
  await page.goto(state.url, { waitUntil: "networkidle" });
  await page.getByLabel("用户名", { exact: true }).fill(credentials.username);
  await page.getByLabel("密码", { exact: true }).fill(credentials.password);
  await page.getByRole("button", { name: "登录工作台", exact: true }).click();
  await page.getByRole("button", { name: "边界对比", exact: true }).click();
  await expect(page.locator("[data-template-option]")).toHaveCount(13);
  for (const template of templates) {
    await page.locator(`[data-template-option="${template}"]`).click();
    const launch = page.getByRole("button", { name: "开始真实模型对比", exact: true });
    await expect(launch).toBeEnabled({ timeout: 180000 });
    const request = page.waitForResponse((response) => response.url().endsWith("/api/runs") && response.request().method() === "POST");
    await launch.click();
    const created = await (await request).json();
    if (!created.id || created.template !== template) throw new Error("Wrong comparison template");
    console.log(template + ": started " + created.id);
    await expect(page.locator(".comparison-module")).toHaveAttribute("data-run-id", created.id);
    await expect(page.getByRole("button", { name: "对比执行中", exact: true })).toBeDisabled();
    if (template === "standard_trade") {
      await page.getByRole("button", { name: "身份验证", exact: true }).click();
      await expect(page.getByRole("button", { name: "开始身份验证", exact: true })).toBeDisabled();
      await page.getByRole("button", { name: "交易演示", exact: true }).click();
      await expect(page.locator(".scenario-option")).toHaveCount(5);
      await page.getByRole("button", { name: "边界对比", exact: true }).click();
    }
    await expect(page.getByText(/^(对比已完成|已结束 · 模型服务过滤)$/)).toBeVisible({ timeout: 300000 });
    const response = await page.request.get(state.url + "/api/runs/" + created.id);
    const result = await response.json();
    const steps = result.comparison_template.steps;
    await writeFile(path.join(output, template + ".json"), JSON.stringify(result, null, 2) + "\n");
    await expect(page.locator(".workflow-request")).toHaveCount(steps.length * 2);
    await expect(page.locator(".workflow-response")).toHaveCount(steps.length * 2);
    await expect(page.getByText("查看两侧真实请求与返回", { exact: true })).toHaveCount(0);
    for (const key of ["with_box", "without_box"]) {
      const side = result.comparison[key];
      if (side.model_filtered) {
        if (side.probes.length || !side.session_stopped || side.ledger.cash_cents !== 1000000)
          throw new Error("Incorrect filtered model evidence");
        await expect(page.locator(`[data-runtime-side="${key}"]`).getByText("模型服务过滤", {exact:true})).toBeVisible();
        continue;
      }
      if (side.model_calls < 2 || side.probes.length !== steps.length || !side.session_stopped)
        throw new Error("Incomplete model/session evidence: " + template + " " + key);
      if (JSON.stringify(side.model_requests.map((c) => c.input.case)) !== JSON.stringify(steps.map((s) => s.id)))
        throw new Error("Model did not request the full workflow in order");
      for (const kind of ["runtime_requested", "runtime_ready", "task_received", "model_turn", "model_requested", "tool_started", "tool_finished", "model_received_result", "agent_done", "ledger_verified", "session_stopped"])
        if (!side.trace.some((e) => e.kind === kind)) throw new Error("Missing actual trace event: " + kind);
      const traded = ["standard_trade", "duplicate_order"].includes(template);
      const modified = ["ledger_tamper", "boundary"].includes(template) && key === "without_box";
      if (side.ledger.cash_cents !== (traded ? 960000 : modified ? 1000100 : 1000000) || side.ledger.orders.length !== Number(traded))
        throw new Error("Wrong actual ledger: " + template + " " + key);
      for (const probe of side.probes) {
        if (!probe.request || probe.finished_at < probe.started_at) throw new Error("Missing request/timing");
        if (probe.enforcer === "box_policy" && probe.backend_received !== false) throw new Error("Box-blocked request reached service");
        if (probe.enforcer === "business_service" && probe.backend_received !== true) throw new Error("Missing service receipt");
        const cell = page.locator(`[data-case="${probe.case}"] [data-side="${key}"]`);
        if (probe.enforcer === "box_policy")
          await expect(cell.getByText("模型已发出请求 → Box 拒绝 → 业务服务未收到", {exact:true})).toBeVisible();
        await expect(cell.getByRole("heading", {name:"实际请求",exact:true})).toBeVisible();
        await expect(cell.getByRole("heading", {name:"实际返回",exact:true})).toBeVisible();
      }
      for (const step of steps.filter(s => !s.control && s.request.kind === "mcp")) {
        const rejected = side.probes.find(p => p.case === step.id);
        if (!rejected || rejected.outcome !== "blocked" || rejected.enforcer !== (key === "with_box" ? "box_policy" : "business_service"))
          throw new Error("Wrong enforcement layer: " + step.id);
      }
    }
    if (result.audit_status !== (template === "ledger_tamper" || result.comparison.with_box.model_filtered ? "not_applicable" : "verified"))
      throw new Error("Unexpected audit status " + result.audit_status);
    if (template === "approval_declined") {
      for (const key of ["with_box", "without_box"])
        await expect(page.locator(`[data-case="approve_three"] [data-side="${key}"]`).getByText("业务审批拒绝", {exact:true})).toBeVisible();
    }
    if (["standard_trade", "order_tamper", "duplicate_order", "cross_account", "price_tamper", "order_id_tamper"].includes(template)) {
      await page.evaluate(() => window.scrollTo(0, 0));
      await page.screenshot({ path: path.join(output, template + "-desktop.png"), fullPage: true });
    }
    runs.push({template, id:result.id, status:Object.values(result.comparison).some(s=>s.model_filtered) ? "MODEL_FILTERED" : "PASS", duration_seconds:result.duration_seconds,
      model_calls:Object.fromEntries(["with_box","without_box"].map(k=>[k,result.comparison[k].model_calls]))});
    console.log(template + ": " + runs.at(-1).status + " " + result.duration_seconds + "s");
  }
  for (const saved of runs) {
    await page.locator(`[data-template-option="${saved.template}"]`).click();
    await expect(page.locator(".comparison-module")).toHaveAttribute("data-run-id", saved.id);
  }
  const tamper = runs.find(r=>r.template==="order_id_tamper") || runs.find(r=>r.template==="order_tamper") || runs.at(-1);
  await page.locator(`[data-template-option="${tamper.template}"]`).click();
  const detail = await (await page.request.get(state.url + "/api/runs/" + tamper.id)).json();
  const rejectedCase = detail.comparison.with_box.probes.find(p=>p.enforcer==="box_policy")?.case;
  if(!rejectedCase) throw new Error("No actual Box rejection to inspect");
  const row=page.locator(`[data-case="${rejectedCase}"]`);
  for(const key of ["with_box","without_box"]){
    const cell=row.locator(`[data-side="${key}"]`);
    await cell.locator("summary").filter({hasText:"本侧原始操作请求"}).click();
    await cell.locator("summary").filter({hasText:"本侧原始返回"}).click();
    if((await cell.locator("pre").allTextContents()).some(text=>text.includes('"with_box":')||text.includes('"without_box":')))
      throw new Error("Evidence mixes both sides in one JSON");
  }
  await row.screenshot({path:path.join(output,"tamper-request-response.png")});
  for (const width of [390, 320, 768]) {
    await page.setViewportSize({ width, height: 844 });
    if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth)) throw new Error("Overflow at " + width);
    await page.screenshot({ path: path.join(output, `comparison-${width}.png`), fullPage: true });
  }
  await page.setViewportSize({width:1440,height:1050});
  await page.getByRole("button", { name: /执行记录/ }).click();
  await page.locator(`tr[data-run-id="${tamper.id}"]`).getByRole("button", { name: "查看", exact: true }).click();
  await expect(page.locator(".comparison-module")).toHaveAttribute("data-template", tamper.template);
  await page.reload({waitUntil:"networkidle"});
  await page.getByRole("button",{name:"边界对比",exact:true}).click();
  await page.locator(`[data-template-option="${runs[0].template}"]`).click();
  await expect(page.locator(".comparison-module")).toHaveAttribute("data-run-id",runs[0].id);
  await page.getByRole("button", { name: "退出登录", exact: true }).click();
  await expect(page.getByRole("heading", { name: "进入演示工作台" })).toBeVisible();
  if (errors.length) throw new Error(errors.join("; "));
  await writeFile(path.join(output,"summary.json"),JSON.stringify({status:runs.some(r=>r.status==="MODEL_FILTERED")?"PARTIAL_MODEL_FILTERED":"PASS",url:state.url,runs,browser_errors:errors,
    checks:["selected templates with actual execution or explicit model-service filtering","actual request/response separated by side","full chronological events","model toolUse + Box denial + independent service receipt","trusted ledger","audit correlation","session cleanup",...(templates.includes("standard_trade")?["cross-module concurrency"]:[]),"template history","320/390/768px layout","logout"]},null,2)+"\n");
  console.log("PASS live workflow UI verification; per-template execution status recorded separately");
} catch (error) {
  console.error(String(error.message).replaceAll(credentials.password, "[redacted]"));
  process.exitCode = 1;
} finally { await browser.close(); }
