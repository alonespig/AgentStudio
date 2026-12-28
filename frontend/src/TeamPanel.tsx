import { lazy, Suspense, useEffect, useState } from "react";
import {
  Check,
  ChevronRight,
  GitMerge,
  Clock3,
  FileDiff,
  GitBranch,
  LoaderCircle,
  ShieldCheck,
  TriangleAlert,
} from "lucide-react";
import { api } from "./api";
import { Patch } from "./Branches";
import { type Agent, type Team } from "./AgentGraph";
import {
  type Branch,
  type Log,
  type Turn,
  active,
  fail,
  status,
} from "./studio";
import "./team-panel.css";
const Graph = lazy(() => import("./AgentGraph"));

const phases: Record<string, string> = {
  planning: "主 Agent 正在拆分",
  developing: "执行子任务",
  integrating: "整合与检查",
  reviewing: "主 Agent 审查",
  merging: "生成候选补丁",
  reworking: "按意见返工",
  queued: "等待执行器",
  failed: "执行未通过",
  cancelled: "已停止",
  succeeded: "执行完成",
};
function phaseTitle(team: Team) {
  if (team.engine === "dsh") {
    if (team.phase === "developing")
      return team.agents.length > 1 ? "共享工作区协作中" : "主 Agent 工作中";
    if (team.phase === "integrating") return "检查共享改动";
  }
  return phases[team.phase] || team.phase;
}
function pending(a: Agent, team: Team) {
  if (a.asking) return "求助 " + a.asking;
  if (a.status !== "waiting") return status[a.status] || a.status;
  const blockers = a.depends_on.filter(
    (i) =>
      !["succeeded", "rejected"].includes(
        team.agents.find((v) => v.id === "A" + i)?.status || "",
      ),
  );
  if (blockers.length) return "等待 " + blockers.map((i) => "A" + i).join("、");
  if (a.id === "audit") return "等待检查";
  return "等待沙箱";
}
function elapsed(start: string, end: number) {
  const s = Math.max(0, Math.floor((end - Date.parse(start)) / 1000));
  return (s >= 60 ? Math.floor(s / 60) + " 分 " : "") + (s % 60) + " 秒";
}
function useClock(live: boolean) {
  const [clock, set] = useState(Date.now);
  useEffect(() => {
    if (!live) return;
    const timer = setInterval(() => set(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [live]);
  return clock;
}
export function Progress({ team, onOpen }: { team: Team; onOpen: () => void }) {
  const agents = team.agents.filter((a) => a.id !== "lead");
  const done = agents.filter((a) => a.status === "succeeded").length;
  return (
    <button className="teamProgress" onClick={onOpen}>
      <LoaderCircle size={14} />
      <strong>{phaseTitle(team)}</strong>
      <span className="flex ellipsis">
        {agents
          .filter((a) => a.status === "running")
          .map((a) => a.id + " " + a.title)
          .join("、")}
      </span>
      {agents.length > 0 && (
        <span>
          {done} / {agents.length}
        </span>
      )}
      <ChevronRight size={14} />
    </button>
  );
}
type Actions = {
  branches: Branch[];
  disabled: boolean;
  goBranch: (name: string) => void;
  onCheck: (id: number) => void;
};
function Integration({
  turn,
  branches,
  disabled,
  onCheck,
  goBranch,
}: Actions & { turn: Turn }) {
  const [opened, open] = useState(false),
    [note, write] = useState(""),
    [confirmed, confirm] = useState(false),
    [busy, wait] = useState(false);
  const session = turn.session;
  if (!session || session.mode !== "team" || !turn.team || active(turn.status))
    return null;
  const all = branches.filter((b) => b.run === turn.id);
  const main = branches[0];
  const merged = all.length > 0 && all.every((b) => b.state === "merged");
  if (merged || session.integration)
    return (
      <div className="mergeBanner">
        <Check size={14} />
        已合并 {all.length} 个分支
        {session.integration && (
          <button onClick={() => onCheck(session.integration!.check)}>
            查看检查 #{session.integration.check}
          </button>
        )}
      </div>
    );
  if (!all.length) return null;
  const changed =
    main.head !== session.head ||
    all.some(
      (b) =>
        !["open", "approved"].includes(b.state) ||
        turn.team?.agents.find((a) => a.id === b.actor)?.commit !== b.head,
    );
  if (
    changed ||
    turn.status !== "succeeded" ||
    turn.team.audit?.status !== "succeeded"
  ) {
    const branch = all.find((b) => b.state !== "merged");
    return (
      <div className="mergeBanner">
        <TriangleAlert size={14} />
        {changed ? "分支已有变化，请逐项审查" : "团队未通过审查，已保留各分支"}
        {branch && (
          <button onClick={() => goBranch(branch.name)}>查看分支</button>
        )}
      </div>
    );
  }
  async function integrate() {
    wait(true);
    try {
      const check = await api<Turn>("/runs/" + turn.id + "/integrate", {
        target: session?.head,
        confirm: confirmed,
        note,
        fingerprint: turn.fingerprint,
      });
      onCheck(check.id);
    } catch (e) {
      fail(e);
    } finally {
      wait(false);
    }
  }
  return (
    <div className="mergeBlock">
      <div className="tools wrap">
        <ShieldCheck size={15} />
        <strong className="flex">主审通过 · {all.length} 个分支</strong>
        <button
          className="primary"
          onClick={() => open(!opened)}
          disabled={!turn.fingerprint || !turn.diff}
        >
          <FileDiff size={14} />
          {opened ? "收起差异" : "审查并合并"}
        </button>
      </div>
      {opened && turn.diff && (
        <div>
          <p>
            {main.name}　{main.head.slice(0, 8)} · {turn.paths.length} 个文件
          </p>
          <Patch value={turn.diff} />
          <textarea
            rows={2}
            value={note}
            maxLength={800}
            placeholder="审查意见（选填）"
            onChange={(e) => write(e.target.value)}
          />
          <label>
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(e) => confirm(e.target.checked)}
            />
            我已核对完整差异，同意合入当前集成分支
          </label>
          <button
            className="primary"
            disabled={!confirmed || disabled || busy}
            onClick={integrate}
          >
            <GitMerge size={14} />
            {busy ? "正在核对提交" : "确认合并并运行检查"}
          </button>
          <p>本次仅合入工作区。检查完成后可单独审批 GitHub PR。</p>
        </div>
      )}
    </div>
  );
}
function AgentDetails({
  turn,
  a,
  logs,
  goBranch,
  branches,
}: { turn: Turn; a: Agent; logs: Log[] } & Pick<
  Actions,
  "goBranch" | "branches"
>) {
  const [patch, set] = useState<string>(),
    [busy, wait] = useState(false);
  const events = logs.filter((l) => l.actor === a.id);
  const usage = turn.session?.usage?.filter((u) => u.actor === a.id) || [];
  const current = branches.find((b) => b.name === a.branch);
  const calls =
    a.calls ??
    events.filter((l) => l.kind === "status" && l.message.match(/^第 \d+ 轮/))
      .length;
  const last = events
    .filter((e) =>
      ["status", "command", "warning", "summary", "edit", "test"].includes(
        e.kind,
      ),
    )
    .at(-1);
  async function load() {
    if (patch !== undefined) {
      set(undefined);
      return;
    }
    wait(true);
    try {
      if (active(turn.status) && a.branch) {
        const r = await api<{ patch: string; head: string }>(
          "/rooms/" +
            turn.room_id +
            "/diff?branch=" +
            encodeURIComponent(a.branch),
        );
        if (r.head !== a.commit) throw Error("分支已更新，请刷新后查看");
        set(r.patch);
      } else {
        const resp = await fetch(
          "/api/runs/" + turn.id + "/patch?agent=" + encodeURIComponent(a.id),
        );
        if (!resp.ok) throw Error("补丁尚未保存");
        set(await resp.text());
      }
    } catch (e) {
      fail(e);
    } finally {
      wait(false);
    }
  }
  return (
    <div className="actorInfo">
      {a.task !== a.title && <p>{a.task}</p>}
      {turn.team?.routes?.[a.id] && (
        <p>模型分配 · {turn.team.routes[a.id].reason}</p>
      )}
      <div className="tools wrap">
        <small>
          {a.vendor} / {a.executed_model || a.model}
        </small>
        {calls > 0 && <small>请求 {calls} 次</small>}
        {!!usage.length && (
          <small>
            {usage.reduce((n, u) => n + u.totalTokens, 0).toLocaleString()}{" "}
            tokens
          </small>
        )}
      </div>
      {a.branch && (
        <div className="tools wrap">
          <button disabled={!current} onClick={() => goBranch(a.branch!)}>
            <GitBranch size={13} />
            {a.branch}
          </button>
          <code>{a.commit?.slice(0, 8)}</code>
        </div>
      )}
      {a.status === "running" && last && (
        <pre>{last.message.slice(0, 500)}</pre>
      )}
      {a.validation && <p>{a.validation}</p>}
      {a.paths.length > 0 && (
        <>
          <div className="tools wrap">
            <button disabled={busy} onClick={load}>
              <FileDiff size={14} />
              {patch ? "收起补丁" : "查看补丁"}
            </button>
            {!active(turn.status) && (
              <a href={"/api/runs/" + turn.id + "/patch?agent=" + a.id}>下载</a>
            )}
          </div>
          <small>{a.paths.join("、")}</small>
        </>
      )}
      {patch && <Patch value={patch} />}
      {a.history?.map((h) => (
        <p key={h.attempt}>
          第 {h.attempt} 次 · {status[h.status]} ·{" "}
          {elapsed(h.started, Date.parse(h.finished))}
        </p>
      ))}
    </div>
  );
}
export function TeamPanel({
  turn,
  actor,
  select,
  logs,
  ...actions
}: Actions & {
  turn: Turn;
  actor: string;
  select: (s: string) => void;
  logs: Log[];
}) {
  const team = turn.team!;
  const now = useClock(active(turn.status));
  const [view, choose] = useState<"list" | "graph">("list");
  const rows = team.audit ? [...team.agents, team.audit] : team.agents;
  const running = rows.filter((a) => a.status === "running");
  const selected = rows.find((a) => a.id === actor);
  return (
    <div className="teamPanel">
      {team.engine === "dsh" && (
        <div className="sharedSummary">
          <strong>共享工作区</strong>
          <span>{turn.session?.branch.split("/").pop()}</span>
          <p>
            {active(turn.status)
              ? "所有成员共用一份代码。可向主 Agent 补充要求。"
              : turn.session?.commit
                ? "已保存到当前分支。可在「检查」中审查整份改动。"
                : turn.status === "succeeded"
                  ? "本轮没有文件改动。"
                  : "本轮没有提交，原工作区保持不变。"}
          </p>
          {Object.entries(team.board ?? {})
            .filter(([, v]) => v.status !== "deleted")
            .map(([key, v]) => (
              <div key={key} className="boardRow">
                <span>{v.owner || "待认领"}</span>
                <span>{v.title}</span>
                <small>
                  {(
                    {
                      completed: "已完成",
                      pending: "待处理",
                      in_progress: "进行中",
                    } as Record<string, string>
                  )[v.status] || v.status}
                </small>
              </div>
            ))}
        </div>
      )}
      {!!team.messages?.length && (
        <details open className="peerRoom">
          <summary>成员对话 · {team.messages.length}</summary>
          {team.messages.map((m, i) => (
            <div key={i}>
              <button
                onClick={() => {
                  choose("list");
                  select(m.sender);
                }}
              >
                {m.sender} → {m.target}
              </button>{" "}
              <small>
                {{ ask: "请求协助", send: "同步信息", reply: "答复" }[m.kind]} ·{" "}
                {new Date(m.time).toLocaleTimeString()}
              </small>
              <p>{m.text}</p>
            </div>
          ))}
        </details>
      )}
      <div className="tools wrap teamHeading">
        <strong>{phaseTitle(team)}</strong>
        <span className="flex" />
        <button aria-pressed={view === "list"} onClick={() => choose("list")}>
          分工
        </button>
        <button aria-pressed={view === "graph"} onClick={() => choose("graph")}>
          {team.engine === "dsh" ? "成员图" : "依赖图"}
        </button>
      </div>
      <div className="tools wrap teamFacts">
        <Clock3 size={13} />
        <span>
          {elapsed(
            turn.created_at,
            turn.finished_at ? Date.parse(turn.finished_at) : now,
          )}
        </span>
        <span>
          {team.engine === "dsh"
            ? "子 Agent " +
              Math.max(0, rows.length - 1) +
              " 个，运行中 " +
              running.filter((a) => a.id !== "lead").length +
              " 个"
            : "并发 " + running.length + " / " + team.limit}
        </span>
        {team.runtime && <span>{team.runtime}</span>}
      </div>
      {!rows.length && <p>等待主 Agent 开始工作</p>}
      {view === "graph" ? (
        <>
          <Suspense fallback="加载依赖图…">
            <Graph team={team} actor={actor} select={select} />
          </Suspense>
          {selected && (
            <AgentDetails
              key={selected.id}
              turn={turn}
              a={selected}
              logs={logs}
              {...actions}
            />
          )}
        </>
      ) : (
        rows.map((a) => (
          <div key={a.id} className="actorItem">
            <button
              className="actorLine"
              data-state={a.status}
              aria-expanded={a.id === actor}
              onClick={() => select(a.id === actor ? "" : a.id)}
            >
              <span className="actorId">
                {a.id === "audit" ? "主审" : a.id === "lead" ? "主控" : a.id}
              </span>
              <span className="flex">
                <strong>{a.title}</strong>
                <small>
                  {team.engine === "dsh"
                    ? [a.name, a.model].filter(Boolean).join(" · ")
                    : ((a.engine || turn.session?.engine) === "pi"
                        ? "Pi"
                        : "Codex") +
                      " · " +
                      (a.name || a.executed_model || a.model)}
                  {a.read_only
                    ? " · 只读"
                    : a.paths.length
                      ? " · " + a.paths.length + " 文件"
                      : ""}
                  {(a.attempt ?? 0) > 1 ? " · 第 " + a.attempt + " 次" : ""}
                </small>
              </span>
              <span className="actorState">
                {pending(a, team)}
                {a.started && (a.finished || a.status === "running") && (
                  <small>
                    {elapsed(
                      a.started,
                      a.finished ? Date.parse(a.finished) : now,
                    )}
                  </small>
                )}
              </span>
              <ChevronRight size={13} />
            </button>
            {actor === a.id && (
              <AgentDetails turn={turn} a={a} logs={logs} {...actions} />
            )}
          </div>
        ))
      )}
      {team.reviews?.map((v) => (
        <details key={v.round} open={!v.approved}>
          <summary>
            第 {v.round} 轮审查 · {v.approved ? "通过" : "退回"}
          </summary>
          <p>{v.summary}</p>
          {v.findings.map((f) => (
            <p key={f.agent}>
              <button
                onClick={() => {
                  choose("list");
                  select(f.agent);
                }}
              >
                {f.agent}
              </button>
              {f.feedback}
            </p>
          ))}
        </details>
      ))}
      <Integration turn={turn} {...actions} />
    </div>
  );
}
