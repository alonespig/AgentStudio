// dsh's SDK stdio protocol. The runtime owns the team, inbox and file tools.
// This adapter is run only inside the disposable, networkless coding sandbox.
import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { writeFileSync } from "node:fs";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

const provider = "deepseek-official";
const maxContinuations = 2;
const message = (blocks) =>
  (blocks || [])
    .filter((b) => b.type === "text")
    .map((b) => b.text)
    .join("");
export function profile(job) {
  const routes = job.members.map((model) => ({ provider, model }));
  return [
    { id: "agent-team", config: { defaultEnabled: true, maxTasks: 128 } },
    // DSH defaults to eight when omitted and only accepts finite positive
    // integers. Leave delegation to the lead; the host queues model requests.
    {
      id: "subagent",
      config: { maxActiveSubagents: Number.MAX_SAFE_INTEGER, maxDepth: 1 },
    },
    {
      insert: [
        {
          id: "subagent-model-selection-settings",
          name: "@deepseek-ai/dsh-tool-subagent/model-selection-settings",
          config: {
            enabled: true,
            allowedModels: routes,
            defaultModel: routes[0],
          },
        },
      ],
    },
    ...["spawn", "fork"].map((source, i) => ({
      id: i ? "tool-subagent-fork" : "tool-subagent",
      config: {
        provider: source,
        toolName: i ? "subagent_fork" : "subagent",
        modelSelection: true,
        modelDiscovery: !i,
      },
    })),
    {
      id: "skill-filesystem",
      config: { customSkillDirs: ["/tmp/codex/skills"] },
    },
    { id: "action-cards", config: { enabled: false } },
    ...[
      "tool-plugin-manager",
      "tool-schedule",
      "tool-ask-user",
      "tool-web",
      "session-telemetry-otel",
      "tool-cordis",
      "skill-office",
      "tool-document",
    ].map((id) => ({ id, disabled: true })),
  ];
}

