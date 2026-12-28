import { useEffect, useState } from "react";
import {
  Check,
  GitMerge,
  GitPullRequest,
  GitBranch,
  ChevronRight,
  X,
  AlertTriangle,
  FileDiff,
} from "lucide-react";
import { api } from "./api";
import { type Room, type Turn, type Handoff, guard, fail } from "./studio";
import { Patch, decode, encode, type Conflict } from "./Branches";
import { Approval } from "./GitHub";
import { LocalChecks, Actions } from "./Checks";
import "./delivery.css";

type Props = {
  room: Room;
  reload: (main?: boolean) => void;
  jump: (id: number) => void;
  inspect: (id: number) => void;
};
type Preview = {
  fingerprint?: string;
  patch?: string;
  branch?: string;
  conflicts?: Record<string, Conflict>;
  check?: number;
};
type Fixes = Record<string, Record<string, string | null>>;
type Stage = Omit<Handoff, "head">;

const copy: Record<string, [string, string]> = {
  team: ["主 Agent 已通过审查", "审查并合并"],
  branches: ["分支改动待核对", "审查并合并"],
  check: ["工作区有新提交", "检查当前改动"],
  failed: ["检查未完成或未通过", "查看原因"],
  local: ["工作区已检查", "查看结果"],
  review: ["工作区已就绪", "审查最终差异"],
  approved: ["已通过人工审批", "创建 GitHub PR"],
  pending: ["正在排队发布", "查看发布状态"],
  publishing: ["正在创建 GitHub PR", "查看发布状态"],
  published: ["PR 已创建，合并由 GitHub 管理", "查看 PR 和 CI"],
  error: ["发布未完成", "核对并重试"],
  rejected: ["此版本已驳回", "查看意见"],
  stale: ["项目基线已变化，请从最新版本新建对话", ""],
};
function BranchReview({
  room,
  item,
  reload,
  inspect,
}: Props & { item: Stage }) {
  const branches = room.branches.filter((b) => item.branches?.includes(b.name));
  const [selected, select] = useState(branches.map((b) => b.name));
  const [result, set] = useState<Preview>();
  const [fixes, fix] = useState<Fixes>({});
  const [busy, wait] = useState(false);
  const [checked, confirm] = useState(false);
  const [error, report] = useState("");
  const [team, load] = useState<Turn>();
  const target = room.branches[0].head;
  const manual = item.action !== "team";
  const conflict = result?.branch;
  const resolved = (conflict && fixes[conflict]) || {};
  const update = async (submit = false) => {
    if (submit && (!checked || !result?.fingerprint || !guard())) return;
    wait(true);
    report("");
    try {
      if (!manual) {
        if (submit) {
          await api("/runs/" + item.run + "/integrate", {
            target,
            confirm: true,
            fingerprint: result?.fingerprint,
          });
        } else {
          const t = await api<Turn>("/runs/" + item.run);
          load(t);
          set({ patch: t.diff, fingerprint: t.fingerprint });
        }
      } else {
        const heads = Object.fromEntries(
          branches
            .filter((b) => selected.includes(b.name))
            .map((b) => [b.name, b.head]),
        );
        const data = await api<Preview>("/rooms/" + room.id + "/merge", {
          heads,
          target,
          resolutions: fixes,
          confirm: submit,
          fingerprint: submit ? result?.fingerprint : "",
        });
        if (!submit) set(data);
      }
      if (submit) reload(true);
      confirm(false);
    } catch (e) {
      report((e as Error).message);
      confirm(false);
    } finally {
      wait(false);
    }
  };
  useEffect(() => {
    void update();
  }, []);
  return (
    <>
      <p>
        合入工作区 <code>{target.slice(0, 8)}</code> 后自动运行检查。不会推送到
        GitHub。
      </p>
      {branches.map((b) => (
        <div key={b.name} className="branchPick">
          {manual ? (
            <input
              type="checkbox"
              aria-label={b.title}
              disabled={busy}
              checked={selected.includes(b.name)}
              onChange={(e) => {
                select(
                  e.target.checked
                    ? [...selected, b.name]
                    : selected.filter((n) => n !== b.name),
                );
                set(undefined);
                fix({});
                confirm(false);
                report("");
              }}
            />
          ) : (
            <GitBranch size={15} />
          )}
          <div className="flex">
            {b.title}
            <small>
              {b.name} · {b.head.slice(0, 8)}{" "}
              {b.requires?.length ? " · 依赖 " + b.requires.join("、") : ""}
            </small>
          </div>
        </div>
      ))}
      {team && (
        <p>
          {team.team?.reviews?.at(-1)?.summary}{" "}
          <button onClick={() => inspect(team.id)}>查看分工</button>
        </p>
      )}
      {conflict && (
        <>
          <strong className="warn">解决冲突 · {conflict}</strong>
          {Object.entries(result?.conflicts || {}).map(([path, c]) => {
            const save = (s: string | null) =>
              fix({ ...fixes, [conflict]: { ...resolved, [path]: s } });
            return (
              <div className="conflict" key={conflict + path}>
                <strong>
                  {path} · {Object.hasOwn(resolved, path) ? "已选择" : "待处理"}
                </strong>
                <details>
                  <summary>比较两个版本</summary>
                  <pre>
                    {"当前合并结果\n" +
                      decode(c.ours) +
                      "\n子分支\n" +
                      decode(c.theirs)}
                  </pre>
                </details>
                <div className="tools wrap">
                  <button disabled={busy} onClick={() => save(c.ours)}>
                    保留当前版
                  </button>
                  <button disabled={busy} onClick={() => save(c.theirs)}>
                    使用子分支版
                  </button>
                </div>
                <textarea
                  aria-label={"编辑合并结果 " + path}
                  disabled={busy}
                  rows={7}
                  value={
                    Object.hasOwn(resolved, path)
                      ? decode(resolved[path])
                      : (c.markers ?? decode(c.theirs))
                  }
                  onChange={(e) => save(encode(e.target.value))}
                />
              </div>
            );
          })}
        </>
      )}
      {error && (
        <p role="alert">
          {error} <button onClick={() => reload()}>刷新工作区</button>
        </p>
      )}
      {result?.fingerprint ? (
        <>
          <strong>最终合并差异</strong>
          {result.patch ? (
            <Patch value={result.patch} />
          ) : (
            <p>文件内容与工作区相同，合并只记录分支关系。</p>
          )}
          <label>
            <input
              type="checkbox"
              checked={checked}
              onChange={(e) => confirm(e.target.checked)}
            />{" "}
            我已核对上述合并结果
          </label>
          <button
            className="primary"
            disabled={busy || !checked}
            onClick={() => update(true)}
          >
            <GitMerge size={15} />
            确认合入工作区并检查
          </button>
        </>
      ) : (
        <button
          className="primary"
          disabled={
            busy ||
            !selected.length ||
            Object.keys(result?.conflicts || {}).some(
              (p) => !Object.hasOwn(resolved, p),
            )
          }
          onClick={() => update()}
        >
          {busy ? "正在核对版本…" : "预览合并结果"}
        </button>
      )}
    </>
  );
}
function Release({ item, reload, jump }: Props & { item: Stage }) {
  const [turn, set] = useState<Turn>();
  useEffect(() => {
    let alive = true;
    api<Turn>("/runs/" + item.run)
      .then((t) => {
        if (alive) set(t);
      })
      .catch(fail);
    return () => {
      alive = false;
    };
  }, [item.run]);
  if (!turn) return <p>正在获取差异…</p>;
  const update = (r: Parameters<typeof Approval>[0]["run"]) => {
    set({ ...turn, delivery: r.delivery });
    if (r.delivery?.state !== turn.delivery?.state) reload();
  };
  return (
    <>
      <strong>
        检查 #{turn.id} · {turn.paths.length} 个文件
      </strong>
      {turn.checks?.state && <LocalChecks report={turn.checks} />}
      {turn.diff && <Patch value={turn.diff} />}
      {turn.repository && (
        <>
          <Approval run={turn} update={update} visible />
          <Actions run={turn} update={update} jump={jump} />
        </>
      )}
      {item.action === "failed" && (
        <button onClick={() => jump(turn.id)}>查看检查记录</button>
      )}
    </>
  );
}

