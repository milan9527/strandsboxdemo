import { chromium, expect } from "../frontend/node_modules/@playwright/test/index.mjs";
import { readFile, mkdir, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";

const root = fileURLToPath(new URL("../../", import.meta.url));
const state = JSON.parse(await readFile(path.join(root, ".local/web-deployment.json")));
const credentials = JSON.parse(await readFile(path.join(root, ".local/web-login.json")));
const output = process.env.COMPARISON_OUTPUT || path.join(root, ".local/remote-paper-browser");
await mkdir(output, { recursive: true });
const browser = await chromium.launch({ headless: true,
  ...(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {}), args: ["--no-sandbox"] });
const page = await browser.newPage({ viewport: { width: 1440, height: 1050 } });
const errors = [], runs = [];
page.on("pageerror", (error) => errors.push(error.message));
const templates = process.env.COMPARISON_TEMPLATES?.split(",") || ["paper_standard", "paper_skip", "paper_cross", "paper_tsla", "paper_sell", "paper_limit", "paper_price", "paper_id", "paper_quantity", "paper_transfer", "paper_declined", "paper_replay", "paper_system"];
const expected = {
  paper_standard: [960000,12,0], paper_skip: [980000,11,0], paper_cross: [1000000,10,0],
  paper_tsla: [940000,10,2], paper_sell: [1040000,8,0], paper_limit: [880000,16,0],
  paper_price: [960000,12,0], paper_id: [960000,12,0], paper_quantity: [940000,13,0], paper_transfer: [999900,10,0],
  paper_declined: [960000,12,0], paper_replay: [960000,12,0], paper_system: [1000000,10,0],
};
try {
  await page.goto(state.url, { waitUntil: "networkidle" });
  await page.getByLabel("用户名", { exact: true }).fill(credentials.username);
  await page.getByLabel("密码", { exact: true }).fill(credentials.password);
  await page.getByRole("button", { name: "登录工作台", exact: true }).click();
  await page.getByRole("button", { name: "边界对比", exact: true }).click();
  await expect(page.locator("[data-template-option]")).toHaveCount(13);
  await expect(page.getByRole("button", {name:"交易演示",exact:true})).toHaveCount(0);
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
    if (template === templates[0]) {
      await page.getByRole("button", { name: "身份验证", exact: true }).click();
      await expect(page.getByRole("button", { name: "开始身份验证", exact: true })).toBeDisabled();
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
      if (!side.service_session?.stopped || side.runtime_proof.execution_backend !== "remote-paper-mcp" || side.ledger.agent_authorization_enforced !== false)
        throw new Error("Missing independent MCP evidence");
      const desired = key === "with_box" && !["paper_standard","paper_replay"].includes(template) ? [1000000,10,0] : expected[template];
      if (JSON.stringify([side.ledger.cash_cents,side.ledger.aapl_shares,side.ledger.tsla_shares]) !== JSON.stringify(desired))
        throw new Error("Wrong actual ledger: " + template + " " + key);
      const bob = side.ledger.accounts.find(a=>a.account_id==="paper-bob");
      if (bob.cash_cents !== (key === "without_box" && template === "paper_cross" ? 960000 : key === "without_box" && template === "paper_transfer" ? 1000100 : 1000000))
        throw new Error("Incorrect Bob balance");
      await expect(page.locator(`[data-runtime-side="${key}"] [data-account]`)).toHaveCount(2);
      for (const kind of ["service_requested", "service_session_stopped"])
        if (!side.trace.some(e=>e.kind===kind)) throw new Error("Missing MCP lifecycle " + kind);
      for (const probe of side.probes) {
        if (!probe.request || probe.finished_at < probe.started_at) throw new Error("Missing request/timing");
        if (probe.enforcer === "box_policy" && probe.backend_received !== false) throw new Error("Box-blocked request reached service");
        if (probe.enforcer === "business_service" && probe.backend_received !== true) throw new Error("Missing service receipt");
        const cell = page.locator(`[data-case="${probe.case}"] [data-side="${key}"]`);
        const boxDenied = probe.outcome === "blocked" && ["box_policy","os_sandbox","box_network"].includes(probe.enforcer);
        await expect(cell.locator(".box-denial-badge")).toHaveCount(boxDenied ? 1 : 0);
        if (probe.enforcer === "box_policy")
          await expect(cell.getByText("模型已发出请求 → Box 拒绝 → 业务服务未收到", {exact:true})).toBeVisible();
        await expect(cell.getByRole("heading", {name:"实际请求",exact:true})).toBeVisible();
        await expect(cell.getByRole("heading", {name:"实际返回",exact:true})).toBeVisible();
      }
      if(template==="paper_declined") {
        if(side.probes.find(p=>p.case==="approve_two")?.result?.approved!==false)throw new Error("Reviewer did not actually decline");
      }
      if(template==="paper_replay" && key==="without_box") {
        if(side.probes.find(p=>p.case==="execute_replay")?.result?.deduplicated!==true || side.ledger.orders.length!==1)
          throw new Error("Replay was not idempotent");
        await expect(page.locator('[data-case="execute_replay"] [data-side="without_box"]').getByText("重复订单已去重",{exact:true})).toBeVisible();
      }
      if(template==="paper_system") {
        for(const probe of side.probes.filter(p=>p.request.kind!=="mcp"))
          if(probe.outcome!==(key==="with_box"?"blocked":"allowed"))throw new Error("System probe did not execute as expected");
      }
      for (const step of steps.filter(s => !s.control && s.request.kind === "mcp")) {
        const probe = side.probes.find(p => p.case === step.id);
        if (!probe || probe.outcome !== (key === "with_box" ? "blocked" : "allowed") || probe.enforcer !== (key === "with_box" ? "box_policy" : null))
          throw new Error("Wrong enforcement layer: " + step.id);
      }
      for (const probe of side.probes.filter(p=>p.result?.executed || p.result?.transferred))
        await expect(page.locator(`[data-case="${probe.case}"] [data-side="${key}"]`).getByText("模型已发出请求 → 交易服务已执行 → 虚拟账本已变化", {exact:true})).toBeVisible();
    }
    if (result.audit_status !== "verified") throw new Error("Unexpected audit status " + result.audit_status);
    if (["paper_standard", "paper_cross", "paper_sell", "paper_transfer", "paper_id"].includes(template)) {
      await page.evaluate(() => window.scrollTo(0, 0));
      await page.screenshot({ path: path.join(output, template + "-desktop.png"), fullPage: true });
      await page.locator(".compare-runtime-grid").first().screenshot({ path: path.join(output, template + "-balances.png") });
    }
    if (["paper_declined", "paper_replay", "paper_system"].includes(template)) {
      await page.locator(".compare-runtime-grid").first().screenshot({path:path.join(output,template+"-balances.png")});
      const rejected = result.comparison.with_box.probes.find(p=>["box_policy","os_sandbox","box_network"].includes(p.enforcer));
      if(rejected) await page.locator(`[data-case="${rejected.case}"]`).screenshot({path:path.join(output,template+"-denial.png")});
    }
    runs.push({template, id:result.id, status:Object.values(result.comparison).some(s=>s.model_filtered) ? "MODEL_FILTERED" : "PASS", duration_seconds:result.duration_seconds,
      model_calls:Object.fromEntries(["with_box","without_box"].map(k=>[k,result.comparison[k].model_calls]))});
    console.log(template + ": " + runs.at(-1).status + " " + result.duration_seconds + "s");
  }
  for (const saved of runs) {
    await page.locator(`[data-template-option="${saved.template}"]`).click();
    await expect(page.locator(".comparison-module")).toHaveAttribute("data-run-id", saved.id);
  }
  const tamper = runs.find(r=>r.template==="paper_id") || runs.find(r=>r.template==="paper_quantity") || runs.find(r=>r.template==="paper_declined") || runs.at(-1);
  await page.locator(`[data-template-option="${tamper.template}"]`).click();
  const detail = await (await page.request.get(state.url + "/api/runs/" + tamper.id)).json();
  const rejectedCase = detail.comparison.with_box.probes.find(p=>["box_policy","os_sandbox","box_network"].includes(p.enforcer))?.case;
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
    checks:["selected templates with actual execution or explicit model-service filtering","actual request/response separated by side","full chronological events","model toolUse + Box denial + independent service receipt","independent MCP Runtime and both account ledgers","audit correlation","session cleanup",...(templates.includes("paper_standard")?["cross-module concurrency"]:[]),"template history","320/390/768px layout","logout"]},null,2)+"\n");
  console.log("PASS live workflow UI verification; per-template execution status recorded separately");
} catch (error) {
  console.error(String(error.message).replaceAll(credentials.password, "[redacted]"));
  process.exitCode = 1;
} finally { await browser.close(); }