// An idle parent can be woken by the completion of a still-running child.
export class Tree {
  constructor(root, send) {
    this.root = root;
    this.send = send;
    this.members = new Map([[root, "lead"]]);
    this.active = new Set();
    this.tools = new Map();
    this.answer = "";
    this.idle = false;
    this.completed = false;
    this.enabled = false;
    this.truncated = false;
    this.continuations = 0;
  }
  get ready() {
    return this.enabled && this.completed && this.idle && !this.active.size;
  }
  // A fresh turn from the user's queue or a child result already wakes the
  // lead. Only enqueue our own follow-up if the lead actually became idle.
  takeContinuation() {
    if (!this.truncated || !this.idle) return;
    this.truncated = false;
    this.idle = false;
    if (this.continuations >= maxContinuations)
      throw Error(
        "主 Agent 的单次输出过长，自动续写两次后仍被截断。请将剩余工作拆成更小的步骤再继续。",
      );
    this.continuations++;
    this.send({
      kind: "status",
      message: `主 Agent 达到单次输出上限，正在原会话继续（${this.continuations}/${maxContinuations}）`,
    });
    return (
      "上一轮输出达到长度上限，未完整生成的工具调用不会执行。沿用之前的需求和当前工作区，" +
      "先核对现有文件和成员进度，不重复已完成的操作。每次只写一个小片段，" +
      "将大文件分多次编辑，直接调用工具完成剩余工作，再验证并简短总结。"
    );
  }
  accept(method, p) {
    const id = p.childSessionId || p.sessionId;
    if (method === "subagent.started" && !this.members.has(id)) {
      this.members.set(id, "A" + this.members.size);
      this.active.add(id);
    }
    const actor = this.members.get(id);
    if (!actor) return;
    const emit = (event, fields = {}) =>
      this.send({ kind: "harness", actor, event, ...fields });
    if (method === "subagent.started") return emit("start");
    if (method === "subagent.finished") {
      this.active.delete(id);
      return emit("finish", {
        success: p.status === "ok",
        reason: p.stopReason,
      });
    }
    if (method === "session.status") {
      if (id === this.root) this.idle = p.status === "idle";
      else if (p.status === "running") this.active.add(id);
      if (p.status === "running") emit("start");
      return;
    }
    if (method !== "session.event") return;
    const { type, data: d } = p.event;
    switch (type) {
      case "team/mode":
        if (id === this.root) this.enabled = d.enabled;
        break;
      case "team/task": {
        const t = d.task;
        emit("task", {
          key: t.id,
          title: t.subject,
          state: t.status,
          owner: this.members.get(t.ownerId),
          revision: t.revision,
        });
        break;
      }
      case "turn/start":
        if (id === this.root) {
          this.truncated = false;
          this.completed = false;
          this.idle = false;
          this.answer = "";
        }
        break;
      case "turn/end":
        if (id === this.root) {
          if (d.reason.kind === "max-tokens") {
            this.truncated = true;
            this.completed = false;
            this.answer = "";
            emit("truncated");
            break;
          }
          if (d.reason.kind !== "completed")
            throw Error(
              "主会话中断 · " +
                d.reason.kind +
                " " +
                String(d.reason.message || d.reason.error?.message || "").slice(
                  0,
                  150,
                ),
            );
          this.completed = true;
        }
        break;
      case "subagent/catalog": {
        const child = this.members.get(d.childId);
        if (child)
          this.send({
            kind: "harness",
            event: "label",
            actor: child,
            title: d.label,
            name: d.name,
          });
        break;
      }
      case "model/selection":
        emit("model", { model: d.model });
        break;
      case "assistant/message": {
        const text = message(d.message?.content);
        if (d.usage)
          emit("usage", { usage: d.usage, model: d.message.source?.model });
        if (text) {
          if (id === this.root) this.answer = text.slice(0, 32768);
          emit("text", { text: text.slice(0, 8192) });
        }
        break;
      }
      case "tool/call": {
        let args = {};
        try {
          args = JSON.parse(d.arguments);
        } catch {}
        this.tools.set(d.callId, { name: d.name, args });
        emit("command", {
          text:
            d.name +
            " " +
            String(
              args.command ||
                args.path ||
                args.file_path ||
                args.description ||
                args.title ||
                "",
            ).slice(0, 800),
        });
        break;
      }
      case "tool/result": {
        const tool = this.tools.get(d.message.toolCallId);
        this.tools.delete(d.message.toolCallId);
        if (d.message.isError)
          emit("warning", { text: message(d.message.content).slice(0, 600) });
        else if (tool) {
          const { name, args } = tool;
          if (name === "send_message")
            emit("peer", {
              target: args.agent || args.agent_id || args.name || args.target,
              text: String(args.message || "").slice(0, 1800),
            });
          if (["write", "edit", "apply_patch"].includes(name))
            emit("edit", { text: args.path || args.file_path || name });
          if (name === "bash")
            emit("output", { text: message(d.message.content).slice(-2000) });
        }
        emit("exit", { text: d.message.isError ? "1" : "0" });
        break;
      }
    }
  }
}

