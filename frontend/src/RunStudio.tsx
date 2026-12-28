import { useState, useEffect, useRef, useLayoutEffect } from "react";
import {
  Badge,
  Button,
  Checkbox,
  SegmentedControl,
  Spinner,
  TextArea,
} from "@radix-ui/themes";
import {
  ArrowLeft,
  Users,
  GitMerge,
  Box,
  Download,
  FileDiff,
  Play,
  Square,
  Terminal,
  Timer,
} from "lucide-react";
import { toast } from "sonner";
import { api, type Project, type Provider } from "./api";
import { useRows } from "./shared";
import { type Team, teamMembers } from "./team";
import "./runs.css";
import {
  Actions,
  LocalChecks,
  type Report,
  type Repair,
  tracking,
  checkStates,
} from "./Checks";
import {
  Approval,
  GithubAccess,
  IssuePicker,
  type Delivery,
  type Issue,
} from "./GitHub";

const labels: Record<string, string> = {
  waiting: "等待",
  skipped: "已跳过",
  queued: "排队中",
  running: "执行中",
  cancelling: "停止中",
  cancelled: "已取消",
  rejected: "已退回",
  succeeded: "已完成",
  failed: "失败",
};
const kinds: Record<string, string> = {
  status: "系统",
  approval: "审批",
  ci: "CI",
  environment: "环境",
  review: "审查",
  rework: "返工",
  test: "验证",
  command: "命令",
  exit: "退出码",
  edit: "编辑",
  output: "输出",
  text: "回复",
  peer: "沟通",
  checkpoint: "草稿",
  steer: "补充",
  warning: "异常",
  skill: "Skill",
  diff: "Git",
  usage: "Token",
};
const active = (status: string) =>
  ["queued", "running", "cancelling"].includes(status);
const phases: Record<string, string> = {
  planning: "拆分任务",
  developing: "分工执行",
  integrating: "整合候选代码",
  reviewing: "主 Agent 审查中",
  reworking: "返工与复验",
  merging: "合并代码",
  succeeded: "合并完成",
  failed: "未通过",
  cancelled: "已取消",
  queued: "等待调度",
};
export type Run = {
  room_id?: number | null;
  finished_at?: string | null;
  checks: Report | null;
  repair: Repair | null;
  fingerprint?: string;
  delivery: Delivery | null;
  issue: Pick<Issue, "number" | "title" | "url"> | null;
  team: Team | null;
  id: number;
  status: string;
  prompt: string;
  vendor: string;
  model: string;
  skills: Record<string, string>;
  created_at: string;
  verified: boolean | null;
  paths: string[];
  diff?: string;
  repository: Pick<
    NonNullable<Project["repository"]>,
    "full_name" | "branch" | "sha"
  > | null;
};
type Entry = {
  actor?: string;
  id: number;
  kind: string;
  message: string;
  time: string;
};
const source = (repo: Run["repository"]) =>
  repo
    ? repo.full_name + " @ " + repo.sha.slice(0, 8)
    : "内置示例 · orders.mjs";
const clock = (iso: string) =>
  new Date(iso).toLocaleTimeString("zh-CN", { hour12: false });
