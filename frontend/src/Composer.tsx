import { useState, useRef, useEffect } from "react";
import {
  ArrowUp,
  Square,
  Settings2,
  Paperclip,
  Play,
  Network,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { api, type Project, type Provider, type Skill } from "./api";
import type { Agent } from "./Library";
import { IssuePicker, type Issue } from "./GitHub";
import { useRows } from "./shared";
import { type Turn, type Room, type Branch, fail, agentKey } from "./studio";

const toggle = (arr: string[], key: string) =>
  arr.includes(key) ? arr.filter((v) => v !== key) : [...arr, key];
const modes = {
  auto: "自动开发",
  solo: "单人开发",
  ask: "提问",
  plan: "先规划",
};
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
      leader ||
      choices.find((s) => s === "deepseek/deepseek-v4-pro") ||
      choices.find((s) => s.endsWith("-pro")) ||
      choices[0] ||
      "";
  const [members, assign] = useState<string[]>([]);
  const deepseek = choices.filter((c) => c.startsWith("deepseek/"));
  const flash = deepseek.find((c) => c.endsWith("-flash"));
  const [prompt, type] = useState("");
  const promptText = prompt.trim();
  const mention = choices.find(
    (k) => k.startsWith("@") && promptText.startsWith(k + " "),
  );
  const lead = mention || head;
  const leadProfile = agents.items.find((a) => agentKey(a) === lead);
  const leadRoute = leadProfile
    ? leadProfile.vendor + "/" + leadProfile.model
    : lead;
  const sharedEngine =
    leadRoute.startsWith("deepseek/") &&
    !leadProfile?.readonly &&
    leadProfile?.tools !== false;
  const explicit = members.filter((c) => deepseek.includes(c));
  const pool = explicit.length
    ? explicit
    : Array.from(new Set([flash || leadRoute, leadRoute]));
  const [mode, change] = useState("auto"),
    [shared, allow] = useState(false),
    [busy, wait] = useState(false);
  const [config, configure] = useState(false),
    [selected, select] = useState(project.skills),
    [issue, choose] = useState<Issue>();
  const input = useRef<HTMLTextAreaElement>(null);
  const key = "team:" + userId + ":" + project.id;
  const [actor, direct] = useState("all");
  const [remember, recall] = useState(true);
  const [engine, useEngine] = useState("codex");
  const execution = mode === "auto" ? (sharedEngine ? "team" : "solo") : mode;
  const multi = execution === "team";
  useEffect(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(key + ":models") || "[]");
      if (Array.isArray(saved))
        assign(saved.filter((v) => typeof v === "string"));
    } catch {
      assign([]);
    }
  }, [key]);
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
      change(t.team ? "auto" : t.session.mode === "ask" ? "ask" : "solo");
      pick(agentKey(t.session.lead));
      useEngine(t.session.engine === "pi" ? "pi" : "codex");
      assign(t.team?.engine === "dsh" ? t.team.pool.map(agentKey) : []);
      select(t.session.skills);
      configure(!!t.team);
    } else if (seed.action) {
      change(seed.action === "team" ? "auto" : seed.action);
      configure(seed.action === "team");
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
          actor:
            live.team?.engine === "dsh" ? "lead" : live.team ? actor : "solo",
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
    wait(true);
    try {
      const t = await api<Turn>("/rooms/" + room.id + "/turns", {
        head: branch.head,
        branch: branch.name,
        mode: check ? "check" : execution,
        leader: mention || head,
        members: multi && !check ? pool : [],
        skills: selected,
        share: shared,
        engine: multi && !check ? "dsh" : engine,
        remember,
        prompt: check ? "" : text,
        issue: issue && { number: issue.number, version: issue.version },
      });
      if (!check) {
        type("");
        choose(undefined);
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
          {multi ? (
            <div className="harnessConfig">
              <strong>DeepSeek Harness</strong>
              <p>
                主 Agent 根据任务决定是否分工、创建多少个子
                Agent。所有成员共享当前工作区。
              </p>
              <div className="tools wrap">
                <span>子模型</span>
                {deepseek.map((c) => (
                  <label key={c}>
                    <input
                      type="checkbox"
                      checked={pool.includes(c)}
                      disabled={pool.length === 1 && pool[0] === c}
                      onChange={() => {
                        const next = toggle(pool, c);
                        assign(next);
                        localStorage.setItem(
                          key + ":models",
                          JSON.stringify(next),
                        );
                        allow(false);
                      }}
                    />
                    {c.slice(9)}
                  </label>
                ))}
                {explicit.length > 0 && (
                  <button
                    onClick={() => {
                      assign([]);
                      localStorage.removeItem(key + ":models");
                      allow(false);
                    }}
                  >
                    恢复默认
                  </button>
                )}
              </div>
              <small>
                默认委派给 {pool[0]?.slice(9)}
                ，主 Agent 也可以从勾选的模型中按需选择。
              </small>
            </div>
          ) : (
            <div className="tools wrap">
              <label>
                执行引擎{" "}
                <select
                  value={engine}
                  onChange={(e) => useEngine(e.target.value)}
                >
                  <option value="codex">Codex App Server</option>
                  <option value="pi">Pi Agent</option>
                </select>
              </label>
            </div>
          )}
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
              configure(false);
            }}
          >
            {Object.entries(modes).map(([v, n]) => (
              <option key={v} value={v}>
                {v === "auto"
                  ? sharedEngine
                    ? "Harness · 自动"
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
            onChange={(e) => {
              pick(e.target.value);
              allow(false);
            }}
          >
            {!choices.length && <option>未连接模型</option>}
            {choices.map((c) => (
              <option key={c} value={c}>
                {c.replace(/^deepseek\//, "")}
              </option>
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
                {live.team && live.team.engine !== "dsh" && (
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
      {!live && multi && (
        <div className="autoTeam">
          <Network size={14} />
          按需分工 · 共享当前工作区
          <button onClick={() => configure(!config)} title="配置子模型">
            {pool.map((c) => c.slice(9)).join(" / ")}
          </button>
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