export async function runHarness(job, url, send, onControl) {
  if (process.cwd() !== "/work/repo") throw Error("需要独立编码沙箱");
  const patch = "/tmp/studio-dsh.yml";
  writeFileSync(patch, JSON.stringify(profile(job)), {
    flag: "wx",
    mode: 0o600,
  });
  const root = "studio-" + randomUUID();
  const tree = new Tree(root, send);
  const bin = fileURLToPath(
    new URL("./node_modules/@deepseek-ai/dsh/lib/bin.js", import.meta.url),
  );
  // The outer gVisor/Docker boundary supplies OS isolation. No host creds,
  // host home, host paths or external network are available to this process.
  const child = spawn(
    "/opt/studio/dsh/node24",
    [bin, "--profile", "sdk", "--patch", patch],
    {
      env: {
        ...process.env,
        DSH_HOME: "/tmp/dsh",
        DSH_PERMISSION_MODE: "danger-full-access",
        DSH_MAX_TOKENS_AS_SUCCESS: "false",
        DEEPSEEK_API_KEY: "local-relay",
        DEEPSEEK_BASE_URL: url,
        SHELL: "/bin/bash",
        NODE_OPTIONS: "--max-old-space-size=460",
      },
      stdio: ["pipe", "pipe", "pipe"],
    },
  );
  const pending = new Map();
  let seq = 0,
    timer,
    stderr = "",
    settled = false;
  const result = Promise.withResolvers();
  const fail = (error) => {
    clearTimeout(timer);
    for (const { reject } of pending.values()) reject(error);
    pending.clear();
    result.reject(error);
  };
  // A failed handshake and the runtime may terminate in the same tick.
  result.promise.catch(() => {});
  const rpc = (method, params = {}) => {
    const id = ++seq;
    const receipt = Promise.withResolvers();
    pending.set(id, receipt);
    child.stdin.write(
      JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n",
    );
    return receipt.promise;
  };
  const prompt = (text) =>
    rpc("session/prompt", {
      sessionId: root,
      contentBlocks: [{ type: "text", text }],
    });
  child.stderr.on("data", (s) => {
    stderr = (stderr + s).slice(-2400);
  });
  child.stdin.on("error", fail);
  child.on("error", fail);
  child.on("exit", (code, signal) => {
    if (!settled)
      fail(
        Error("Harness 退出 " + (signal || code) + " " + stderr.slice(0, 220)),
      );
  });
  createInterface({ input: child.stdout }).on("line", (line) => {
    try {
      const m = JSON.parse(line);
      if (m.id != null) {
        const waiter = pending.get(m.id);
        if (!waiter) throw Error("未知 Harness 响应");
        pending.delete(m.id);
        if (m.error) waiter.reject(Error(m.error.message));
        else waiter.resolve(m.result);
      } else {
        tree.accept(m.method, m.params);
      }
      if (pending.size || settled) return;
      const continuation = tree.takeContinuation();
      if (continuation) {
        clearTimeout(timer);
        prompt(continuation).catch(fail);
      } else if (tree.ready) {
        clearTimeout(timer);
        timer = setTimeout(() => {
          if (tree.ready && !pending.size) result.resolve(tree.answer);
        }, 250);
      }
    } catch (error) {
      fail(error);
    }
  });
  try {
    const hello = await rpc("initialize", {
      cwd: process.cwd(),
      provider,
      model: job.model,
      maxTokens: job.max_tokens,
    });
    if (
      hello.serverInfo?.name !== "deepseek-harness-sdk-runtime" ||
      /did not activate/.test(stderr)
    )
      throw Error("Harness 初始化失败 " + stderr.slice(0, 200));
    send({
      kind: "status",
      message: "DeepSeek Harness · SDK 0.4.0-rc.1 · 共享工作区",
    });
    onControl((item) => {
      if (item.kind === "interrupt") return child.kill();
      clearTimeout(timer);
      tree.idle = false;
      prompt("用户补充要求：" + item.text).then(
        () => send({ kind: "status", message: "补充已进入主会话队列" }),
        fail,
      );
    });
    const skills = job.names.map(
      (name) => "/tmp/codex/skills/" + name + "/SKILL.md",
    );
    await prompt(
      job.prompt +
        (skills.length
          ? "\n已挂载所选技能，请先按需阅读：" + skills.join("、")
          : ""),
    );
    if (!tree.enabled) throw Error("Harness 未启用 Agent Team");
    send({ kind: "started", thread: root, turn: "sdk" });
    const answer = await result.promise;
    if (!answer) throw Error("Harness 未返回最终答复，请检查执行记录");
    settled = true;
    child.stdin.end();
    return answer;
  } finally {
    clearTimeout(timer);
    if (!settled) child.kill();
  }
}
