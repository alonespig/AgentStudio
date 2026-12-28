import { useState, useRef, useEffect } from "react";
import Markdown from "react-markdown";
import gfm from "remark-gfm";
import {
  Link2,
  GitBranch,
  Files as Folder,
  Network,
  NotebookPen,
  PanelsTopLeft,
  PanelRightClose,
  CheckCheck,
  CodeXml,
  GitFork,
  RefreshCw,
  Terminal,
  Copy,
  ArrowDown,
} from "lucide-react";
import { toast } from "sonner";
import { api, type Project } from "./api";
import { Composer, type Seed } from "./Composer";
import { Knowledge } from "./Knowledge";
import { DeliveryBar } from "./DeliveryBar";
import { RunClock } from "./RunClock";
import { Recovery } from "./Recovery";
import { Desktop } from "./Desktop";
import { Files } from "./Files";
import { Branches, Patch } from "./Branches";
import { Approval } from "./GitHub";
import { LocalChecks, Actions } from "./Checks";
import { Modal } from "./shared";
import {
  type Room,
  type Turn,
  type Edit,
  type Branch,
  type Log,
  guard,
  fail,
  status,
  active,
} from "./studio";
import { TeamPanel, Progress } from "./TeamPanel";
const tabs = [
  ["文件", Folder],
  ["分支", GitBranch],
  ["协作", Network],
  ["检查", CheckCheck],
] as const;
const kinds: Record<string, string> = {
  frame: "画面",
  checkpoint: "保存草稿",
  steer: "补充指令",
  peer: "成员沟通",
  status: "进度",
  summary: "思路摘要",
  environment: "环境",
  text: "回复",
  skill: "技能",
  warning: "异常",
  test: "验证",
  edit: "修改",
  command: "命令",
  output: "输出",
  exit: "退出码",
  diff: "改动",
  review: "审查",
  usage: "用量",
  rework: "返工",
};
function Logs({ rows, actor = "" }: { rows: Log[]; actor?: string }) {
  return (
    <div className="journal">
      {rows
        .filter(
          (r) =>
            !["frame", "budget"].includes(r.kind) &&
            (!actor || actor === r.actor),
        )
        .map((r) => (
          <div key={r.id} data-kind={r.kind}>
            <small>
              {r.actor} {kinds[r.kind] || r.kind}
            </small>
            <pre>{r.message}</pre>
          </div>
        ))}
    </div>
  );
}
function Message({
  t,
  rows,
  seed,
  inspect,
  reload,
  main,
  showRecovery,
}: {
  showRecovery: boolean;
  reload: (branch?: string) => void;
  main: string;
  t: Turn;
  rows?: Log[];
  seed: (s: Seed) => void;
  inspect: (s: string) => void;
}) {
  const [history, set] = useState<Log[]>();
  const logs = rows || history || [];
  useEffect(() => {
    if (!rows && (t.status === "failed" || t.status === "cancelled"))
      api<Log[]>("/rooms/" + t.room_id + "/events?rid=" + t.id)
        .then(set)
        .catch(fail);
  }, [t.id, t.status]);
  const last = logs.at(-1);
  const answer =
    t.session?.answer ||
    logs
      .filter(
        (v) =>
          v.kind === "text" &&
          (!v.actor || (t.team?.engine === "dsh" && v.actor === "lead")),
      )
      .map((v) => v.message)
      .join("");
  const usage = t.session?.usage || [];
  const busy = active(t.status);
  return (
    <article className="message">
      <div className="request">{t.prompt}</div>
      {t.session?.resumed_from && (
        <small>续做自 #{t.session.resumed_from}</small>
      )}
      <div className="tools wrap">
        <CodeXml size={16} />
        <strong>{t.session?.lead.name || t.model}</strong>
        <small>{t.session?.branch.split("/").pop()}</small>
        <small
          className={busy ? "working" : t.status === "failed" ? "failed" : ""}
        >
          {t.status === "cancelled" && t.session?.recovery
            ? "已暂停"
            : status[t.status]}
        </small>
        <small>
          {new Date(t.created_at).toLocaleTimeString("zh-CN", {
            hour: "2-digit",
            minute: "2-digit",
          })}
        </small>
      </div>
      {busy && t.team && (
        <Progress team={t.team} onOpen={() => inspect("协作")} />
      )}
      <details
        onToggle={(e) => {
          if (e.currentTarget.open && !rows && !history)
            api<Log[]>("/rooms/" + t.room_id + "/events?rid=" + t.id)
              .then(set)
              .catch(fail);
        }}
      >
        <summary>
          <Terminal size={13} />{" "}
          {busy && last
            ? (kinds[last.kind] || "进度") + "　" + last.message.slice(-54)
            : "执行记录"}
        </summary>
        <Logs rows={logs} />
      </details>
      {answer && (
        <div className="markdown">
          <Markdown
            remarkPlugins={[gfm]}
            components={{
              img: ({ alt }) => <i>{alt}</i>,
              a: ({ href, children }) => (
                <a href={href} rel="noreferrer" target="_blank">
                  {children}
                </a>
              ),
            }}
          >
            {answer}
          </Markdown>
        </div>
      )}
      {t.status === "failed" && (
        <p className="failed">
          {logs.filter((v) => v.kind === "warning").at(-1)?.message}
        </p>
      )}
      {showRecovery && t.session?.recovery && (
        <Recovery turn={t} reload={reload} main={main} />
      )}
      {t.session?.plan?.map((v, i) => (
        <div key={i} className="planRow">
          <strong>
            A{i + 1}　{v.title}
          </strong>
          <p>{v.task}</p>
        </div>
      ))}
      <div className="tools wrap messageActions">
        {t.session?.plan && (
          <button
            className="primary"
            onClick={() =>
              seed({
                text: t.session?.plan
                  ? t.prompt +
                    "\n" +
                    t.session.plan
                      .map((item) => item.title + " " + item.task)
                      .join("\n")
                  : t.prompt,
                turn: t,
              })
            }
          >
            按计划继续
          </button>
        )}
        {t.team &&
          (t.team.engine !== "dsh" ||
            t.team.agents.length > 1 ||
            Object.keys(t.team.board ?? {}).length > 0) && (
            <button onClick={() => inspect("协作")}>
              <Network size={14} />
              查看分工
            </button>
          )}
        {t.session?.preview && (
          <button onClick={() => inspect("检查")}>查看截图</button>
        )}
        {!!t.paths.length && (
          <button onClick={() => inspect("检查")}>
            {t.paths.length} 个文件改动
          </button>
        )}
        {!busy && (
          <button onClick={() => seed({ text: t.prompt, turn: t })}>
            <RefreshCw size={13} />
            再次编辑
          </button>
        )}
        {t.room_id && (
          <button
            title="复制任务链接"
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(
                  location.origin +
                    location.pathname +
                    "#/rooms/" +
                    t.room_id +
                    "/runs/" +
                    t.id,
                );
                toast.success("链接已复制，仅当前账号可查看");
              } catch {
                toast.error("复制链接失败");
              }
            }}
          >
            <Link2 size={14} />
          </button>
        )}
        {!!answer && (
          <button
            title="复制回复"
            onClick={() =>
              navigator.clipboard
                .writeText(answer)
                .then(() => toast.success("已复制"))
                .catch(fail)
            }
          >
            <Copy size={13} />
          </button>
        )}
      </div>
      {!!usage.length && (
        <details>
          <summary>
            {usage.reduce((a, b) => a + b.totalTokens, 0).toLocaleString()}{" "}
            tokens{" "}
            {usage.every((u) => u.cost !== null)
              ? " · 约 ¥" +
                usage.reduce((a, b) => a + (b.cost || 0), 0).toFixed(4)
              : ""}
          </summary>
          {usage.map((u, i) => (
            <p key={i}>
              {u.actor} / {u.model}　输入 {u.totalTokens - u.outputTokens}　缓存{" "}
              {u.cachedInputTokens}　输出 {u.outputTokens}
              {u.cost !== null ? "　¥" + u.cost.toFixed(4) : ""}
            </p>
          ))}
        </details>
      )}
    </article>
  );
}
function Inspector({
  turn,
  tab,
  live,
  jump,
  branches,
  disabled,
  goBranch,
  onDelivery,
  onCheck,
}: {
  branches: Branch[];
  disabled: boolean;
  goBranch: (name: string) => void;
  onDelivery: () => void;
  onCheck: (id: number) => void;
  turn?: Turn;
  tab: string;
  live: Log[];
  jump: (n: number) => void;
}) {
  const [actor, select] = useState(""),
    [data, set] = useState<Turn>(),
    [rows, events] = useState<Log[]>([]);
  const id = turn?.id;
  useEffect(() => {
    if (!turn || active(turn.status)) return;
    let mounted = true;
    api<Turn>("/runs/" + id)
      .then((v) => {
        if (mounted) set(v);
      })
      .catch(fail);
    if (turn.room_id)
      api<Log[]>("/rooms/" + turn.room_id + "/events?rid=" + id)
        .then((v) => {
          if (mounted) events(v);
        })
        .catch(fail);
    return () => {
      mounted = false;
    };
  }, [id, turn?.status]);
  const r = data || turn;
  if (!r)
    return (
      <div className="panelScroll">
        <p>还没有执行记录。</p>
      </div>
    );
  const team = r.team;
  return (
    <div className="panelScroll">
      <h3>
        #{id}　{r.prompt.slice(0, 52)}
      </h3>
      {tab === "协作" ? (
        <>
          {team ? (
            <TeamPanel
              turn={r}
              actor={actor}
              select={select}
              logs={active(r.status) ? live : rows}
              branches={branches}
              disabled={disabled}
              goBranch={goBranch}
              onCheck={onCheck}
            />
          ) : (
            <p>
              本轮为单人任务。选择 DeepSeek 模型并使用自动开发，主 Agent
              可按需邀请成员。
            </p>
          )}
          <h3>{actor || "全部"} 执行记录</h3>
          <Logs rows={active(r.status) ? live : rows} actor={actor} />
        </>
      ) : (
        <>
          {r.session?.source_run && (
            <p>来自团队任务 #{r.session.source_run} 的合并检查</p>
          )}
          {r.session?.preview?.map((p) => (
            <div key={p.width}>
              <h3>
                {p.width}px ·{" "}
                {p.findings.join("，") || "未发现空白页、横向溢出或脚本错误"}
              </h3>
              <a
                target="_blank"
                rel="noreferrer"
                href={"/api/runs/" + id + "/preview/" + p.width}
              >
                <img
                  style={{ maxWidth: "100%" }}
                  alt={p.width + " 像素页面截图"}
                  src={"/api/runs/" + id + "/preview/" + p.width}
                />
              </a>
            </div>
          ))}
          {r.checks?.state && <LocalChecks report={r.checks} />}
          {r.diff ? <Patch value={r.diff} /> : <p>当前没有可展示的补丁。</p>}
          {r.repository && (r.session?.publish_head || r.repair) ? (
            <>
              <Approval
                run={r}
                visible
                update={(v) => {
                  set({ ...r, ...v } as Turn);
                  onDelivery();
                }}
              />
              <Actions run={r} update={(v) => set(v as Turn)} jump={jump} />
            </>
          ) : (
            <p>
              确认修改后，在集成分支点「检查」生成完整补丁，再进行发布审批。
            </p>
          )}
        </>
      )}
    </div>
  );
}
export default function Workbench({
  title,
  id,
  userId,
  linked,
  project,
  refresh,
  dark,
  fork,
}: {
  title: string;
  id: number;
  userId: number;
  linked?: number;
  project: Project;
  refresh: () => void;
  dark: boolean;
  fork: (branch: string) => void;
}) {
  const [room, set] = useState<Room>(),
    [problem, error] = useState(""),
    [panel, display] = useState(""),
    [name, branch] = useState(""),
    [logs, log] = useState<Log[]>([]),
    [seed, fill] = useState<Seed>(),
    [memo, write] = useState(false),
    [inspect, focus] = useState<number>(),
    [external, replace] = useState<Turn>(),
    [width, resize] = useState(49);
  const [older, prepend] = useState<Turn[]>([]);
  const path = "/rooms/" + id;
  const serial = useRef(0),
    scroll = useRef<HTMLDivElement>(null),
    follow = useRef(true);
  const current = room?.runs.at(-1),
    live = active(current?.status) ? current : undefined;
  const b = room?.branches.find((v) => v.name === name) || room?.branches[0];
  const branchProgress = live?.team?.agents
    .map((a) => a.commit || a.branch || "")
    .join("");
  useEffect(() => {
    if (!branchProgress) return;
    let mounted = true;
    const stamp = serial.current;
    api<Room>(path + "?branch=" + encodeURIComponent(name))
      .then((next) => {
        if (mounted && stamp === serial.current)
          set(
            (r) =>
              r && {
                ...r,
                branches: next.branches,
                files: next.files,
                history: next.history,
              },
          );
      })
      .catch(fail);
    return () => {
      mounted = false;
    };
  }, [branchProgress, live?.id, name]);
  async function load(next = name) {
    const stamp = ++serial.current;
    try {
      const v = await api<Room>(path + "?branch=" + encodeURIComponent(next));
      if (stamp === serial.current) {
        set(v);
        branch(next);
        error("");
        refresh();
      }
    } catch (e) {
      if (stamp === serial.current) error((e as Error).message);
    }
  }
  useEffect(() => {
    if (!linked) return;
    let mounted = true;
    api<Turn>("/runs/" + linked)
      .then((v) => {
        if (!mounted) return;
        if (v.room_id !== id) throw Error("任务不属于当前对话");
        focus(v.id);
        if (!active(v.status)) replace(v);
        display(v.team ? "协作" : "检查");
      })
      .catch(fail);
    return () => {
      mounted = false;
    };
  }, [id, linked]);
  useEffect(() => {
    load();
    return () => {
      serial.current++;
    };
  }, [id]);
  useEffect(() => {
    if (!live) return;
    const stream = new EventSource("/api/runs/" + live.id + "/events");
    log([]);
    const patch = (v: Partial<Turn>) =>
      set(
        (r) =>
          r && {
            ...r,
            runs: r.runs.map((t) => (t.id === live.id ? { ...t, ...v } : t)),
          },
      );
    stream.onmessage = (e) => {
      const entry = JSON.parse(e.data);
      log((prev) =>
        prev.length && prev.at(-1)!.id >= entry.id ? prev : [...prev, entry],
      );
    };
    stream.addEventListener("state", (e) => {
      if (e.data === "revoked")
        window.dispatchEvent(new Event("studio-logout"));
      if (active(e.data)) patch({ status: e.data });
    });
    stream.addEventListener("checks", (e) =>
      patch({ checks: JSON.parse(e.data) }),
    );
    stream.addEventListener("team", (e) => patch({ team: JSON.parse(e.data) }));
    stream.addEventListener("end", () => {
      stream.close();
      load(name);
    });
    return () => stream.close();
  }, [live?.id, name]);
  useEffect(() => {
    if (follow.current && scroll.current)
      scroll.current.scrollTop = scroll.current.scrollHeight;
  }, [logs, current?.id, current?.status]);
  function tab(v: string) {
    if (panel !== "文件" || guard()) display(v);
  }
  function seedText(s: Seed) {
    fill(s);
    if (innerWidth <= 1100) tab("");
  }
  if (problem)
    return (
      <div role="alert">
        {problem} <button onClick={() => load()}>重试</button>
      </div>
    );
  if (!room || !b) return <div className="empty">读取工作区…</div>;
  const edit: Edit = async (action, fields = {}) => {
    const v = await api<Branch>(path + "/changes", {
      branch: b.name,
      head: b.head,
      action,
      ...fields,
    });
    await load();
    return v;
  };
  const select = (n: string) => {
    if (guard()) load(n);
  };
  const locked = !!live || room.archived || b.state === "merged";
  const turns = [...older, ...room.runs];
  const interrupted =
    !live &&
    !room.archived &&
    current?.session?.recovery &&
    !current.session.continued &&
    (current.session.recovery.drafts.length > 0 ||
      current.session.recovery.completed.length > 0)
      ? current
      : undefined;
  const target =
    turns.find((t) => t.id === (external?.id ?? inspect)) ||
    external ||
    current;
  function jump(n: number) {
    api<Turn>("/runs/" + n)
      .then((v) => {
        if (v.room_id && v.room_id !== id) throw Error("任务不属于当前对话");
        replace(v);
      })
      .catch(fail);
  }
  return (
    <div className="bench">
      <header className="bar">
        <div className="tools flex">
          <strong className="ellipsis">{title}</strong>
          <button title="会话记忆" onClick={() => write(true)}>
            <NotebookPen size={16} />
          </button>
          <button title="从当前版本派生对话" onClick={() => fork(b.name)}>
            <GitFork size={15} />
          </button>
        </div>
        <div className="tools tabs">
          {tabs.map(([n, Icon]) => (
            <button
              key={n}
              title={n}
              aria-pressed={panel === n}
              onClick={() => {
                tab(panel === n ? "" : n);
                focus(undefined);
                replace(undefined);
              }}
            >
              <Icon size={15} />
              <span>{n}</span>
            </button>
          ))}
          {panel && (
            <button title="收起" onClick={() => tab("")}>
              <PanelRightClose size={15} />
            </button>
          )}
        </div>
      </header>
      <div className="split">
        <div className="discussion">
          <div className="tools location">
            <GitBranch size={14} />
            <select
              aria-label="当前分支"
              value={b.name}
              onChange={(e) => select(e.target.value)}
            >
              {room.branches.map((v) => (
                <option key={v.name} value={v.name}>
                  {v.title} ·{" "}
                  {v.state === "main" ? "工作区" : v.name.split("/").pop()}
                </option>
              ))}
            </select>
            <code>{b.head.slice(0, 7)}</code>
            <button title="刷新工作区" onClick={() => load()}>
              <RefreshCw size={13} />
            </button>
          </div>
          {live && <RunClock turn={live} logs={logs} />}
          {interrupted && (
            <div className="resumePinned">
              <Recovery
                key={interrupted.id}
                turn={interrupted}
                main={room.branches[0].name}
                reload={(next) => {
                  follow.current = true;
                  tab("");
                  void load(next);
                }}
              />
            </div>
          )}
          {!live && !interrupted && room.handoff && (
            <DeliveryBar
              key={[
                room.id,
                room.handoff.head,
                room.handoff.run,
                JSON.stringify(room.branches),
              ].join("/")}
              room={room}
              reload={(main) => {
                if (main) {
                  follow.current = true;
                  tab("");
                  focus(undefined);
                  replace(undefined);
                }
                void load(main ? "" : name);
              }}
              inspect={(n) => {
                focus(n);
                replace(undefined);
                tab("协作");
              }}
              jump={(n) => {
                jump(n);
                tab("检查");
              }}
            />
          )}
          <div
            className="timeline"
            ref={scroll}
            onScroll={(e) => {
              const el = e.currentTarget;
              follow.current =
                el.scrollHeight - el.clientHeight - el.scrollTop < 80;
            }}
          >
            {turns.length > 0 && turns.length % 25 === 0 && (
              <button
                onClick={() =>
                  api<Room>(path + "?before=" + turns[0].id)
                    .then((v) => {
                      if (!v.runs.length) toast.info("已到最早记录");
                      else prepend([...v.runs, ...older]);
                    })
                    .catch(fail)
                }
              >
                加载更早记录
              </button>
            )}
            {!turns.length && (
              <div className="intro">
                <div className="tools">
                  <PanelsTopLeft size={17} />
                  {room.repository?.full_name || project.name}
                </div>
                <h1>从哪里开始？</h1>
                <button
                  onClick={() =>
                    seedText({
                      text: "请阅读项目的入口和目录结构，梳理核心模块与调用关系。",
                      action: "ask",
                    })
                  }
                >
                  了解项目结构
                </button>
                <button
                  onClick={() =>
                    seedText({
                      text: "请先分析需求和依赖，提出可并行的开发计划。\n",
                      action: "plan",
                    })
                  }
                >
                  让主 Agent 规划
                </button>
                <button onClick={() => seedText({ text: "", action: "team" })}>
                  配置自动协作
                </button>
              </div>
            )}
            {turns.map((t) => (
              <Message
                key={t.id}
                t={t}
                seed={seedText}
                showRecovery={
                  interrupted?.id !== t.id && !live && !room.archived
                }
                main={room.branches[0].name}
                reload={(branch) => {
                  follow.current = true;
                  tab("");
                  void load(branch);
                }}
                rows={live?.id === t.id ? logs : undefined}
                inspect={(v) => {
                  focus(t.id);
                  replace(undefined);
                  tab(v);
                }}
              />
            ))}
          </div>
          {!!turns.length && (
            <button
              className="bottom"
              title="回到底部"
              onClick={() => {
                follow.current = true;
                scroll.current?.scrollTo(0, scroll.current.scrollHeight);
              }}
            >
              <ArrowDown size={14} />
            </button>
          )}
          <Composer
            room={room}
            project={project}
            branch={b}
            seed={seed}
            live={live}
            setPanel={tab}
            userId={userId}
            reload={(t) => {
              follow.current = true;
              focus(undefined);
              replace(undefined);
              if (t) set({ ...room, runs: [...room.runs, t] });
              refresh();
            }}
          />
        </div>
        {panel && (
          <div className="sidePane" style={{ width: width + "%" }}>
            <div
              className="resize"
              onPointerDown={(e) =>
                e.currentTarget.setPointerCapture(e.pointerId)
              }
              onPointerMove={(e) => {
                if (e.currentTarget.hasPointerCapture(e.pointerId)) {
                  const rect =
                    e.currentTarget.parentElement!.parentElement!.getBoundingClientRect();
                  resize(
                    Math.max(
                      34,
                      Math.min(
                        66,
                        (100 * (rect.right - e.clientX)) / rect.width,
                      ),
                    ),
                  );
                }
              }}
            />
            {panel === "文件" ? (
              <>
                <Files
                  key={b.name}
                  room={room}
                  branch={b}
                  dark={dark}
                  edit={edit}
                  locked={
                    locked &&
                    !(
                      live?.session?.mode === "ide" &&
                      live.status === "running" &&
                      live.session.branch === b.name
                    )
                  }
                  quote={(s) => seedText({ text: "请看这段代码\n" + s })}
                />
                <Desktop
                  room={room}
                  branch={b}
                  live={live}
                  logs={logs}
                  locked={locked}
                  reload={() => void load()}
                />
              </>
            ) : panel === "分支" ? (
              <Branches
                room={room}
                branch={b}
                edit={edit}
                select={select}
                locked={locked}
                ask={(s) => seedText({ text: s, action: "solo" })}
              />
            ) : (
              <Inspector
                key={target?.id}
                turn={target}
                tab={panel}
                live={logs}
                disabled={!!live || room.archived}
                branches={room.branches}
                goBranch={(n) => {
                  select(n);
                  tab("分支");
                }}
                onCheck={(n) => {
                  follow.current = true;
                  focus(n);
                  replace(undefined);
                  tab("检查");
                  void load("");
                }}
                onDelivery={() => void load()}
                jump={jump}
              />
            )}
          </div>
        )}
      </div>
      {memo && (
        <Modal
          title="会话记忆"
          action="保存"
          close={() => write(false)}
          submit={async (data) => {
            await api(path, { memory: data.get("memory") }, "PATCH");
            write(false);
            load();
          }}
        >
          <p>后续每一轮都会附带这里的约定，以及最近八轮成功任务的摘要。</p>
          <textarea
            name="memory"
            maxLength={4000}
            defaultValue={room.memory}
            rows={4}
            style={{ width: "100%" }}
          />
          <Knowledge pid={project.id} turns={turns} />
        </Modal>
      )}
    </div>
  );
}