export function DeliveryBar(props: Props) {
  const { room, reload } = props;
  const [expanded, open] = useState(false),
    [other, pick] = useState(false),
    [busy, wait] = useState(false);
  const summary = room.handoff!;
  const item = other && summary.publication ? summary.publication : summary;
  const { action, branches, checks } = item;
  useEffect(() => {
    if (!["pending", "publishing"].includes(action)) return;
    const t = setInterval(() => reload(), 2800);
    return () => clearInterval(t);
  }, [action, reload]);
  if (!copy[action]) return null;
  const [title, cta] = copy[action];
  const main = room.branches[0];
  async function run() {
    if (action !== "check") {
      open(!expanded);
      return;
    }
    if (!guard()) return;
    wait(true);
    try {
      await api("/rooms/" + room.id + "/turns", {
        mode: "check",
        branch: main.name,
        head: main.head,
      });
      reload(true);
    } catch (e) {
      fail(e);
    } finally {
      wait(false);
    }
  }
  const testing =
    checks === "skipped"
      ? "未运行测试"
      : checks === "passed"
        ? "检查通过"
        : checks === "failed"
          ? "检查失败"
          : "";
  return (
    <section
      aria-label="工作区交付"
      className={"handoff" + (expanded ? " expanded" : "")}
    >
      <div className="deliveryHead">
        <div className="deliveryTitle">
          <strong>
            {branches ? (
              <GitMerge size={17} />
            ) : action === "approved" ? (
              <Check size={17} />
            ) : (
              <FileDiff size={17} />
            )}
            {title}
          </strong>
          <div className="route">
            {branches && (
              <>
                <span>{branches.length} 个分支</span>
                <ChevronRight size={12} />
              </>
            )}
            <span>工作区 {summary.head.slice(0, 8)}</span>
            {room.repository && (
              <>
                <ChevronRight size={12} />
                <span>GitHub PR</span>
                <ChevronRight size={12} />
                <span>{room.repository.branch}</span>
              </>
            )}
          </div>
        </div>
        {cta && (
          <button
            className={expanded ? "" : "primary"}
            aria-expanded={expanded}
            disabled={busy}
            onClick={run}
          >
            {expanded ? (
              <>
                <X size={15} />
                收起
              </>
            ) : (
              <>
                {branches ? (
                  <GitMerge size={15} />
                ) : action === "approved" ? (
                  <GitPullRequest size={15} />
                ) : null}
                {cta}
                {branches ? " " + branches.length + " 个分支" : ""}
              </>
            )}
          </button>
        )}
      </div>
      {testing && (
        <small className={checks === "passed" ? "" : "warn"}>
          {checks !== "passed" && <AlertTriangle size={13} />}
          {testing}
          {item.files != null ? " · " + item.files + " 个文件" : ""}
          {checks === "skipped" ? " · 请手动验证后再发布" : ""}
        </small>
      )}
      {summary.publication && (
        <button
          className="secondaryRoute"
          onClick={() => {
            pick(!other);
            open(false);
          }}
        >
          {other ? "返回待合并分支" : "单独查看工作区版本 · 不含待合并分支"}
        </button>
      )}
      {expanded && (
        <div className="deliveryBody">
          {branches ? (
            <BranchReview {...props} item={item} />
          ) : (
            <Release {...props} item={item} />
          )}
        </div>
      )}
    </section>
  );
}