const date = (iso: string) =>
  new Date(iso).toLocaleString("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
function Status({ state }: { state: string }) {
  return (
    <Badge
      variant="soft"
      color={
        state === "failed"
          ? "red"
          : state === "succeeded"
            ? "teal"
            : active(state)
              ? "indigo"
              : "gray"
      }
    >
      {active(state) && <Spinner size="1" />}
      {labels[state] || state}
    </Badge>
  );
}

function Output({
  run,
  update,
  jump,
}: {
  run: Run;
  update: (row: Run) => void;
  jump: (id: number) => void;
}) {
  const [checks, setChecks] = useState(run.checks);
  const [page, toPage] = useState(0);
  const [tab, setTab] = useState("logs");
  const [actor, focus] = useState("");
  const [progress, setProgress] = useState(run.team);
  const team = active(run.status) ? progress : run.team;
  const members = team ? teamMembers(team) : [];
  const agent = members.find((a) => a.id === actor);
  function selectAgent(id: string) {
    focus(id);
    setTab("logs");
  }
  const [rows, setRows] = useState<Entry[]>([]);
  const [issue, setIssue] = useState("");
  const [attempt, retry] = useState(0);
  const log = useRef<HTMLDivElement>(null);
  const follow = useRef(true);
  const id = run.id;
  const path = "/runs/" + id;
  const onUpdate = useRef(update);
  onUpdate.current = update;
  useEffect(() => {
    let open = true;
    setRows([]);
    setIssue("");
    const stream = new EventSource("/api" + path + "/events");
    stream.onmessage = (e) => {
      const item = JSON.parse(e.data) as Entry;
      setRows((prev) =>
        prev.length && prev[prev.length - 1].id >= item.id
          ? prev
          : [...prev, item],
      );
    };
    stream.addEventListener("checks", (e) => setChecks(JSON.parse(e.data)));
    stream.addEventListener("team", (e) => setProgress(JSON.parse(e.data)));
    stream.onopen = () => setIssue("");
    stream.onerror = () =>
      setIssue(
        stream.readyState === EventSource.CLOSED
          ? "连接已关闭"
          : "正在重新连接…",
      );
    stream.addEventListener("state", (e) => {
      if (e.data === "revoked") {
        stream.close();
        window.dispatchEvent(new Event("studio-logout"));
        return;
      }
      if (active(e.data)) onUpdate.current({ ...run, status: e.data });
    });
    stream.addEventListener("end", () => {
      stream.close();
      api<Run>(path)
        .then((data) => {
          if (open) onUpdate.current(data);
        })
        .catch((e) => {
          if (open) setIssue(e.message);
        });
    });
    return () => {
      open = false;
      stream.close();
    };
  }, [path, attempt]);
  useLayoutEffect(() => {
    if (log.current && follow.current)
      log.current.scrollTop = log.current.scrollHeight;
  }, [rows, tab, actor]);
  const failure =
    run.status === "failed"
      ? [...rows].reverse().find((row) => row.kind === "warning")?.message
      : undefined;
  const diff = run.diff || "";
  const lines = tab === "diff" ? diff.split("\n") : [];
  async function cancel() {
    try {
      update(await api<Run>(path + "/cancel", {}));
    } catch (e) {
      toast.error((e as Error).message);
    }
  }
  return (
    <div className="runView">
      <div className="runRow">
        <strong>任务 #{id}</strong>
        <Status state={run.status} />
        {active(run.status) && (
          <Button
            size="1"
            variant="soft"
            color="red"
            disabled={run.status === "cancelling"}
            onClick={cancel}
          >
            <Square size={12} />
            取消任务
          </Button>
        )}
      </div>
      <p className="runMeta">
        {run.vendor === "fixture" ? "固定响应" : run.model} ·{" "}
        {run.room_id && !run.repository ? "项目工作区" : source(run.repository)}
      </p>
      {run.issue && (
        <a
          className="issueRef"
          target="_blank"
          rel="noreferrer"
          href={run.issue.url}
        >
          Issue #{run.issue.number} · {run.issue.title}
        </a>
      )}
      {run.repair && (
        <div className="ciSource">
          PR #{run.repair.number} · 第 {run.repair.round} 轮 CI 返工{" "}
          {run.repair.owners.join("、")}
          <Button
            size="1"
            color="gray"
            variant="soft"
            onClick={() => jump(run.repair!.parent)}
          >
            源任务 #{run.repair.parent}
          </Button>
        </div>
      )}
      <Actions run={run} update={update} jump={jump} />
      {(active(run.status) ? checks : run.checks) && (
        <LocalChecks report={(active(run.status) ? checks : run.checks)!} />
      )}
      <details>
        <summary>任务说明与技能版本</summary>
        <p>{run.prompt}</p>
        {Object.entries(run.skills).map(([k, v]) => (
          <Badge key={k}>
            {k} · {v}
          </Badge>
        ))}
      </details>
      {team && (
        <section className="teamBoard" aria-label="团队进度">
          <div className="teamTitle">
            <Users size={16} />
            <strong>
              {team.engine === "dsh" && team.phase === "succeeded"
                ? "执行完成"
                : phases[team.phase]}
            </strong>
            <small>
              {team.host} {team.runtime} ·{" "}
              {team.engine === "dsh"
                ? `子 Agent ${team.agents.filter((a) => a.id !== "lead").length} 个`
                : `并行上限 ${team.limit}`}
            </small>
            {team.max_rework !== undefined && (
              <small>
                返工{" "}
                {Math.min(
                  team.max_rework,
                  team.reviews?.filter((r) => !r.approved).length || 0,
                )}{" "}
                / {team.max_rework}
              </small>
            )}
            {members.length > 0 && (
              <select
                aria-label="按成员筛选日志"
                value={actor}
                onChange={(e) => selectAgent(e.target.value)}
              >
                <option value="">全部日志</option>
                {members.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.id === "lead" || a.id === "audit" ? "" : a.id + " "}
                    {a.title} · {labels[a.status] || a.status}
                  </option>
                ))}
              </select>
            )}
          </div>
          {agent && (
            <div className="agentBrief">
              <strong>{agent.title}</strong> · {agent.analysis && "只读分析 · "}
              {agent.vendor === "fixture" ? "固定响应" : agent.vendor} ·{" "}
              {agent.model}
              {agent.task !== agent.title && <p>{agent.task}</p>}
              {agent.analysis && agent.validation && (
                <p style={{ whiteSpace: "pre-wrap" }}>
                  <strong>分析结论</strong>
                  {"\n"}
                  {agent.validation}
                </p>
              )}
              {agent.history?.map((p) => (
                <small key={p.attempt}>
                  第 {p.attempt} 次 · {clock(p.started)} – {clock(p.finished)} ·{" "}
                  {p.status === "rejected" ? "退回" : "完成"}
                </small>
              ))}
              {agent.started && agent.status !== "waiting" && (
                <small>
                  第 {agent.attempt || 1} 次 · {clock(agent.started)}
                  {agent.finished ? " – " + clock(agent.finished) : ""}
                </small>
              )}
              {!!agent.depends_on.length && (
                <p>依赖 {agent.depends_on.map((i) => "A" + i).join("、")}</p>
              )}
              {agent.paths.length > 0 && <p>{agent.paths.join("、")}</p>}
            </div>
          )}
          {team.reviews?.map((r) => (
            <div
              key={r.round}
              className={"verdict " + (r.approved ? "approved" : "returned")}
            >
              <strong>
                第 {r.round} 次审查 · {r.approved ? "通过" : "退回"}
              </strong>
              <span>{r.summary}</span>
              {r.findings.map((f) => (
                <button key={f.agent} onClick={() => selectAgent(f.agent)}>
                  <b>{f.agent}</b>
                  {f.feedback}
                </button>
              ))}
            </div>
          ))}
          {!active(run.status) &&
            run.status !== "cancelled" &&
            team.agents.some((a) => a.paths.length > 0) && (
              <div className="partLinks">
                子任务补丁
                {team.agents
                  .filter((a) => a.paths.length > 0)
                  .map((a) => (
                    <a
                      key={a.id}
                      href={"/api" + path + "/patch?agent=" + a.id}
                      download
                      aria-label={"下载 " + a.id + " 补丁"}
                      title={a.paths.join("、")}
                    >
                      <Download size={14} />
                      {a.id}
                    </a>
                  ))}
              </div>
            )}
          {run.status === "succeeded" && team.engine !== "dsh" && (
            <div className="integrated">
              <GitMerge size={14} />
              已合并 {run.paths.length} 个文件，等待人工审查
            </div>
          )}
        </section>
      )}
      {failure && (
        <div role="alert" className="jobFailure">
          {failure}
        </div>
      )}
      <div className="runRow runTabs">
        <SegmentedControl.Root value={tab} onValueChange={setTab}>
          <SegmentedControl.Item value="logs">
            <Terminal size={15} />
            {actor
              ? (actor === "lead"
                  ? "主 Agent"
                  : actor === "audit"
                    ? "审查"
                    : " " + actor) + " 日志"
              : "实时输出"}
          </SegmentedControl.Item>
          <SegmentedControl.Item value="diff">
            <FileDiff size={15} />
            Git Diff ({run.paths.length})
          </SegmentedControl.Item>
        </SegmentedControl.Root>
        {tab === "diff" && diff && (
          <Button asChild variant="ghost" size="2">
            <a href={"/api" + path + "/patch"} download>
              <Download size={15} />
              下载补丁
            </a>
          </Button>
        )}
      </div>
      {issue && (
        <div role="alert">
          {issue}{" "}
          <Button size="1" onClick={() => retry(attempt + 1)}>
            重新加载
          </Button>
        </div>
      )}
      {tab === "logs" ? (
        <div
          className="runLog"
          role="log"
          ref={log}
          tabIndex={0}
          aria-label="执行日志"
          onScroll={(e) => {
            const t = e.currentTarget;
            follow.current = t.scrollHeight - t.scrollTop - t.clientHeight < 45;
          }}
        >
          {rows
            .filter(
              (r) =>
                !["budget", "frame"].includes(r.kind) &&
                (!actor || r.actor === actor),
            )
            .map((row) => (
              <div className={"logEntry " + row.kind} key={row.id}>
                <time>{clock(row.time)}</time>
                <b>{kinds[row.kind] || row.kind}</b>
                <span>
                  {!actor && row.actor && (
                    <em>
                      {row.actor === "lead"
                        ? "主"
                        : row.actor === "audit"
                          ? "审"
                          : row.actor}
                    </em>
                  )}
                  {row.message}
                </span>
              </div>
            ))}
          {active(run.status) && (
            <div className="logEntry pending">
              <Spinner size="1" />
              <span>
                {run.status === "queued"
                  ? "等待 Worker 接收，请确认执行进程已启动"
                  : labels[run.status]}
              </span>
            </div>
          )}
        </div>
      ) : diff ? (
        <div className="patch" key={page} tabIndex={0}>
          <pre>
            {lines.slice(page * 1000, page * 1000 + 1000).map((line, i) => (
              <span
                key={i}
                className={
                  line.startsWith("+")
                    ? "plus"
                    : line.startsWith("-")
                      ? "minus"
                      : line.startsWith("@@")
                        ? "range"
                        : line.startsWith("diff ")
                          ? "filename"
                          : ""
                }
              >
                {line}
                {"\n"}
              </span>
            ))}
          </pre>
        </div>
      ) : (
        <div className="noPatch">
          {active(run.status)
            ? "任务结束后将在这里显示文件变更。"
            : "没有可用的代码变更。"}
        </div>
      )}
      {lines.length > 1000 && (
        <div className="issuePager">
          <Button
            variant="soft"
            disabled={page === 0}
            onClick={() => toPage(page - 1)}
          >
            上一页
          </Button>
          <span>
            {page + 1} / {Math.ceil(lines.length / 1000)}
          </span>
          <Button
            variant="soft"
            disabled={(page + 1) * 1000 >= lines.length}
            onClick={() => toPage(page + 1)}
          >
            下一页
          </Button>
        </div>
      )}
      <Approval run={run} update={update} visible={tab === "diff"} />
      {tab === "logs" && run.status === "succeeded" && diff && (
        <p className="approvalHint">
          <Button size="1" variant="soft" onClick={() => setTab("diff")}>
            {run.delivery ? "查看审批与发布" : "审查 Git Diff"}
          </Button>
        </p>
      )}
      {!run.room_id && !run.repository && run.verified !== null ? (
        <p className={run.verified ? "passed" : "failed"}>
          {run.verified ? "订单分页回归测试通过" : "订单分页回归测试失败"}
        </p>
      ) : (
        run.repository &&
        !run.checks &&
        !active(run.status) && (
          <p>未运行独立的仓库测试。请审查变更，补丁不会自动提交。</p>
        )
      )}
    </div>
  );
}

