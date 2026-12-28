// No external network. The only optional mount is an immutable dependency archive.
import { createServer } from "node:http";
import { spawn, spawnSync, execFileSync } from "node:child_process";
import { createInterface } from "node:readline";
import {
  mkdirSync,
  writeFileSync,
  readdirSync,
  readFileSync,
  statSync,
  chmodSync,
  renameSync,
  constants,
} from "node:fs";
import { dirname } from "node:path";
import { once } from "node:events";

// Bound the lifetime even if the SSH client disappears.
const hardStop = (seconds) => setTimeout(() => process.exit(124), seconds * 1000).unref();
const defaultStop = hardStop(640);
let answer = "", piAgent,control, harness, harnessJob;
const work = "/work/repo";
const home = "/tmp/codex";
const send = (message) => process.stdout.write(JSON.stringify(message) + "\n");
const fail = (message) => {
  send({ kind: "error", message });
  process.exitCode = 1;
  setTimeout(() => process.exit(1), 50);
};
process.on("uncaughtException", (err) =>
  fail(String(err.message).slice(0, 300)),
);
process.on("unhandledRejection", (err) =>
  fail(String(err.message).slice(0, 300)),
);
process.env.HOME = "/tmp/user";
process.env.CODEX_HOME = home;
process.env.PYTHONPATH = "/opt/checks";
process.env.PATH = "/opt/checks/bin:" + process.env.PATH;
process.env.GIT_CONFIG_GLOBAL = "/dev/null";
process.env.GIT_CONFIG_NOSYSTEM = "1";
process.env.GIT_TERMINAL_PROMPT = "0";
for (const dir of [work, home, process.env.HOME])
  mkdirSync(dir, { recursive: true });
process.chdir(work);

function materialize(base, files) {
  for (const [name, encoded] of Object.entries(files)) {
    if (
      name.includes("\\") ||
      name
        .split("/")
        .some(
          (part) =>
            !part ||
            part === "." ||
            part === ".." ||
            part.toLowerCase() === ".git",
        )
    )
      throw Error("Unsafe file name");
    const path = base + "/" + name;
    mkdirSync(dirname(path), { recursive: true });
    writeFileSync(path, Buffer.from(encoded, "base64"), { flag: "wx" });
  }
}
const inputs = new Set();
const generated = new Set([
  ".pytest_cache",
  "__pycache__",
  ".ruff_cache",
  ".mypy_cache",
  "dist",
  "build",
  "coverage",
  ".next",
  ".vite",
  ".cache",
  ".turbo",
  ".venv",
]);
function activate(job) {
  for (const file of Object.keys(job.files)) inputs.add(file);
  process.env.PYTHONDONTWRITEBYTECODE = "1";
  process.env.npm_config_offline = "true";
  if (!job.layer) return;
  mkdirSync("/work/layer");
  execFileSync(
    "tar",
    ["-xzf", "/opt/environment/layer.tgz", "-C", "/work/layer"],
    { timeout: 90000 },
  );
  for (const [index, folder] of job.layer.node.entries()) {
    if (folder !== "." && !/^[A-Za-z0-9_][A-Za-z0-9._-]{0,90}$/.test(folder))
      throw Error("Invalid environment");
    renameSync(
      "/work/layer/node" + index + "/node_modules",
      work + "/" + folder + "/node_modules",
    );
  }
  if (job.layer.python) {
    process.env.PYTHONPATH =
      "/work/layer/python:" +
      process.env.PYTHONPATH +
      ":/work/repo/backend:/work/repo/src";
    process.env.PATH = "/work/layer/python/bin:" + process.env.PATH;
  }
}
function snapshot(dir = work) {
  const out = Object.create(null);
  let count = 0,
    bytes = 0;
  function collect(path) {
    for (const entry of readdirSync(path, { withFileTypes: true })) {
      if (entry.name === ".git") continue;
      const file = path + "/" + entry.name;
      const relative = file.slice(dir.length + 1);
      if (entry.name === "node_modules") continue;
      if (
        inputs.size &&
        !inputs.has(relative) &&
        (relative.split("/").some((p) => generated.has(p)) ||
          relative.endsWith(".tsbuildinfo"))
      ) {
        if (
          !entry.isDirectory() ||
          ![...inputs].some((p) => p.startsWith(relative + "/"))
        )
          continue;
      }
      if (entry.isDirectory()) {
        collect(file);
        continue;
      }
      if (!entry.isFile()) throw Error("Only regular files can be exported");
      bytes += statSync(file).size;
      if (bytes > 8 * 1024 * 1024 || ++count > 1000)
        throw Error("Snapshot limit exceeded");
      const data = readFileSync(file, {
        flag: constants.O_RDONLY | constants.O_NOFOLLOW,
      });
      out[file.slice(dir.length + 1)] = data.toString("base64");
    }
  }
  collect(dir);
  return out;
}
const git = (...args) =>
  execFileSync(
    "git",
    ["-c", "core.quotePath=false", "-c", "core.hooksPath=/dev/null", ...args],
    { encoding: "utf8", maxBuffer: 3 * 1024 * 1024, timeout: 15000 },
  );
