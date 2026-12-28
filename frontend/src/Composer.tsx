import { useState, useRef, useEffect } from "react";
import {
  ArrowUp,
  Square,
  Plus,
  Trash2,
  Settings2,
  Paperclip,
  Play,
  ListTree,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { api, type Project, type Provider, type Skill } from "./api";
import type { Agent } from "./Library";
import { IssuePicker, type Issue } from "./GitHub";
import { useRows } from "./shared";
import {
  type Task,
  type Turn,
  type Room,
  type Branch,
  fail,
  agentKey,
} from "./studio";

const toggle = (arr: string[], key: string) =>
  arr.includes(key) ? arr.filter((v) => v !== key) : [...arr, key];
const modes = {
  auto: "自动",
  solo: "单人开发",
  ask: "提问",
  plan: "先规划",
  team: "团队执行",
};
// Keep small edits on the current branch. Explicit mode selection always wins.
function autoTeam(prompt: string) {
  const text = prompt.trim();
  if (
    /只读|不要拆|无需拆|别拆|单个?\s*agent|不要.*(?:团队|多\s*agent)|只改一个文件/i.test(
      text,
    )
  )
    return false;
  return (
    /多\s*agent|并行开发|拆分(?:为|成|任务)|分成.{0,6}子任务|分工协作|前后端/i.test(
      text,
    ) ||
    (/前端|页面|组件|UI\b/i.test(text) && /后端|数据库|服务端/i.test(text)) ||
    (/新增|实现|重构|开发/.test(text) &&
      /补充?[^。]{0,6}测试|单元测试|集成测试/.test(text))
  );
}
function blank(): Task {
  return {
    title: "",
    task: "",
    slot: 1,
    auto: true,
    analysis: false,
    review: false,
    slug: "",
    depends_on: [],
    paths: [],
    skills: [],
  };
}
function TaskList({
  tasks,
  set,
  pool,
  skills,
}: {
  tasks: Task[];
  set: (rows: Task[]) => void;
  pool: string[];
  skills: Skill[];
}) {
  return (
    <div className="taskList">
      {tasks.map((t, i) => {
        const update = (p: Partial<Task>) =>
          set(tasks.map((v, j) => (i === j ? { ...v, ...p } : v)));
        return (
          <div key={i} className="job">
            <div className="tools">
              <strong>A{i + 1}</strong>
              <input
                className="flex"
                placeholder="子任务名称"
                value={t.title}
                maxLength={60}
                onChange={(e) => update({ title: e.target.value })}
              />
              <select
                aria-label="职责"
                value={t.analysis ? "analysis" : t.review ? "review" : "code"}
                onChange={(e) =>
                  update({
                    analysis: e.target.value === "analysis",
                    review: e.target.value === "review",
                  })
                }
              >
                <option value="code">开发</option>
                <option value="analysis">分析</option>
                <option value="review">验收</option>
              </select>
              <button
                aria-label="移除任务"
                onClick={() =>
                  set(
                    tasks
                      .filter((_, j) => i !== j)
                      .map((v) => ({
                        ...v,
                        depends_on: v.depends_on
                          .filter((n) => n !== i + 1)
                          .map((n) => (n > i + 1 ? n - 1 : n)),
                      })),
                  )
                }
              >
                <Trash2 size={14} />
              </button>
            </div>
            <textarea
              rows={2}
              value={t.task}
              placeholder="负责哪些文件，怎样算完成？"
              maxLength={2400}
              onChange={(e) => update({ task: e.target.value })}
            />
            <div className="tools wrap">
              <select
                aria-label="子任务 Agent"
                value={t.auto ? 0 : t.slot}
                onChange={(e) =>
                  update({
                    auto: e.target.value === "0",
                    slot: +e.target.value || 1,
                  })
                }
              >
                <option value="0">自动分配</option>
                {pool.map((k, n) => (
                  <option key={n} value={n + 1}>
                    {k}
                  </option>
                ))}
              </select>
              <select
                aria-label="子任务引擎"
                value={t.engine || ""}
                onChange={(e) => update({ engine: e.target.value || null })}
              >
                <option value="">默认引擎</option>
                <option value="codex">Codex</option>
                <option value="pi">Pi</option>
              </select>
              {!t.analysis && !t.review && (
                <input
                  className="flex"
                  placeholder="分支后缀（默认 A 号）"
                  value={t.slug}
                  maxLength={50}
                  onChange={(e) => update({ slug: e.target.value })}
                />
              )}
            </div>
            {i > 0 && (
              <div className="tools wrap">
                依赖{" "}
                {tasks.slice(0, i).map((v, j) => (
                  <label key={j} title={v.title}>
                    <input
                      type="checkbox"
                      checked={t.depends_on.includes(j + 1)}
                      onChange={() =>
                        update({
                          depends_on: t.depends_on.includes(j + 1)
                            ? t.depends_on.filter((n) => n !== j + 1)
                            : [...t.depends_on, j + 1],
                        })
                      }
                    />{" "}
                    A{j + 1}
                  </label>
                ))}
              </div>
            )}
            <details>
              <summary>技能与路径限制</summary>
              <input
                style={{ width: "100%" }}
                placeholder="允许修改的路径，用逗号分隔"
                value={t.paths.join(",")}
                onChange={(e) => update({ paths: e.target.value.split(",") })}
              />
              {skills.map((s) => (
                <label key={s.id}>
                  <input
                    type="checkbox"
                    checked={t.skills.includes(s.id)}
                    onChange={() => update({ skills: toggle(t.skills, s.id) })}
                  />
                  {s.title}
                </label>
              ))}
            </details>
          </div>
        );
      })}
      <button
        disabled={tasks.length >= 6}
        onClick={() => set([...tasks, blank()])}
      >
        <Plus size={14} />
        添加子任务
      </button>
    </div>
  );
}
export type Seed = { text: string; turn?: Turn; action?: string };
export function Composer({
  room,
  branch,
  project,
  live,
  reload,
  seed,
  setPanel,
  userId,
}: {
  room: Room;
  branch: Branch;
  project: Project;
  live?: Turn;
  reload: (t?: Turn) => void;
  seed?: Seed;
  setPanel: (tab: string) => void;
  userId: number;
}) {
  const providers = useRows<Provider>("/providers"),
    agents = useRows<Agent>("/agents"),
    skills = useRows<Skill>("/skills");
  const choices = [
    ...agents.items.map(agentKey),
    ...providers.items
      .filter((p) => p.checked_at)
      .flatMap((p) => p.models.map((m) => p.vendor + "/" + m)),
  ];
  const [leader, pick] = useState(""),
    head =
      leader || choices.find((s) => s.endsWith("-pro")) || choices[0] || "";
  const [members, assign] = useState<string[]>([]);
  const flash = head.endsWith("-pro")
    ? choices.find(
        (v) =>
          v === head.split("/")[0] + "/deepseek-flash" ||
          v === head.replace(/-pro$/, "-flash"),
      )
    : undefined;
  const [smart, route] = useState(true);
  const pool = members.length
    ? members
    : smart && flash
      ? [flash, head]
      : [flash || head];
  const [mode, change] = useState("auto"),
    [prompt, type] = useState(""),
    [shared, allow] = useState(false),
    [busy, wait] = useState(false);
  const [tasks, set] = useState<Task[]>([]),
    [config, configure] = useState(false),
    [selected, select] = useState(project.skills),
    [issue, choose] = useState<Issue>();
  const input = useRef<HTMLTextAreaElement>(null);
  const key = "team:" + userId + ":" + project.id;
  const [template, save] = useState(() => localStorage.getItem(key));
  const [actor, direct] = useState("all");
  const [dialogue, discuss] = useState(true);
  const [remember, recall] = useState(true);
  const [engine, useEngine] = useState("codex"),
    [memberEngine, member] = useState("codex");
  const execution =
    mode !== "auto"
      ? mode
      : branch.state === "main" && autoTeam(prompt)
        ? "team"
        : "solo";
  const multi = execution === "plan" || execution === "team";
  useEffect(() => {
    const key = "compare-" + room.id;
    const text = sessionStorage.getItem(key);
    if (text) {
      type(text);
      sessionStorage.removeItem(key);
    }
  }, [room.id]);
  useEffect(() => {
    if (!seed) return;
    type(seed.text);
    const t = seed.turn;
    if (t?.session) {
      change(
        t.session.plan
          ? "team"
          : ["check", "preview"].includes(t.session.mode)
            ? "solo"
            : t.session.mode,
      );
      set(
        t.session.plan || (t.team as { manual?: Task[] } | null)?.manual || [],
      );
      pick(agentKey(t.session.lead));
      route(t.team?.smart ?? true);
      useEngine(t.session.engine || "codex");
      member(t.team?.member_engine || "codex");
      discuss(t.team?.dialogue ?? true);
      assign(t.team?.pool.map(agentKey) || []);
      select(t.session.skills);
      configure(!!t.team);
    } else if (seed.action) {
      change(seed.action);
      configure(seed.action === "team");
      if (seed.action === "team") set([blank()]);
    }
    input.current?.focus();
  }, [seed]);
  async function submit(check = false) {
    if (busy) return;
    if (live) {
      if (!prompt.trim()) return;
      wait(true);
      try {
        await api("/runs/" + live.id + "/steer", {
          actor: live.team ? actor : "solo",
          message: prompt,
        });
        type("");
        toast.success("已排队，送达情况见执行记录");
      } catch (e) {
        fail(e);
      } finally {
        wait(false);
      }
      return;
    }
    if (document.querySelector("[data-unsaved=true]"))
      return toast.error("请先保存编辑中的文件");
    const text = prompt.trim();
    if (!check && (!text || !head)) return toast.error("请配置模型并填写需求");
    if (!check && !shared) return toast.error("请先确认发送给所选模型");
    const mention = choices.find(
      (k) => k.startsWith("@") && text.startsWith(k + " "),
    );
    wait(true);
    try {
      const t = await api<Turn>("/rooms/" + room.id + "/turns", {
        head: branch.head,
        branch: branch.name,
        mode: check ? "check" : execution,
        leader: mention || head,
        members: multi && !check ? pool : [],
        tasks:
          mode === "team" && !check
            ? tasks.map((t) => ({
                ...t,
                paths: t.paths.map((v) => v.trim()).filter(Boolean),
              }))
            : [],
        skills: selected,
        share: shared,
        engine,
        member_engine: memberEngine,
        dialogue,
        remember,
        smart,
        prompt: check ? "" : text,
        issue: issue && { number: issue.number, version: issue.version },
      });
      if (!check) {
        type("");
        choose(undefined);
        set([]);
        configure(false);
        change("auto");
      }
      reload(t);
      if (check || multi) setPanel("");
    } catch (e) {
      fail(e);
    } finally {
      wait(false);
    }
  }
  const folders = Array.from(
    new Set(
      room.files
        .filter((s) => /(^|\/)(index\.html|package\.json)$/.test(s))
        .map((s) => (s.includes("/") ? s.slice(0, s.lastIndexOf("/")) : ".")),
    ),
  );
  async function preview() {
    if (busy || live || document.querySelector("[data-unsaved=true]"))
      return toast.error("请先完成当前操作并保存文件");
    const folder =
      folders.length === 1
        ? folders[0]
        : window.prompt("预览目录，可选 " + folders.join("、"), folders[0]);
    if (!folder) return;
    wait(true);
    try {
      const t = await api<Turn>("/rooms/" + room.id + "/turns", {
        branch: branch.name,
        head: branch.head,
        mode: "preview",
        folder,
      });
      reload(t);
      setPanel("检查");
    } catch (e) {
      fail(e);
    } finally {
      wait(false);
    }
  }
  if (live?.session?.mode === "ide")
    return (
      <div className="locked">
        开发沙箱已占用本轮工作区。
        <button onClick={() => setPanel("文件")}>查看终端</button>{" "}
        <button
          onClick={() => api("/runs/" + live.id + "/cancel", {}).catch(fail)}
        >
          结束沙箱
        </button>
      </div>
    );
  if (room.archived || branch.state === "merged")
    return (
      <div className="locked">
        当前{room.archived ? "会话已归档" : "分支已合并"}，仅可查看。
      </div>
    );
  return (
    <div className="composer">
      {config && (
        <div className="options">
          <div className="tools">
            <strong className="flex">本轮配置</strong>
            <button onClick={() => configure(false)}>
              <X size={14} />
            </button>
          </div>
          <div className="tools wrap">
            <label>
              {multi ? "主控引擎" : "执行引擎"}{" "}
              <select
                value={engine}
                onChange={(e) => useEngine(e.target.value)}
              >
                <option value="codex">Codex App Server</option>
                <option value="pi">Pi Agent</option>
              </select>
            </label>
            {multi && (
              <label>
                成员引擎{" "}
                <select
                  value={memberEngine}
                  onChange={(e) => member(e.target.value)}
                >
                  <option value="codex">Codex App Server</option>
                  <option value="pi">Pi Agent</option>
                </select>
              </label>
            )}
          </div>
          <div className="tools wrap">
            技能{" "}
            {skills.items.map((s) => (
              <label key={s.id}>
                <input
                  type="checkbox"
                  checked={selected.includes(s.id)}
                  onChange={() => select(toggle(selected, s.id))}
                />
                {s.title}
              </label>
            ))}
          </div>
          <label title="引用项目记忆，验证成功后记录文件名和检查项">
            <input
              type="checkbox"
              checked={remember}
              onChange={(e) => recall(e.target.checked)}
            />
            使用并积累项目记忆
          </label>
          {multi && (
            <>
              <div className="tools wrap">
                <strong>执行成员</strong>
                <label title="仅使用已选的原始模型。复杂或高风险任务交给 Pro，常规开发交给 Flash，固定角色与手动指定优先">
                  <input
                    type="checkbox"
                    checked={smart}
                    onChange={(e) => route(e.target.checked)}
                  />
                  智能路由
                </label>
                <label title="成员可以共享信息，遇到问题可在授权成员中发起一次只读求助，会消耗额外模型用量">
                  <input
                    type="checkbox"
                    checked={dialogue}
                    onChange={(e) => discuss(e.target.checked)}
                  />
                  成员互助
                </label>
                <button
                  onClick={() => {
                    const val = JSON.stringify({
                      head,
                      pool,
                      tasks,
                      smart,
                      dialogue,
                      engine,
                      memberEngine,
                    });
                    localStorage.setItem(key, val);
                    save(val);
                    toast.success("已保存到本机当前项目");
                  }}
                >
                  保存模板
                </button>
                {template && (
                  <button
                    onClick={() => {
                      const v = JSON.parse(template);
                      pick(v.head);
                      assign(v.pool);
                      set(v.tasks);
                      route(v.smart ?? false);
                      discuss(v.dialogue ?? true);
                      useEngine(v.engine || "codex");
                      member(v.memberEngine || "codex");
                      change("team");
                    }}
                  >
                    载入模板
                  </button>
                )}
              </div>
              {choices.map((c) => (
                <label key={c}>
                  <input
                    type="checkbox"
                    checked={members.includes(c)}
                    disabled={!members.includes(c) && members.length >= 6}
                    onChange={() => {
                      const next = toggle(members, c);
                      assign(next);
                      set(
                        tasks.map((t) => ({
                          ...t,
                          slot: Math.max(1, next.indexOf(pool[t.slot - 1]) + 1),
                        })),
                      );
                    }}
                  />{" "}
                  {c}
                </label>
              ))}
              {!members.length && (
                <small>默认使用 {pool.join("、")}，手动指定优先。</small>
              )}
              {mode === "team" ? (
                <TaskList
                  tasks={tasks}
                  set={set}
                  pool={pool}
                  skills={skills.items}
                />
              ) : (
                <p>
                  {mode === "auto"
                    ? "提交后将自动分工，选择「团队执行」可手动分配。"
                    : "生成计划后可编辑分工，再确认执行。"}
                </p>
              )}
            </>
          )}
        </div>
      )}
      <div className="inputBox">
        {issue && (
          <button onClick={() => choose(undefined)}>
            #{issue.number} {issue.title} <X size={12} />
          </button>
        )}
        <textarea
          ref={input}
          rows={3}
          maxLength={6000}
          value={prompt}
          placeholder={
            head
              ? "描述需求，或 @角色 指定本轮负责人…"
              : "先在「模型连接」中验证一个模型，也可直接编辑文件"
          }
          onChange={(e) => type(e.target.value)}
          onKeyDown={(e) => {
            if (
              e.key === "Enter" &&
              !e.shiftKey &&
              !e.nativeEvent.isComposing
            ) {
              e.preventDefault();
              void submit();
            }
          }}
        />
        <div className="tools wrap">
          <select
            aria-label="开发方式"
            value={mode}
            onChange={(e) => {
              change(e.target.value);
              configure(["team", "plan"].includes(e.target.value));
            }}
          >
            {Object.entries(modes).map(([v, n]) => (
              <option key={v} value={v}>
                {v === "auto" && mode === "auto" && prompt.trim()
                  ? multi
                    ? "自动 · 团队"
                    : "自动 · 单人"
                  : n}
              </option>
            ))}
          </select>
          <select
            className="flex"
            title="主 Agent"
            aria-label="主 Agent"
            value={head}
            onChange={(e) => pick(e.target.value)}
          >
            {!choices.length && <option>未连接模型</option>}
            {choices.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
          <button
            title="配置角色和技能"
            aria-pressed={config}
            onClick={() => configure(!config)}
          >
            <Settings2 size={16} />
          </button>
          <label title="附加文本文件" className="attach">
            <Paperclip size={16} />
            <input
              type="file"
              hidden
              onChange={async (e) => {
                const f = e.target.files?.[0];
                if (!f) return;
                if (f.size > 20000) return toast.error("仅支持小型文本文件");
                const s = prompt + "\n" + f.name + "\n" + (await f.text());
                if (s.length > 6000 || s.includes("\0"))
                  return toast.error("请使用较短的纯文本");
                type(s);
              }}
            />
          </label>
          {live &&
            live.session &&
            !["check", "preview"].includes(live.session.mode) && (
              <>
                {live.team && (
                  <select
                    aria-label="指令接收者"
                    value={actor}
                    onChange={(e) => direct(e.target.value)}
                  >
                    <option value="all">全队</option>
                    {live.team.agents.map((a) => (
                      <option key={a.id}>{a.id}</option>
                    ))}
                  </select>
                )}
                <button
                  disabled={busy || !prompt.trim() || live.status !== "running"}
                  onClick={() => submit()}
                >
                  补充指令
                </button>
              </>
            )}
          {live ? (
            <button
              className="send"
              title={
                ["team", "solo"].includes(live.session?.mode || "")
                  ? "暂停并保留最近草稿"
                  : "停止"
              }
              onClick={() =>
                api("/runs/" + live.id + "/cancel", {}).catch(fail)
              }
            >
              <Square size={15} fill="currentColor" />
              {["team", "solo"].includes(live.session?.mode || "")
                ? " 暂停"
                : ""}
            </button>
          ) : (
            <button
              className="send"
              title="发送"
              disabled={busy || !prompt.trim() || !head}
              onClick={() => submit()}
            >
              <ArrowUp size={18} />
            </button>
          )}
        </div>
      </div>
      {!live && mode === "auto" && multi && (
        <div className="autoTeam">
          将由主 Agent 拆分任务 · {pool.join("、")}{" "}
          <button onClick={() => change("solo")}>改用单人</button>
        </div>
      )}
      <div className="tools wrap footTools">
        <label>
          <input
            type="checkbox"
            checked={shared}
            onChange={(e) => allow(e.target.checked)}
          />
          允许发送代码、技能、对话{remember ? "及项目记忆" : ""}给所选模型
        </label>
        <button
          title="手动创建子任务"
          onClick={() => {
            change("team");
            configure(true);
            if (!tasks.length) set([blank()]);
          }}
        >
          <ListTree size={14} />
          分工
        </button>
        {room.repository && (
          <IssuePicker
            project={project}
            choose={(i) => {
              choose(i);
              type(i.title);
            }}
          />
        )}
        {!!folders.length && (
          <button disabled={!!live || busy} onClick={preview}>
            预览
          </button>
        )}
        <button disabled={!!live || busy} onClick={() => submit(true)}>
          <Play size={13} />
          检查
        </button>
      </div>
    </div>
  );
}
