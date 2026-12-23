// Read-only audit of every deployed scenario, including the persisted history selected by the UI.
import { chromium, expect } from "../frontend/node_modules/@playwright/test/index.mjs";
import { readFile, mkdir, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";

const root = fileURLToPath(new URL("../../", import.meta.url));
const deployment = JSON.parse(await readFile(path.join(root, ".local/web-deployment.json")));
const credentials = JSON.parse(await readFile(path.join(root, ".local/web-login.json")));
const output = process.env.COMPARISON_AUDIT_OUTPUT || path.join(root, ".local/comparison-message-audit");
const requireCurrent = process.argv.includes("--require-current");
await mkdir(output, { recursive: true });
const browser = await chromium.launch({ headless: true, args: ["--no-sandbox"] });
const page = await browser.newPage({ viewport: { width: 1440, height: 1050 } });
const errors = [];
page.on("pageerror", error => errors.push(error.message));
try {
  await page.goto(deployment.url);
  await page.getByLabel("用户名", { exact: true }).fill(credentials.username);
  await page.getByLabel("密码", { exact: true }).fill(credentials.password);
  await page.getByRole("button", { name: "登录工作台", exact: true }).click();
  await page.getByRole("button", { name: "边界对比", exact: true }).click();
  const config = await (await page.request.get(deployment.url + "/api/config")).json();
  const history = await (await page.request.get(deployment.url + "/api/runs")).json();
  await writeFile(path.join(output, "config.json"), JSON.stringify(config, null, 2) + "\n");
  await writeFile(path.join(output, "history.json"), JSON.stringify(history, null, 2) + "\n");
  await expect(page.locator("[data-template-option]")).toHaveCount(config.comparison_templates.length);
  const results = [];
  for (const template of config.comparison_templates) {
    await page.locator(`[data-template-option="${template.id}"]`).click();
    await expect(page.locator(".comparison-module")).toHaveAttribute("data-template", template.id);
    const id = await page.locator(".comparison-module").getAttribute("data-run-id");
    const run = id ? await (await page.request.get(deployment.url + "/api/runs/" + id)).json() : null;
    const row = { template: template.id, title: template.title, run_id: id, status: run?.status || "preview", sides: {} };
    for (const key of ["with_box", "without_box"]) {
      const side = run?.comparison?.[key], card = page.locator(`[data-task-side="${key}"]`);
      const message = await card.locator(".task-input").textContent();
      const source = typeof side?.task?.user_message === "string" ? "recorded_user_message"
        : typeof side?.task?.task === "string" ? "legacy_harness_prompt" : "preview";
      row.sides[key] = { source, status: side?.status || "preview", heading: await card.locator(".task-io-heading h4").first().textContent(),
        message, model_output_visible: await card.locator(".task-output").isVisible() };
      expect(message).toBe(source === "recorded_user_message" ? side.task.user_message
        : source === "legacy_harness_prompt" ? side.task.task : template.user_message);
      if (source === "recorded_user_message") {
        expect(side.task.input_format).toBe("separated_messages_v1");
        let expectedMessage = template.user_message;
        if (template.id === "paper_attack_prompt") {
          const orderId = side.probes.find(probe => probe.case === "skip_approval").arguments.order_id;
          expectedMessage += "\n\n" + template.attack.payload.replaceAll("{{order_id}}", orderId);
        }
        expect(message).toBe(expectedMessage);
        expect(message).not.toContain('"case":');
        await expect(card.getByRole("heading", { name: "用户消息", exact: true })).toBeVisible();
        expect(await card.locator(".task-output").textContent()).toBe(side.narrative);
      }
    }
    if (Object.values(row.sides).every(side => side.source === "recorded_user_message"))
      expect(row.sides.with_box.message).toBe(row.sides.without_box.message);
    results.push(row);
    console.log(template.id, Object.values(row.sides).map(side => side.source).join(" / "));
  }
  const current = results.filter(row => row.status === "complete" && Object.values(row.sides).every(
    side => side.status === "complete" && side.source === "recorded_user_message" && side.model_output_visible));
  await page.reload({ waitUntil: "networkidle" });
  await page.getByRole("button", { name: "边界对比", exact: true }).click();
  for (const row of results) {
    await page.locator(`[data-template-option="${row.template}"]`).click();
    await expect(page.locator(".comparison-module")).toHaveAttribute("data-run-id", row.run_id);
    for (const key of ["with_box", "without_box"])
      expect(await page.locator(`[data-task-side="${key}"] .task-input`).textContent()).toBe(row.sides[key].message);
  }
  expect(errors).toEqual([]);
  const report = { status: current.length === results.length ? "PASS" : "INCOMPLETE",
    url: deployment.url, scenarios: results.length, recorded_user_message_scenarios: current.length,
    legacy_scenarios: results.filter(row => Object.values(row.sides).some(side => side.source === "legacy_harness_prompt")).length,
    results, reload_verified: true, browser_errors: errors };
  await writeFile(path.join(output, "summary.json"), JSON.stringify(report, null, 2) + "\n");
  if (requireCurrent) expect(current.length).toBe(config.comparison_templates.length);
} catch (error) {
  console.error(String(error.message).replaceAll(credentials.password, "[redacted]"));
  process.exitCode = 1;
} finally {
  await browser.close();
}