export function RunStudio({
  project,
  back,
}: {
  project: Project;
  back: () => void;
}) {
  const url = "/projects/" + project.id + "/runs";
  const { items, setItems, state } = useRows<Run>(url);
  const providers = useRows<Provider>("/providers");
  const [selected, select] = useState<number>();
  const [mode, changeMode] = useState("fixture");
  const [multi, setMulti] = useState(true);
  const [pool, setPool] = useState<string[]>([""]);
  const [choice, choose] = useState("");
  const [linked, setLinked] = useState<Issue>();
  const [prompt, setPrompt] = useState("");
  const [share, confirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const offline = mode === "fixture";
  const options = providers.items
    .filter((p) => !multi || p.vendor === "deepseek")
    .flatMap((p) =>
      p.models
        .filter((m) => /^[\w.:-]{1,140}$/.test(m))
        .map((model) => ({ model, vendor: p.vendor })),
    );
  const chosen = options.find((x) => x.vendor + "/" + x.model === choice);
  const candidates = pool
    .map((value) => options.find((x) => x.vendor + "/" + x.model === value))
    .filter(Boolean);
  const current = items.find((r) => r.id === selected) || items[0];
  const currentId = current?.id;
  const background = items.some(
    (r) =>
      r.id !== currentId &&
      (active(r.status) ||
        tracking(r.delivery?.ci?.state) ||
        ["pending", "publishing"].includes(r.delivery?.state ?? "")),
  );
  const repairId = current?.delivery?.ci?.repair_id;
  const missingChild =
    !!repairId && !items.some((r) => r.id === repairId) && items.length < 30;
  useEffect(() => {
    if (!background && !missingChild) return;
    let alive = true;
    let timer = 0;
    async function refreshHistory() {
      try {
        const rows = await api<Run[]>(url);
        if (alive)
          setItems((prev) => {
            const currentRow = prev.find((r) => r.id === currentId);
            // Keep the open task and its full diff stable when a worker creates a new task.
            if (!currentRow) return prev;
            return [currentRow, ...rows.filter((r) => r.id !== currentId)];
          });
      } catch {
        /* keep viewing the selected run during a network interruption */
      }
      if (alive) timer = window.setTimeout(refreshHistory, 7000);
    }
    timer = window.setTimeout(refreshHistory, missingChild ? 100 : 5500);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [url, currentId, background, missingChild]);
  function update(row: Run) {
    setItems((prev) =>
      prev.map((r) => (r.id === row.id ? { ...r, ...row } : r)),
    );
  }
  async function jump(id: number) {
    try {
      const row = await api<Run>("/runs/" + id);
      setItems((prev) =>
        [row, ...prev.filter((r) => r.id !== id)].sort((a, b) => b.id - a.id),
      );
      select(id);
      if (window.innerWidth <= 740)
        requestAnimationFrame(() =>
          document
            .querySelector(".runView")
            ?.scrollIntoView({ block: "start" }),
        );
    } catch (e) {
      toast.error((e as Error).message);
    }
  }
  async function start() {
    setBusy(true);
    try {
      const run = await api<Run>(
        url,
        offline
          ? { vendor: "fixture", team: multi ? {} : undefined }
          : {
              ...chosen,
              issue: linked
                ? { number: linked.number, version: linked.version }
                : undefined,
              team: multi ? { pool: candidates } : undefined,
              prompt,
              share,
              skills: project.skills,
              sha: project.repository?.sha,
            },
      );
      setItems((prev) => [run, ...prev].slice(0, 30));
      select(run.id);
      confirm(false);
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  const pending = items.some((r) => active(r.status));
  const recent = [...items].sort((a, b) => b.id - a.id);
  return (
    <div className="runner">
      <Button color="gray" variant="ghost" onClick={back}>
        <ArrowLeft size={15} />
        返回项目
      </Button>
      <div className="projectHeading">
        <h1>{project.name}</h1>
        <GithubAccess />
      </div>
      <div className="runGrid">
        <div className="setup">
          <h2>新任务</h2>
          <SegmentedControl.Root
            value={mode}
            onValueChange={(m) => {
              changeMode(m);
              confirm(false);
            }}
          >
            <SegmentedControl.Item value="fixture">
              离线自检
            </SegmentedControl.Item>
            <SegmentedControl.Item value="live">模型执行</SegmentedControl.Item>
          </SegmentedControl.Root>
          <SegmentedControl.Root
            value={multi ? "team" : "solo"}
            onValueChange={(v) => {
              setMulti(v === "team");
              confirm(false);
            }}
          >
            <SegmentedControl.Item value="team">团队协作</SegmentedControl.Item>
            <SegmentedControl.Item value="solo">单 Agent</SegmentedControl.Item>
          </SegmentedControl.Root>
          <div className="runSource">
            <Box size={16} />
            {source(offline ? null : project.repository)}
          </div>
          {project.repository && (
            <IssuePicker
              project={project}
              choose={(item) => {
                setLinked(item);
                changeMode("live");
                setPrompt(item.body || item.title);
                confirm(false);
              }}
            />
          )}
          {!offline && linked && (
            <div className="importedIssue">
              <a
                className="issueRef"
                href={linked.url}
                target="_blank"
                rel="noreferrer"
              >
                #{linked.number} · {linked.title}
              </a>
              {linked.truncated && <p>仅填入前 4800 个字符，请核对原文。</p>}
              <p>标题会附加到任务开头，请检查正文后再发送给模型。</p>
              <Button
                variant="ghost"
                size="1"
                onClick={() => {
                  setLinked(undefined);
                  setPrompt("");
                  confirm(false);
                }}
              >
                清除 Issue
              </Button>
            </div>
          )}
          {offline ? (
            <p>
              {multi
                ? "两个子 Agent 并行修复分页和编写测试。主 Agent 会退回缺少第二页断言的测试，修复后重新验收。"
                : "用 Codex 修复订单分页错误。"}
              自检使用固定模型响应，不读取关联仓库，无需密钥。
            </p>
          ) : (
            <>
              {providers.state ||
                (!options.length ? (
                  <p>
                    {multi
                      ? "团队协作需要验证 DeepSeek 模型，也可以切换到单 Agent。"
                      : "请先到「模型连接」添加密钥并测试连接。"}
                  </p>
                ) : (
                  <label>
                    {multi ? "主 Agent · 规划与审查" : "执行模型"}
                    <select
                      value={choice}
                      onChange={(e) => {
                        choose(e.target.value);
                        confirm(false);
                      }}
                    >
                      <option value="">选择已连接的模型</option>
                      {options.map((x) => (
                        <option
                          key={x.vendor + "/" + x.model}
                          value={x.vendor + "/" + x.model}
                        >
                          {x.vendor} · {x.model}
                        </option>
                      ))}
                    </select>
                  </label>
                ))}
              {multi && !!options.length && (
                <div className="pool">
                  <strong>子 Agent 可用模型</strong>
                  <p>Harness 自主决定是否分工，首个模型为默认子模型。</p>
                  {pool.map((value, i) => (
                    <div className="modelSlot" key={i}>
                      <select
                        aria-label={"子模型 " + (i + 1)}
                        value={value}
                        onChange={(e) => {
                          setPool(
                            pool.map((item, j) =>
                              i === j ? e.target.value : item,
                            ),
                          );
                          confirm(false);
                        }}
                      >
                        <option value="">选择子模型 {i + 1}</option>
                        {options.map((x) => {
                          const key = x.vendor + "/" + x.model;
                          return (
                            <option
                              key={key}
                              value={key}
                              disabled={value !== key && pool.includes(key)}
                            >
                              {x.vendor} · {x.model}
                            </option>
                          );
                        })}
                      </select>
                      {pool.length > 1 && (
                        <Button
                          variant="ghost"
                          color="gray"
                          size="1"
                          onClick={() => {
                            setPool(pool.filter((_, j) => i !== j));
                            confirm(false);
                          }}
                        >
                          移除
                        </Button>
                      )}
                    </div>
                  ))}
                  {pool.length < Math.min(4, options.length) && (
                    <Button
                      variant="soft"
                      onClick={() => {
                        setPool([...pool, ""]);
                        confirm(false);
                      }}
                    >
                      添加模型
                    </Button>
                  )}
                </div>
              )}
              <label>
                任务说明
                <TextArea
                  rows={4}
                  maxLength={6000}
                  value={prompt}
                  onChange={(e) => {
                    setPrompt(e.target.value);
                    confirm(false);
                  }}
                  placeholder={
                    project.repository
                      ? "描述要修改的功能和验收条件"
                      : "请先按订单状态筛选，再按每页两条分页。"
                  }
                />
              </label>
            </>
          )}
          {!offline && project.repository && (
            <p>从 npm 和 PyPI 官方源准备项目依赖，在断网沙箱中开发并检查。</p>
          )}
          {multi && !offline && (
            <p>共享工作区中的改动汇总为一份补丁。审批前不会推送到 GitHub。</p>
          )}
          <div>
            {project.skills.map((name) => (
              <Badge key={name}>{name}</Badge>
            ))}
            {!project.skills.length && (
              <small>未选技能，可在项目编辑中添加</small>
            )}
          </div>
          {!offline && (
            <label className="share">
              <Checkbox
                checked={share}
                onCheckedChange={(v) => confirm(v === true)}
              />
              同意将任务、代码、技能和执行输出发送给所选的{multi ? "全部" : ""}
              模型供应商。
            </label>
          )}
          <Button
            size="3"
            onClick={start}
            loading={busy}
            disabled={
              !!state ||
              pending ||
              (!offline &&
                (!chosen ||
                  !prompt.trim() ||
                  !share ||
                  (multi && candidates.length !== pool.length)))
            }
          >
            <Play size={15} />
            {offline ? "启动自检" : "开始执行"}
          </Button>
        </div>
        {state ||
          (current ? (
            <Output
              jump={jump}
              key={current.id}
              run={current}
              update={update}
            />
          ) : (
            <div className="runPlaceholder">
              <Terminal size={32} strokeWidth={1.5} />
              <strong>等待第一个任务</strong>
              <p>启动后可在这里查看命令、输出与 Git Diff。</p>
            </div>
          ))}
        {!!items.length && (
          <div className="history">
            <h2>
              <Timer size={17} />
              最近任务
            </h2>
            {recent.map((r) => (
              <button
                key={r.id}
                aria-current={r.id === current.id}
                disabled={
                  pending &&
                  !active(r.status) &&
                  !current.repair &&
                  !r.repair &&
                  !r.delivery?.ci
                }
                onClick={() => select(r.id)}
              >
                <span>
                  #{r.id} · {r.team ? "团队 · " : ""}
                  {r.repair
                    ? "CI 返工 · PR #" + r.repair.number
                    : r.vendor === "fixture"
                      ? "离线自检"
                      : r.model}
                  <small>
                    {r.issue ? "Issue #" + r.issue.number + " · " : ""}
                    {date(r.created_at)}
                  </small>
                  {r.delivery && (
                    <small>
                      {r.delivery.result
                        ? "PR #" +
                          r.delivery.result.number +
                          (r.delivery.ci
                            ? " · CI " +
                              (checkStates[r.delivery.ci.state] || "")
                            : "")
                        : r.delivery.state === "rejected"
                          ? "已驳回"
                          : r.delivery.state === "error"
                            ? "发布失败"
                            : r.delivery.state === "approved"
                              ? "已通过"
                              : "发布中"}
                    </small>
                  )}
                </span>
                <Status state={r.status} />
              </button>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