// Only send a bounded delta relative to this invocation's immutable input.
let checkpoint;
function startCheckpoints(job) {
  if (!job.checkpoints) return;
  let last = "{}", sent = 0, count = 0;
  checkpoint = () => {
    if (count > 100 || sent >= 32 * 1024 * 1024) return;
    try {
      const files = snapshot();
      const edits = Object.create(null);
      for (const path of new Set([...Object.keys(job.files), ...Object.keys(files)]))
        if (files[path] !== job.files[path]) edits[path] = files[path] ?? null;
      const serialized = JSON.stringify(edits);
      if (serialized === last) return;
      sent += Buffer.byteLength(serialized);
      count++;
      last = serialized;
      send({kind: "checkpoint", edits});
      if (count > 100 || sent >= 32 * 1024 * 1024)
        send({kind:"warning",message:"草稿保存达到本轮上限，将保留最后一次成功保存的版本"});
    } catch {
      // A tool may be replacing a file. Retry from the next stable snapshot.
    }
  };
  setInterval(checkpoint, 6000).unref();
}
function baseline() {
  git("init", "-q", "-b", "main");
  // Keep reviewed blobs byte-for-byte identical to GitHub's Git data API.
  // Repository attributes must not recode files or expand identifiers on apply.
  mkdirSync(".git/info", { recursive: true });
  writeFileSync(
    ".git/info/attributes",
    "* -text -crlf -ident -filter -working-tree-encoding !eol !diff\n",
  );
  git("add", "-f", "-A");
  git(
    "-c",
    "user.name=AgentStudio",
    "-c",
    "user.email=studio@localhost",
    "commit",
    "--allow-empty",
    "-qm",
    "Input snapshot",
  );
}
function compare(job) {
  // Clean process and index. The coding container's .git and config are never imported.
  materialize(work, job.before);
  baseline();
  if (job.kind === "apply") {
    writeFileSync("/tmp/approved.patch", job.patch, { flag: "wx" });
    git(
      "apply",
      "--index",
      "--binary",
      "--whitespace=nowarn",
      "/tmp/approved.patch",
    );
  } else {
    const next = "/work/after";
    mkdirSync(next);
    materialize(next, job.after);
    git("--work-tree=" + next, "add", "-f", "-A", ":/");
  }
  const diff = git(
    "diff",
    "--cached",
    "--no-ext-diff",
    "--no-textconv",
    "--no-renames",
    "--binary",
    "HEAD",
  );
  const paths = git(
    "diff",
    "--cached",
    "--name-only",
    "--no-renames",
    "-z",
    "HEAD",
  )
    .split("\0")
    .filter(Boolean);
  if (job.kind === "apply") {
    if (diff !== job.patch)
      throw Error("Patch does not reproduce the approved diff");
    send({ kind: "applied", files: snapshot(), paths });
  } else send({ kind: "diff", diff, paths });
  process.exitCode = 0;
}
function mergeFiles(job) {
  // The three inputs have constant paths, independent of repository filenames.
  const merged = [];
  for (const [index, files] of job.triples.entries()) {
    for (const [i, file] of files.entries())
      writeFileSync("/tmp/merge-" + i, Buffer.from(file, "base64"));
    try {
      const data = execFileSync(
        "git",
        ["merge-file", "-p", "/tmp/merge-0", "/tmp/merge-1", "/tmp/merge-2"],
        {
          timeout: 8000,
          maxBuffer: 8 * 1024 * 1024,
          stdio: ["ignore", "pipe", "pipe"],
        },
      );
      merged.push(data.toString("base64"));
    } catch {
      send({ kind: "merge", conflict: index });
      return;
    }
  }
  send({ kind: "merge", merged });
}

