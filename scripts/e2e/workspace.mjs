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
    assert.equal(await page.locator(".autoTeam").count(), 0);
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
    await page.keyboard.press("Control+s");
    await page.locator("[data-unsaved=false]").waitFor();
    await page.getByTitle("分支", { exact: true }).click();
    await page.locator(".patch").waitFor();
    await shot("patch");
    await page.getByTitle("手动创建子任务").click();
    await page.locator(".job input").first().fill("编写接口");
    await page
      .locator(".job textarea")
      .first()
      .fill("实现 FastAPI 的路由并编写测试");
    await click("添加子任务");
    await page
      .locator(".job")
      .nth(1)
      .getByPlaceholder("子任务名称")
      .fill("测试");
    await page.locator(".job").nth(1).locator("textarea").fill("add-test");
    await page.getByLabel("子任务引擎").nth(1).selectOption("pi");
    await shot("tasks");
    await page.locator(".inputBox textarea").fill("为 Python 项目实现功能");
    await page.getByTitle("发送", { exact: true }).click();
    await page
      .locator(".message")
      .nth(1)
      .getByText("已完成", { exact: true })
      .waitFor();
    await page.waitForTimeout(500);
    if (!(await page.locator(".teamPanel").isVisible()))
      await page.getByTitle("协作", { exact: true }).click();
    await page.locator(".teamPanel").waitFor();
    await page.locator(".peerRoom").getByText("contract-42").waitFor();
    await shot("collaboration");
    await page.locator(".actorLine").nth(1).click();
    await click("查看补丁");
    await page.locator(".actorInfo .patch").waitFor();
    await click("依赖图");
    await page.locator(".react-flow").waitFor();
    await page
      .locator(".teamPanel")
      .getByRole("button", { name: "分工", exact: true })
      .click();
    await page.getByText("主审通过 · 2 个分支").waitFor();
    await page.getByTitle("收起", { exact: true }).click();
    await page.getByRole("button", { name: "审查并合并 2 个分支" }).waitFor();
    await shot("delivery");
    await click("审查并合并 2 个分支");
    assert(
      await page
        .getByRole("button", { name: "确认合入工作区并检查" })
        .isDisabled(),
    );
    await page.locator(".deliveryBody input[type=checkbox]").check();
    await shot("merge");
    await click("确认合入工作区并检查");
    await page
      .locator(".message")
      .nth(2)
      .getByText("已完成", { exact: true })
      .waitFor();
    await shot("check");
    await page
      .context()
      .grantPermissions(["clipboard-read", "clipboard-write"]);
    await page.getByTitle("复制任务链接").nth(1).click();
    const href = await page.evaluate(() => navigator.clipboard.readText());
    if (!href.startsWith(url + "#/rooms/")) throw Error("wrong url");
    await page.goto(href);
    await page.locator(".mergeBanner").getByText("查看检查 #3").waitFor();
    await page.reload();
    await page.locator(".mergeBanner").getByText("查看检查 #3").click();
    await page.getByText("来自团队任务 #2 的合并检查").waitFor();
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
    await page.getByTitle("手动创建子任务").click();
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByTitle("收起", { exact: true }).click();
    await shot("mobile");

    assert.equal(
      await page.evaluate(() => document.documentElement.scrollWidth),
      390,
    );
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto(url + "#/rooms/1");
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
    await page.locator(".markdown").getByText("Recovered draft", { exact: true }).waitFor();
    await page.locator(".message").last().getByText("已完成",{exact:true}).waitFor();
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
    assert.deepEqual(errors, []);
    console.log(
      "PASS — login, edit, two-agent review, graph, merge, verification, links, mobile",
    );
  } catch (e) {
    await shot("err");
    throw e;
  }
} finally {
  await browser?.close();
  await server.close();
}
