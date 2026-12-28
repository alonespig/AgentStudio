import { chromium } from "playwright-core";
import crypto from "node:crypto";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";
import { preview } from "../../frontend/node_modules/vite/dist/node/index.js";

const api = process.env.E2E_API;
assert.match(api || "", /^http:\/\/127\.0\.0\.1:\d+$/);
const root = fileURLToPath(new URL("../../frontend/", import.meta.url));
const server = await preview({
  root,
  configFile: false,
  preview: {
    host: "127.0.0.1",
    port: 0,
    strictPort: true,
    proxy: { "/api": api },
  },
});
const url = server.resolvedUrls.local[0];
let browser;
try {
  browser = await chromium.launch({
    channel: process.env.E2E_BROWSER || "chrome",
    headless: true,
  });
  const errors = [];
  const page = await browser.newPage({
    viewport: { width: 1280, height: 800 },
  });
  page.setDefaultTimeout(15000);
  page.on("pageerror", (e) => errors.push(e.message));

  page.on("console", (m) => {
    if (m.type() === "error") console.error(m.text().slice(0, 80));
  });
  await page.goto(url);
  const fill = (field, value) =>
    page.locator("input[name=" + field + "]").fill(value);
  const click = (name) =>
    page.getByRole("button", { name, exact: true }).first().click();
  const shot = (name) =>
    page.screenshot({ path: "test-results/" + name + ".png" });
  const login = async (email, pw) => {
    await fill("email", email);
    await fill("password", pw);
    await click("登录");
    const pass = crypto.randomBytes(16).toString("hex");
    await fill("current", pw);
    await fill("password", pass);
    await fill("confirm", pass);
    await click("保存并进入工作台");
    await page.getByRole("heading", { name: "我的项目" }).waitFor();
  };
  await page.getByText("登录工作台").waitFor();

  await login("lead@example.com", process.env.TEMP_PASS);

  try {
    await click("新对话");
    await page.getByText("从哪里开始？").waitFor();
    await shot("home");
    await page.locator(".inputBox textarea").fill("开发前后端并新增单元测试");
    await page.locator(".autoTeam").waitFor();
    await page.locator(".inputBox textarea").fill("修复小问题");
    assert.equal(await page.locator(".autoTeam").count(), 1);
    await page
      .locator(".inputBox textarea")
      .fill("创建一个简单的 Python 入口文件");
    await page.locator(".footTools input").check();
    await page.getByTitle("发送", { exact: true }).click();
    await page.getByText("已完成", { exact: true }).waitFor();
    await page.getByTitle("文件", { exact: true }).click();
    await page.locator(".tree button").first().click();
    await page.locator(".monaco-editor").first().waitFor();
    await page.waitForTimeout(600);
    await shot("code");
    await page.locator(".view-lines").first().click();
    await page.keyboard.press("Control+End");
    await page.keyboard.insertText("# edit");
    await page.locator("[data-unsaved=true]").waitFor();
    await page.keyboard.press("Control+s");
    await page.locator("[data-unsaved=false]").waitFor();
    await page.getByTitle("分支", { exact: true }).click();
    await page.locator(".patch").waitFor();
    await shot("patch");
    await page.getByTitle("配置子模型").click();
    await page
      .locator(".harnessConfig")
      .getByText("DeepSeek Harness")
      .waitFor();
    assert.equal(await page.locator(".harnessConfig input:checked").count(), 2);
    await shot("tasks");
    await page.getByTitle("配置子模型").click();
    await page.locator(".inputBox textarea").fill("add-test");
    await page.getByTitle("发送", { exact: true }).click();
    const msg = page.locator(".message").nth(1);
    await msg
      .locator(".markdown")
      .getByText("Both files verified", { exact: true })
      .waitFor();
    if (!(await page.locator(".teamPanel").isVisible()))
      await msg.getByRole("button", { name: "查看分工" }).click();
    await page.locator(".sharedSummary").getByText("实现接口").waitFor();
    await page.getByText("contract-42", { exact: true }).first().waitFor();
    assert.equal(await page.locator(".actorLine").count(), 3);
    assert.equal(await page.locator(".mergeBanner").count(), 0);
    assert.equal(
      await page
        .getByRole("button", { name: /^(成员图|依赖图|分工)$/ })
        .count(),
      0,
    );
    await page.locator(".peerRoom button").first().click();
    await page.getByText("A1 执行记录", { exact: true }).waitFor();
    await page.locator(".actorLine").nth(2).click();
    await page.getByText("A2 执行记录", { exact: true }).waitFor();
    await page
      .locator(".actorInfo")
      .getByText(/deepseek-flash/)
      .first()
      .waitFor();
    await shot("team");
    await page
      .context()
      .grantPermissions(["clipboard-read", "clipboard-write"]);
    await msg.getByTitle("复制任务链接").click();
    const href = await page.evaluate(() => navigator.clipboard.readText());
    if (!href.startsWith(url + "#/rooms/")) throw Error("wrong url");
    await page.getByTitle("管理项目").click();
    await click("任务记录");
    const filter = page.getByLabel("按成员筛选日志");
    await filter.selectOption("A1");
    await page
      .locator(".agentBrief strong")
      .filter({ hasText: "后端开发" })
      .waitFor();
    const log = page.getByRole("log", { name: "执行日志" });
    await log.getByText(/contract-42/).waitFor();
    await filter.selectOption("A2");
    await page
      .locator(".agentBrief strong")
      .filter({ hasText: "补充测试" })
      .waitFor();
    assert.equal(await log.getByText(/contract-42/).count(), 0);
    await filter.selectOption("");
    await log.getByText(/contract-42/).waitFor();
    assert.equal(await page.locator(".agentBrief").count(), 0);
    await shot("run-members");
    await page.goto(href);
    await page.reload();
    await page
      .locator(".message")
      .nth(1)
      .locator(".markdown")
      .getByText("Both files verified")
      .waitFor();
    await page.getByTitle("文件", { exact: true }).click();
    await click("启动终端与预览");
    const cli = page.getByLabel("终端命令");
    await cli.fill("pwd");
    await cli.press("Enter");
    await page.locator(".consoleOut").getByText("console-ok").waitFor();
    await shot("terminal");
    await page.getByTitle("停止开发沙箱").click();
    await page.locator(".consoleOut").waitFor({ state: "detached" });
    await page.getByTitle("会话记忆").click();
    await page
      .getByPlaceholder("写下项目约定、排障经验或测试方法")
      .fill("项目共享测试");
    await click("添加记忆");
    await page.getByText(/置顶.*项目共享测试/).waitFor();
    await page.keyboard.press("Escape");
    await page.getByTitle("配置子模型").click();
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByTitle("收起", { exact: true }).click();
    await shot("mobile");

    assert.equal(
      await page.evaluate(() => document.documentElement.scrollWidth),
      390,
    );
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.locator(".thread button.flex").first().click();
    await page.reload();
    await page.locator(".inputBox textarea").fill("recovery-test");
    await page.locator(".footTools input").check();
    await page.getByTitle("发送", { exact: true }).click();
    await page
      .locator(".runClock")
      .getByText(/草稿已保存/)
      .waitFor();
    await page.getByTitle("暂停并保留最近草稿").click();
    await page.locator(".resumePinned").waitFor();
    await page.reload();
    await click("从草稿继续");
    await page
      .locator(".resumePinned .patch")
      .getByText(/saved = 42/)
      .waitFor();
    await shot("recover");
    await click("确认从草稿继续");
    await page
      .locator(".markdown")
      .getByText("Recovered draft", { exact: true })
      .waitFor();
    await page
      .locator(".message")
      .last()
      .getByText("已完成", { exact: true })
      .waitFor();
    const apiCall = async (suffix, body) => {
      const r = await page.request.fetch(url + "api/rooms/1" + suffix, {
        method: body ? "POST" : "GET",
        headers: { "X-Studio-Request": "1" },
        data: body,
      });
      assert.ok(r.ok(), await r.text());
      return r.json();
    };
    const main = (await apiCall("")).branches[0];
    assert.equal((await apiCall("")).branches.length, 1);
    for (const id of ["one", "two"]) {
      const row = await apiCall("/changes", {
        branch: main.name,
        head: main.head,
        action: "branch",
        value: id,
      });
      await apiCall("/changes", {
        branch: row.name,
        head: row.head,
        action: "write",
        path: "conflict.txt",
        value: id,
      });
    }
    await page.reload();
    await page.setViewportSize({ width: 390, height: 844 });
    await click("审查并合并 2 个分支");
    await page.getByText(/解决冲突 ·/).waitFor();
    await click("使用子分支版");
    await click("预览合并结果");
    await page.locator(".deliveryBody .patch").getByText(/\+two/).waitFor();
    await shot("conflict");
    await page.getByLabel("我已核对上述合并结果").check();
    await click("确认合入工作区并检查");
    await page.getByText("工作区已检查", { exact: true }).waitFor();
    const done = await apiCall("");
    assert.equal(
      done.branches.slice(-2).every((b) => b.state === "merged"),
      true,
    );
    assert.equal(
      await page.evaluate(() => document.documentElement.scrollWidth),
      390,
    );
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.locator(".inputBox textarea").fill("legacy-token-test");
    await page.locator(".footTools input").check();
    await page.getByTitle("发送", { exact: true }).click();
    await page.getByText(/主 Agent 的单次输出达到上限/).waitFor();
    await page.getByRole("button", { name: "从原版本重试" }).waitFor();
    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(
      await page.evaluate(() => document.documentElement.scrollWidth),
      390,
    );
    assert.deepEqual(errors, []);
    console.log(
      "PASS — login, edit, shared agents, board, member logs, recovery, manual merge, verification, links, mobile",
    );
  } catch (e) {
    await shot("err");
    throw e;
  }
} finally {
  await browser?.close();
  await server.close();
}