function projectCheck(job) {
  materialize(work, job.files);
  activate(job);
  if (
    job.folder !== "." &&
    !Object.keys(job.files).some((p) => p.startsWith(job.folder + "/"))
  ) {
    return send({ kind: "checked", code: 1, output: "检查目录不存在", ms: 0 });
  }
  const started = Date.now();
  const js = Object.keys(job.files).filter((p) => /\.[cm]?js$/.test(p));
  const commands = {
    compile: [["python3", "-I", "-m", "compileall", "-q", "."]],
    syntax: js.map((p) => ["node", "--check", "./" + p]),
    node: [
      [
        "node",
        "--test",
        ...js
          .filter((p) => /(^|\/|\.)(tests?|spec)(\.|\/)/.test(p))
          .map((p) => "./" + p),
      ],
    ],
    unittest: [
      ["python3", "-m", "unittest", "discover", "-s", "./" + job.folder, "-v"],
    ],
    pytest: [["python3", "-m", "pytest", "-q", "-p", "no:cacheprovider"]],
    ruff: [
      [
        "ruff",
        "check",
        "--isolated",
        "--no-cache",
        "--select",
        "E9,F63,F7,F82",
        ".",
      ],
    ],
    manifest: [
      [
        "node",
        "-e",
        "JSON.parse(require('node:fs').readFileSync('package.json','utf8'))",
      ],
    ],
    build: [["npm", "run", "build"]],
    test: [["npm", "run", "test"]],
    lint: [["npm", "run", "lint"]],
    typecheck: [["npm", "run", "typecheck"]],
  }[job.tool];
  if (!commands) throw Error("Unsupported check");
  let code = 0,
    output = "";
  for (const [bin, ...args] of commands) {
    const timeout =
      (job.tool === "build" ? 90000 : 30000) - (Date.now() - started);
    if (timeout <= 0) {
      code = 124;
      output += "\n检查超时";
      break;
    }
    const res = spawnSync(bin, args, {
      cwd: job.tool === "unittest" ? work : work + "/" + job.folder,
      env: {
        PATH: process.env.PATH,
        HOME: process.env.HOME,
        LANG: "C.UTF-8",
        CI: "true",
        npm_config_offline: "true",
        npm_config_update_notifier: "false",
        PYTHONPATH: process.env.PYTHONPATH,
        PYTHONDONTWRITEBYTECODE: "1",
      },
      timeout,
      killSignal: "SIGKILL",
      encoding: "utf8",
      maxBuffer: 256 * 1024,
      stdio: ["ignore", "pipe", "pipe"],
    });
    output = (output + (res.stdout || "") + (res.stderr || "")).slice(-7000);
    code = res.status ?? 1;
    if (res.error)
      output +=
        "\n" + (res.error.code === "ETIMEDOUT" ? "检查超时" : res.error.code);
    if (
      !code &&
      ((job.tool === "unittest" && /Ran 0 tests/.test(output)) ||
        (job.tool === "node" && /# tests 0\b/.test(output)))
    ) {
      code = 1;
      output += "\n未执行任何测试";
    }
    if (code) break;
  }
  send({ kind: "checked", code, output, ms: Date.now() - started });
}

function runCheck(job) {
  materialize(work, job.files);
  // Probe original and modified behaviors from the parent. No test code is read from the repository.
  const output = execFileSync(
    "node",
    [
      "--input-type=module",
      "-e",
      "import {page} from './orders.mjs'; console.log(JSON.stringify([page('paid',1),page('paid',2),page(null,2)]))",
    ],
    { timeout: 8000, encoding: "utf8", maxBuffer: 8192 },
  );
  const passed = output.trim() === JSON.stringify([[3, 4], [5], [3, 4]]);
  send({ kind: "check", passed });
}
let child,
  seq = 0,
  resolved = false;
const streamed = new Set();
const pending = new Map();
const httpResponses = new Map();
const server = createServer(async (req, res) => {
  if(harnessJob && req.method==="GET" && req.url==="/models"){
    res.writeHead(200,{"content-type":"application/json"});
    res.end(JSON.stringify({object:"list",data:[...new Set([harnessJob.model,...harnessJob.members])].map(id=>({id,object:"model",owned_by:"deepseek"}))}));
    return;
  }
  if (req.method !== "POST" || req.url !== (harnessJob ? "/v1/messages" : "/v1/responses")) {
    res.writeHead(404).end();
    return;
  }
  const parts = [];
  let length = 0;
  for await (const chunk of req) {
    length += chunk.length;
    if (length > 6 * 1024 * 1024) {
      res.writeHead(413).end();
      return;
    }
    parts.push(chunk);
  }
  if (!harnessJob && httpResponses.size) {
    res.writeHead(429).end();
    return;
  }
  const id = ++seq;
  httpResponses.set(id, res);
  res.on("close", () => httpResponses.delete(id));
  send({ kind: "model", id, body: Buffer.concat(parts).toString("base64") });
});
function rpc(method, params) {
  const id = ++seq;
  child.stdin.write(JSON.stringify({ id, method, params }) + "\n");
  return new Promise((resolve, reject) => pending.set(id, { resolve, reject }));
}
function notify(method, params = {}) {
  child.stdin.write(JSON.stringify({ method, params }) + "\n");
}
function receive(line) {
  const { id, result, error, method, params } = JSON.parse(line);
  if (id != null && method) {
    // No tool may elevate its permissions or ask the host to execute a command.
    const response =
      method.endsWith("/requestApproval") && method.includes("permissions")
        ? { permissions: {}, scope: "turn" }
        : { decision: "decline" };
    child.stdin.write(JSON.stringify({ id, result: response }) + "\n");
  } else if (id != null) {
    const call = pending.get(id);
    pending.delete(id);
    if (error) call?.reject(Error(error.message));
    else call?.resolve(result);
  } else if (method === "turn/completed") {
    resolved = true;
    if (params.turn.status !== "completed")
      return fail(params.turn.error?.message || params.turn.status);
    send({ kind: "snapshot", files: snapshot(), answer });
  } else if (method === "item/reasoning/summaryTextDelta" || method === "item/plan/delta") {
    send({kind:"summary",message:params.delta});
  } else if (method === "item/agentMessage/delta") {
    send({ kind: "text", message: params.delta });
  } else if (method === "item/commandExecution/outputDelta") {
    streamed.add(params.itemId);
    send({ kind: "output", message: params.delta });
  } else if (
    method === "item/started" &&
    params.item.type === "commandExecution"
  ) {
    send({ kind: "command", message: params.item.command });
  } else if (method === "item/completed") {
    const item = params.item;
    if (item.type === "agentMessage" && item.text)
      answer = item.text.slice(0, 32768);
    if (item.type === "fileChange")
      send({
        kind: "edit",
        message: item.changes.map((c) => c.path).join(", "),
      });
    if (item.type === "fileChange" || item.type === "commandExecution") checkpoint?.();
    if (item.type === "commandExecution") {
      if (!streamed.delete(item.id) && item.aggregatedOutput)
        send({ kind: "output", message: item.aggregatedOutput });
      send({ kind: "exit", message: String(item.exitCode ?? item.status) });
    }
  } else if (
    method === "thread/tokenUsage/updated" &&
    params.tokenUsage?.total
  ) {
    send({
      kind: "usage",
      message: JSON.stringify(params.tokenUsage.total),
    });
  } else if (method === "error") {
    send({ kind: "warning", message: params.error?.message || "Codex error" });
  }
}
async function execute(job) {
  if (job.engine === "dsh" && job.hard_timeout) {
    clearTimeout(defaultStop);
    hardStop(job.hard_timeout);
  }
  materialize(work, job.files);
  baseline();
  writeFileSync(
    ".git/info/exclude",
    "node_modules/\n__pycache__/\n.pytest_cache/\n.venv/\n",
    { flag: "a" },
  );
  activate(job);
  startCheckpoints(job);
  materialize(home + "/skills", job.skills);
  for (const p of Object.keys(job.skills)) {
    if (p.endsWith("/scripts/impeccable") || p.endsWith(".sh"))
      chmodSync(home + "/skills/" + p, 0o700);
  }
  server.listen(0, "127.0.0.1");
  await once(server, "listening");
  if (job.engine === "dsh") {
    harnessJob = job;
    const { runHarness } = await import("./dsh/engine.mjs");
    const answer = await runHarness(
      job,
      "http://127.0.0.1:" + server.address().port,
      (event) => {
        if (event.event === "truncated") return checkpoint?.();
        send(event);
        if (event.event === "exit" || event.event === "edit") checkpoint?.();
      },
      (agent) => { harness = agent; },
    );
    send({ kind: "snapshot", files: snapshot(), answer });
    return;
  }
  if(job.engine==="pi"){
    const {runPi}=await import("./pi/engine.mjs")
    const answer=await runPi(job,"http://127.0.0.1:"+server.address().port+"/v1",event=>{
      send(event);
      if(event.kind==="exit" || event.kind==="edit") checkpoint?.();
    },agent=>{piAgent=agent})
    send({kind:"snapshot",files:snapshot(),answer})
    return
  }
  writeFileSync(
    home + "/config.toml",
    `
model_provider = "studio"
model = ${JSON.stringify(job.model)}
approval_policy = "never"
sandbox_mode = "read-only"
web_search = "disabled"
[model_providers.studio]
name = "AgentStudio"
base_url = "http://127.0.0.1:${server.address().port}/v1"
wire_api = "responses"
env_key = "STUDIO_LOCAL"
supports_websockets = false
request_max_retries = 0
stream_max_retries = 0
[agents]
enabled = false
[analytics]
enabled = false
`,
  );
  child = spawn("codex", ["app-server"], {
    env: { ...process.env, STUDIO_LOCAL: "isolated" },
    stdio: ["pipe", "pipe", "ignore"],
  });
  child.on("exit", (code) => {
    if (!resolved) fail("Codex exited: " + code);
  });
  createInterface({ input: child.stdout }).on("line", receive);
  const hello = await rpc("initialize", {
    clientInfo: { name: "agentstudio", title: "AgentStudio", version: "0.2.0" },
  });
  notify("initialized");
  send({
    kind: "status",
    message: hello.userAgent.split(" ")[0] + " · App Server ready",
  });
  const data = await rpc("skills/list", { cwds: [work], forceReload: true });
  const input = [
    {
      type: "text",
      text:
        job.prompt +
        (job.layer
          ? "\n已准备独立项目依赖。直接执行 npm run build、npm test 或 python3 -m pytest，无需安装。工作区断网。"
          : ""),
    },
  ];
  for (const name of job.names) {
    const path = home + "/skills/" + name + "/SKILL.md";
    const skill = data.data
      .flatMap((group) => group.skills)
      .find((s) => s.name === name && s.path === path && s.enabled !== false);
    if (!skill) throw Error("Skill unavailable: " + name);
    input.push({ type: "skill", name, path });
    send({ kind: "skill", message: name });
  }
  const { thread } = await rpc("thread/start", {
    model: job.model,
    modelProvider: "studio",
    cwd: work,
    approvalPolicy: "never",
    ephemeral: true,
  });
  const { turn } = await rpc("turn/start", {
    threadId: thread.id,
    input,
    approvalPolicy: "never",
    sandboxPolicy: { type: "externalSandbox", networkAccess: "restricted" },
  });
  send({ kind: "started", thread: thread.id, turn: turn.id });
}
function handle(line) {
  const job = JSON.parse(line);
  switch (job.kind) {
    case "run":
      return execute(job);
    case "merge":
      return mergeFiles(job);
    case "apply":
    case "diff":
      return compare(job);
    case "ide":
      materialize(work,job.files);
      baseline();
      activate(job);
      return import("./desktop.mjs").then(m=>{control=m.desktop(job,send)});
    case "control":
      return control?.(job.control)
    case "preview":
      materialize(work,job.files);
      activate(job);
      return import("./preview.mjs").then(m=>m.preview(job)).then(pages=>send({kind:"preview",pages}));
    case "project-check":
      return projectCheck(job);
    case "check":
      return runCheck(job);
    case "steer":
      if(harness)return harness(job);
      if(piAgent){
        piAgent.steer({role:"user",content:job.text,timestamp:Date.now()})
        return send({kind:"status",message:"指令已加入 Pi 队列"})
      }
      return rpc("turn/steer",{
        threadId:job.thread,expectedTurnId:job.turn,
        input:[{type:"text",text:job.text}]
      }).then(()=>send({kind:"status",message:"已将补充指令送达当前 Agent"}))
        .catch(()=>send({kind:"warning",message:"当前回合无法接收指令，请在下一轮继续"}));
    case "interrupt":
      if(harness)return harness(job);
      if(control)return control({action:"stop"})
      if(piAgent)return piAgent.abort()
      return rpc("turn/interrupt", {
        threadId: job.thread,
        turnId: job.turn,
      }).catch(() => {});
    case "chunk": {
      const res = httpResponses.get(job.id);
      if (!res) return;
      if (!res.headersSent)
        res.writeHead(200, { "content-type": "text/event-stream" });
      if (job.data) res.write(Buffer.from(job.data, "base64"));
      if (job.done) {
        httpResponses.delete(job.id);
        res.end();
      }
      break;
    }
  }
}
createInterface({ input: process.stdin, crlfDelay: Infinity })
  .on("line", handle)
  .on("close", () => process.exit(0));
