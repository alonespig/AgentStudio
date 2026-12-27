import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { createHash } from "node:crypto";
import {
  constants,
  readFileSync,
  realpathSync,
  statSync,
  writeFileSync,
  mkdirSync,
  existsSync,
} from "node:fs";
import { resolve, dirname, extname } from "node:path";
import { once } from "node:events";
import { chromium } from "playwright-core";

const root = "/work/repo";
const mime = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript",
  ".mjs": "text/javascript",
  ".css": "text/css",
  ".svg": "image/svg+xml",
  ".json": "application/json",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".woff2": "font/woff2",
  ".wasm": "application/wasm",
};
const inside = (dir, file) => file === dir || file.startsWith(dir + "/");

function serve(dir) {
  return createServer((req, res) => {
    try {
      const path = decodeURIComponent(
        new URL(req.url, "http://localhost").pathname,
      );
      const full = realpathSync(
        resolve(dir, "." + (path === "/" ? "/index.html" : path)),
      );
      if (
        !inside(dir, full) ||
        !statSync(full).isFile() ||
        statSync(full).size > 12 * 1024 * 1024
      )
        throw Error();
      res.setHeader(
        "Content-Type",
        mime[extname(full)] || "application/octet-stream",
      );
      res.end(readFileSync(full));
    } catch {
      res.writeHead(404).end();
    }
  });
}

export function desktop(job, send) {
  const cwd = realpathSync(resolve(root, job.folder));
  if (!inside(root, cwd)) throw Error("Invalid directory");
  const log = (kind, message) =>
    send({ kind, message: String(message).slice(0, 8000) });
  let closed = false,
    last = Date.now(),
    browser,
    page,
    server,
    refresh,
    previous = "",
    capturing = false,
    width = 1280,
    queue = Promise.resolve();
  const shell = spawn("/bin/sh", [], {
    cwd,
    env: { ...process.env, TERM: "dumb", NO_COLOR: "1" },
    stdio: ["pipe", "pipe", "pipe"],
  });
  const output = (proc) => {
    for (const stream of [proc.stdout, proc.stderr]) {
      stream.setEncoding("utf8");
      stream.on("data", (data) => log("output", data));
    }
  };
  output(shell);
  const stop = async () => {
    if (closed) return;
    closed = true;
    clearTimeout(refresh);
    shell.kill("SIGKILL");
    server?.close();
    await browser?.close().catch(() => {});
    send({ kind: "closed" });
  };
  shell.on("exit", stop);
  shell.stdin.on("error", () => stop());
  async function capture() {
    if (!page || capturing || closed) return;
    capturing = true;
    try {
      const image = await page.screenshot({
        type: "jpeg",
        quality: 62,
        timeout: 4000,
      });
      const hash = createHash("sha256").update(image).digest("hex");
      if (hash !== previous) {
        send({ kind: "frame", image: image.toString("base64") });
        previous = hash;
      }
    } catch {
    } finally {
      capturing = false;
    }
  }
  async function show() {
    const manifest = resolve(cwd, "package.json");
    if (
      existsSync(manifest) &&
      JSON.parse(readFileSync(manifest, "utf8")).scripts?.build
    ) {
      log("status", "正在构建预览");
      const build = spawn("npm", ["run", "build"], {
        cwd,
        timeout: 70000,
        env: { ...process.env, CI: "true" },
        stdio: ["ignore", "pipe", "pipe"],
      });
      output(build);
      const [code] = await once(build, "exit");
      if (code !== 0) throw Error("构建失败，请查看终端");
    }
    const dir = ["dist", "build", "out", "."]
      .map((n) => resolve(cwd, n))
      .find((p) => existsSync(p + "/index.html"));
    if (!dir || !inside(root, realpathSync(dir)))
      throw Error("未找到可预览的 index.html 或构建产物");
    if (!browser)
      browser = await chromium.launch({
        executablePath: "/usr/bin/chromium",
        headless: true,
        timeout: 24000,
        args: [
          "--disable-dev-shm-usage",
          "--disable-gpu",
          "--disable-crash-reporter",
          "--renderer-process-limit=2",
        ],
      });
    await page?.close();
    page = null;
    server?.close();
    server = serve(realpathSync(dir));
    server.listen(0, "127.0.0.1");
    await once(server, "listening");
    const origin = "http://127.0.0.1:" + server.address().port;
    const next = await browser.newPage({
      viewport: { width, height: width === 390 ? 844 : 800 },
      serviceWorkers: "block",
      acceptDownloads: false,
    });
    next.on("pageerror", (e) => log("warning", e.message));
    next.on("popup", (p) => p.close().catch(() => {}));
    await next.route("**/*", (route) =>
      route
        .request()
        .url()
        .startsWith(origin + "/")
        ? route.continue()
        : route.abort(),
    );
    await next.goto(origin, { timeout: 13000, waitUntil: "domcontentloaded" });
    previous = "";
    page = next;
    await capture();
  }
  const warn = (e) => log("warning", e.message);
  function run(task) {
    queue = queue.then(task).catch(warn);
  }
  async function handle(c) {
    if (closed) return;
    if (c.action === "command") {
      log("command", c.text);
      shell.stdin.write(c.text + "\n");
    } else if (c.action === "sync") {
      const path = resolve(root, c.path);
      if (
        !inside(root, path) ||
        c.path.split("/").some((p) => p === ".git" || p === "..")
      )
        throw Error("Invalid path");
      mkdirSync(dirname(path), { recursive: true });
      if (!inside(root, realpathSync(dirname(path))))
        throw Error("Invalid path");
      writeFileSync(path, Buffer.from(c.data, "base64"), {
        flag:
          constants.O_NOFOLLOW |
          constants.O_WRONLY |
          constants.O_CREAT |
          constants.O_TRUNC,
      });
      log("status", "已同步 " + c.path);
      if (page) {
        clearTimeout(refresh);
        refresh = setTimeout(() => run(show), 420);
      }
    } else if (c.action === "preview" || c.action === "refresh") {
      width = c.width;
      await show();
    } else if (c.action === "close") {
      await page?.close();
      page = null;
      server?.close();
    } else if (page) {
      if (c.action === "click") {
        const { width, height } = page.viewportSize();
        await page.mouse.click(c.x * width, c.y * height);
      } else if (c.action === "text") await page.keyboard.insertText(c.text);
      else if (c.action === "key") await page.keyboard.press(c.text);
      else if (c.action === "scroll") await page.mouse.wheel(0, c.delta);
      await capture();
    }
  }
  setInterval(() => {
    if (Date.now() - last > 120000) stop();
    else capture();
  }, 950).unref();
  setTimeout(stop, 470000).unref();
  send({ kind: "started", thread: "ide", turn: "ide" });
  log("status", "终端已连接 · " + cwd);
  return (c) => {
    last = Date.now();
    if (c.action === "stop") return stop();
    run(() => handle(c));
  };
}
