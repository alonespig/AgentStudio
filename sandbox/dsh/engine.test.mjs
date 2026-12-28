import test from "node:test";
import assert from "node:assert/strict";
import { Tree, profile } from "./engine.mjs";

function team() {
  const messages = [];
  const tree = new Tree("lead", (e) => messages.push(e));
  const event = (type, data = {}, sessionId = "lead") =>
    tree.accept("session.event", { sessionId, event: { type, data } });
  const status = (status) =>
    tree.accept("session.status", { sessionId: "lead", status });
  event("team/mode", { enabled: true });
  const finish = () => {
    event("turn/end", { reason: { kind: "completed" } });
    status("idle");
  };
  return { tree, messages, event, status, finish };
}
test("SDK may finish without a child; reasoning and tool input do not enter the reply", () => {
  const t = team();
  t.event("assistant/message", {
    message: {
      content: [
        { type: "thinking", thinking: "private" },
        { type: "text", text: "done" },
      ],
    },
  });
  t.finish();
  assert.equal(t.tree.ready, true);
  assert.equal(t.tree.answer, "done");
  assert.doesNotMatch(JSON.stringify(t.messages), /private/);
});
test("early idle, multiple children and later follow-up cannot race the final snapshot", () => {
  const { tree, status, finish, event, messages } = team();
  for (const id of ["abc", "xyz"])
    tree.accept("subagent.started", { childSessionId: id });
  event("subagent/catalog", {
    childId: "abc",
    name: "worker",
    label: "write files",
  });
  finish();
  assert.equal(tree.ready, false);
  tree.accept("subagent.finished", { childSessionId: "xyz", status: "ok" });
  assert.equal(tree.ready, false);
  status("running");
  tree.accept("subagent.finished", { childSessionId: "abc", status: "ok" });
  assert.equal(tree.ready, false);
  tree.accept("session.status", { sessionId: "abc", status: "running" });
  event(
    "tool/call",
    {
      callId: "msg",
      name: "send_message",
      arguments: JSON.stringify({ agent: "lead", message: "fixed" }),
    },
    "abc",
  );
  event("tool/result", { message: { toolCallId: "msg" } }, "abc");
  finish();
  assert.equal(tree.ready, false);
  tree.accept("subagent.finished", { childSessionId: "abc", status: "ok" });
  assert.equal(tree.ready, true);
  assert.equal(messages.find((e) => e.event === "peer").actor, "A1");
  assert.equal(messages.find((e) => e.event === "peer").target, "lead");
});
test("a legacy job cannot restore the SDK's eight-child default", () => {
  const rows = profile({ members: ["deepseek-flash"], limit: 8 });
  assert.equal(
    rows.find((r) => r.id === "agent-team").config.defaultEnabled,
    true,
  );
  const patch = JSON.parse(JSON.stringify(rows));
  assert.deepEqual(patch.find((r) => r.id === "subagent").config, {
    maxActiveSubagents: Number.MAX_SAFE_INTEGER,
    maxDepth: 1,
  });
  assert.equal(
    rows.find((r) => r.insert).insert[0].config.defaultModel.model,
    "deepseek-flash",
  );
});
test("failed turns cannot export a partial answer", () => {
  const { tree, event } = team();
  assert.throws(() => event("turn/end", { reason: { kind: "error" } }));
  assert.equal(tree.ready, false);
});

test("a cut-off lead keeps the same team, resumes once per idle and never exports a fragment", () => {
  const { tree, status, event, finish } = team();
  tree.accept("subagent.started", { childSessionId: "writer" });
  event("assistant/message", {
    message: { content: [{ type: "text", text: "partial" }] },
  });
  event("turn/end", { reason: { kind: "max-tokens" } });
  assert.equal(tree.takeContinuation(), undefined);
  status("idle");
  assert.equal(tree.ready, false);
  assert.equal(tree.answer, "");
  assert.match(tree.takeContinuation(), /分多次编辑/);
  status("idle");
  assert.equal(tree.takeContinuation(), undefined);
  event("turn/start");
  finish();
  assert.equal(tree.ready, false);
  tree.accept("subagent.finished", { childSessionId: "writer", status: "ok" });
  assert.equal(tree.ready, true);
});

test("a turn already awakened by a queued message does not get an extra continuation", () => {
  const { tree, event, finish } = team();
  event("turn/end", { reason: { kind: "max-tokens" } });
  event("turn/start");
  finish();
  assert.equal(tree.takeContinuation(), undefined);
  assert.equal(tree.ready, true);
});

test("repeated truncations stop without success, child failures stay with the lead", () => {
  const { tree, event, status } = team();
  tree.accept("subagent.started", { childSessionId: "child" });
  event("turn/end", { reason: { kind: "max-tokens" } }, "child");
  status("idle");
  assert.equal(tree.takeContinuation(), undefined);
  for (let i = 0; i < 3; ++i) {
    event("turn/start");
    event("turn/end", { reason: { kind: "max-tokens" } });
    status("idle");
    if (i < 2) assert.ok(tree.takeContinuation());
    else assert.throws(() => tree.takeContinuation(), /自动续写两次/);
    assert.equal(tree.ready, false);
  }
});
