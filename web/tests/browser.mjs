import {
  chromium,
  expect,
} from "../frontend/node_modules/@playwright/test/index.mjs";
import { readFile, mkdir, writeFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";

const root = fileURLToPath(new URL("../../", import.meta.url));
const state = JSON.parse(
  await readFile(path.join(root, ".local/web-deployment.json")),
);
const credentials = JSON.parse(
  await readFile(path.join(root, ".local/web-login.json")),
);
const output = path.join(root, ".local/screenshots");
await mkdir(output, { recursive: true });
await mkdir(path.join(root, ".local/web-test"), { recursive: true });
const browser = await chromium.launch({
  headless: true,
  ...(process.env.CHROMIUM_PATH
    ? { executablePath: process.env.CHROMIUM_PATH }
    : {}),
  args: ["--no-sandbox"],
});
const errors = [];
const context = await browser.newContext({
  viewport: { width: 1440, height: 1050 },
});
const page = await context.newPage();
page.on("pageerror", (e) => errors.push(e.message));
try {
  await page.goto(state.url, { waitUntil: "networkidle" });
  await expect(
    page.getByRole("heading", { name: "进入演示工作台" }),
  ).toBeVisible();
  await page.screenshot({
    path: path.join(output, "login-desktop.png"),
    fullPage: true,
  });
  await page.getByLabel("用户名", { exact: true }).fill(credentials.username);
  await page.getByLabel("密码", { exact: true }).fill(credentials.password);
  await page.getByRole("button", { name: "登录工作台" }).click();
  await expect(
    page.getByRole("button", { name: "运行演示", exact: true }),
  ).toBeVisible({ timeout: 30000 });
  await page.screenshot({
    path: path.join(output, "dashboard-desktop.png"),
    fullPage: true,
  });
  await expect(page.locator(".scenario-option")).toHaveCount(5);
  await expect(page.locator(".identity-module")).toHaveCount(0);
  await page.getByRole("button", { name: "身份验证", exact: true }).click();
  await expect(page.getByRole("heading", { name: "身份验证." })).toBeVisible();
  await expect(page.locator(".scenario-panel, .metrics, .ledger-card, .audit-card")).toHaveCount(0);
  const identityResponse = page.waitForResponse((response) =>
    response.url().endsWith("/api/runs") && response.request().method() === "POST");
  await page.getByRole("button", { name: "开始身份验证", exact: true }).click();
  const identityRun = await (await identityResponse).json();
  if (!identityRun.id || identityRun.scenario !== "identity") throw new Error("Identity run was not created");
  await expect(page.locator(".identity-module")).toHaveAttribute("data-run-id", identityRun.id);
  // Navigation must not stop polling or replace trading results with identity results.
  await page.getByRole("button", { name: "交易演示", exact: true }).click();
  await expect(page.locator(".scenario-option")).toHaveCount(5);
  await expect(page.locator(".identity-module")).toHaveCount(0);
  await page.getByRole("button", { name: "身份验证", exact: true }).click();
  await expect(page.getByText("全部符合预期", { exact: true })).toBeVisible({ timeout: 180000 });
  await expect(page.getByText("ALLOW · 200", { exact: true })).toBeVisible();
  await expect(page.getByText("DENY · 403", { exact: true })).toHaveCount(2);
  await expect(page.locator(".identity-request-id code")).toHaveCount(3);
  await expect(page.getByRole("button", { name: "开始身份验证", exact: true })).toBeEnabled({ timeout: 30000 });
  await page.screenshot({ path: path.join(output, "identity-desktop.png"), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(page.getByRole("button", { name: "身份验证", exact: true })).toBeVisible();
  if (await page.evaluate(() => document.documentElement.scrollWidth > innerWidth))
    throw new Error("Identity mobile page overflows viewport");
  await page.screenshot({ path: path.join(output, "identity-mobile.png"), fullPage: true });
  await page.setViewportSize({ width: 1440, height: 1050 });
  // The browser launches one actual fixed-request scenario through the visible UI.
  await page.getByRole("button", { name: "交易演示", exact: true }).click();
  await page.getByRole("button", { name: /工具测试.*跳过审批/ }).click();
  const tradeResponse = page.waitForResponse((response) =>
    response.url().endsWith("/api/runs") && response.request().method() === "POST");
  await page.getByRole("button", { name: "运行演示", exact: true }).click();
  const tradeRun = await (await tradeResponse).json();
  if (!tradeRun.id || tradeRun.scenario !== "bypass") throw new Error("Trading run was not created");
  await page.getByRole("button", { name: "身份验证", exact: true }).click();
  await expect(page.locator(".identity-module")).toHaveAttribute("data-run-id", identityRun.id);
  await expect(page.getByText("ALLOW · 200", { exact: true })).toBeVisible();
  await expect(page.getByRole("button", { name: "开始身份验证", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "交易演示", exact: true }).click();
  await expect(page.getByText("Box 已拦截", { exact: true })).toBeVisible({
    timeout: 180000,
  });
  await expect(page.getByText("已关联", { exact: true })).toBeVisible({
    timeout: 90000,
  });
  await expect(
    page.getByRole("button", { name: "运行演示", exact: true }),
  ).toBeEnabled({ timeout: 30000 });
  await expect(page.getByText("$10,000.00", { exact: true })).toBeVisible();
  await expect(page.locator(".identity-module, .identity-evidence")).toHaveCount(0);
  await page.screenshot({
    path: path.join(output, "bypass-desktop.png"),
    fullPage: true,
  });
  await page.getByRole("button", { name: "安全边界", exact: true }).click();
  await expect(
    page.getByRole("heading", {
      name: "权限由 Box 验证，Agent 无法自行授予。",
    }),
  ).toBeVisible();
  await page.screenshot({
    path: path.join(output, "policy-desktop.png"),
    fullPage: true,
  });
  await page.getByRole("button", { name: /执行记录/ }).click();
  await expect(page.getByRole("heading", { name: "最近执行" })).toBeVisible();
  await page.locator(`tr[data-run-id="${identityRun.id}"]`).getByRole("button", { name: "查看", exact: true }).click();
  await expect(page.locator(".identity-module")).toHaveAttribute("data-run-id", identityRun.id);
  await expect(page.getByRole("heading", { name: "身份验证." })).toBeVisible();
  await page.getByRole("button", { name: /执行记录/ }).click();
  await page.locator(`tr[data-run-id="${tradeRun.id}"]`).getByRole("button", { name: "查看", exact: true }).click();
  await expect(page.getByRole("heading", { name: "交易演示." })).toBeVisible();
  await expect(page.getByText("Box 已拦截", { exact: true })).toBeVisible();
  await page.reload({ waitUntil: "networkidle" });
  await expect(page.getByText("Box 已拦截", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "身份验证", exact: true }).click();
  await expect(page.locator(".identity-module")).toHaveAttribute("data-run-id", identityRun.id);
  await page.getByRole("button", { name: "交易演示", exact: true }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({
    path: path.join(output, "dashboard-mobile.png"),
    fullPage: true,
  });
  const overflow = await page.evaluate(
    () => document.documentElement.scrollWidth > innerWidth,
  );
  if (overflow) throw new Error("Mobile page overflows viewport");
  for (const [name, item] of [["identity", identityRun], ["bypass", tradeRun]]) {
    const response = await page.request.get(state.url + "/api/runs/" + item.id);
    if (!response.ok()) throw new Error("Could not save live run evidence");
    await writeFile(
      path.join(root, `.local/web-test/identity-module-${name}.json`),
      JSON.stringify(await response.json(), null, 2) + "\n",
    );
  }
  await page.getByRole("button", { name: "退出登录", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "进入演示工作台" }),
  ).toBeVisible();
  await page.screenshot({
    path: path.join(output, "login-mobile.png"),
    fullPage: true,
  });
  if (errors.length) throw new Error("Browser errors: " + errors.join("; "));
  await writeFile(
    path.join(root, ".local/web-test/browser.json"),
    JSON.stringify(
      {
        status: "PASS",
        url: state.url,
        run_ids: { identity: identityRun.id, bypass: tradeRun.id },
        checks: [
          "login",
          "five trading scenarios without IAM cards",
          "independent identity module without trading metrics or audit",
          "actual IAM identity ALLOW 200 and two DENY 403 results",
          "three AWS request IDs",
          "switch modules during active requests without losing results",
          "shared concurrency limit across modules",
          "real UI-triggered bypass run",
          "Box denial",
          "CloudWatch correlation",
          "policy view",
          "run history",
          "history routes identity and trading runs to their respective modules",
          "reload restores each module's latest result",
          "390px mobile layout",
          "390px identity module layout",
          "logout",
        ],
        browser_errors: errors,
      },
      null,
      2,
    ) + "\n",
  );
  console.log(
    "PASS: independent identity module, actual AWS checks, trading rejection, navigation, history, mobile and logout",
  );
} catch (error) {
  // Locator errors can contain filled values; never print a login password.
  console.error(String(error.message).replaceAll(credentials.password, "[redacted]"));
  process.exitCode = 1;
} finally {
  await context.close();
  await browser.close();
}
