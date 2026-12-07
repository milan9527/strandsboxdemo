import { chromium, expect } from "../frontend/node_modules/@playwright/test/index.mjs";
import { readFile, mkdir, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";

const root = fileURLToPath(new URL("../../", import.meta.url));
const state = JSON.parse(await readFile(path.join(root, ".local/web-deployment.json")));
const credentials = JSON.parse(await readFile(path.join(root, ".local/web-login.json")));
const output = path.join(root, ".local/unified-browser");
await mkdir(output, {recursive:true});
const browser = await chromium.launch({headless:true,
  ...(process.env.CHROMIUM_PATH ? {executablePath:process.env.CHROMIUM_PATH} : {}), args:["--no-sandbox"]});
const page = await browser.newPage({viewport:{width:1440,height:1050}});
const errors = [];
page.on("pageerror", error => errors.push(error.message));
try {
  await page.goto(state.url, {waitUntil:"networkidle"});
  await page.getByLabel("用户名",{exact:true}).fill(credentials.username);
  await page.getByLabel("密码",{exact:true}).fill(credentials.password);
  await page.getByRole("button",{name:"登录工作台",exact:true}).click();
  await expect(page.getByRole("heading",{name:"边界对比."})).toBeVisible();
  await expect(page.getByRole("button",{name:"交易演示",exact:true})).toHaveCount(0);
  const config=await(await page.request.get(state.url+"/api/config")).json();
  await expect(page.locator("[data-template-option]")).toHaveCount(config.comparison_templates.length);
  if(config.scenarios.map(s=>s.id).sort().join(",")!=="comparison,identity") throw Error("Legacy launch endpoint still exposed");
  for(const scenario of ["trade","declined","bypass","tamper","boundary"]) {
    const response=await page.request.post(state.url+"/api/runs",{headers:{Origin:state.url},data:{scenario}});
    if(response.status()!==422) throw Error("Retired trading entry remains runnable: "+scenario);
  }
  await page.getByRole("button",{name:"身份验证",exact:true}).click();
  const created=page.waitForResponse(r=>r.url().endsWith("/api/runs")&&r.request().method()==="POST");
  await page.getByRole("button",{name:"开始身份验证",exact:true}).click();
  const run=await(await created).json();
  await page.getByRole("button",{name:"边界对比",exact:true}).click();
  await expect(page.getByRole("button",{name:"开始真实模型对比",exact:true})).toBeDisabled();
  await page.getByRole("button",{name:"身份验证",exact:true}).click();
  await expect(page.locator(".identity-module")).toHaveAttribute("data-run-id",run.id);
  await expect(page.getByText("全部符合预期",{exact:true})).toBeVisible({timeout:180000});
  await expect(page.getByText("ALLOW · 200",{exact:true})).toBeVisible();
  await expect(page.getByText("DENY · 403",{exact:true})).toHaveCount(2);
  await expect(page.getByRole("button",{name:"开始身份验证",exact:true})).toBeEnabled({timeout:30000});
  const evidence=await(await page.request.get(state.url+"/api/runs/"+run.id)).json();
  if(evidence.model_calls!==0||evidence.steps.length||evidence.audit_status!=="not_applicable"||!evidence.session_stopped)
    throw Error("Identity verification unexpectedly used Box/model or failed cleanup");
  await writeFile(path.join(output,"identity.json"),JSON.stringify(evidence,null,2)+"\n");
  await page.screenshot({path:path.join(output,"identity-desktop.png"),fullPage:true});
  await page.setViewportSize({width:390,height:844});
  if(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth))throw Error("Mobile identity overflow");
  await page.getByRole("button",{name:/执行记录/}).click();
  await page.locator(`tr[data-run-id="${run.id}"]`).getByRole("button",{name:"查看",exact:true}).click();
  await expect(page.locator(".identity-module")).toHaveAttribute("data-run-id",run.id);
  await page.reload({waitUntil:"networkidle"});
  await expect(page.getByRole("heading",{name:"边界对比."})).toBeVisible();
  await page.getByRole("button",{name:"身份验证",exact:true}).click();
  await expect(page.locator(".identity-module")).toHaveAttribute("data-run-id",run.id);
  await page.getByRole("button",{name:"退出登录",exact:true}).click();
  await expect(page.getByRole("heading",{name:"进入演示工作台"})).toBeVisible();
  if(errors.length)throw Error(errors.join("; "));
  await writeFile(path.join(output,"identity-summary.json"),JSON.stringify({status:"PASS",run_id:run.id,
    checks:["unified default entry","old launch API rejected","independent IAM verification","shared concurrency lock","history and reload","390px layout","logout"],browser_errors:errors},null,2)+"\n");
  console.log("PASS unified entry and independent identity verification");
} catch(error) {
  console.error(String(error.message).replaceAll(credentials.password,"[redacted]"));
  process.exitCode=1;
} finally {await browser.close();}
if(!process.exitCode) {
  process.env.COMPARISON_TEMPLATES ||= "paper_skip";
  process.env.COMPARISON_OUTPUT ||= output;
  await import("./remote-paper-browser.mjs");
}
