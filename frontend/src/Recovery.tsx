import { useState } from "react";
import { RotateCcw, Play } from "lucide-react";
import { api } from "./api";
import { type Turn, fail, guard } from "./studio";
import { Patch } from "./Branches";

type Preview = {
  fingerprint: string;
  stale: boolean;
  drafts: { actor: string; files: string[]; time: string; patch: string }[];
};
export function Recovery({
  turn,
  reload,
  main,
}: {
  turn: Turn;
  reload: (branch?: string) => void;
  main: string;
}) {
  const [preview, set] = useState<Preview>(),
    [busy, wait] = useState(false);
  const session = turn.session;
  const recovery = session?.recovery;
  if (!session || !recovery) return null;
  if (session.continued)
    return (
      <p>
        已
        {session.continued === "branch"
          ? "从草稿建立分支"
          : "在 #" + session.continued + " 中继续"}
      </p>
    );
  const { drafts, completed } = recovery;
  const label = drafts.length
    ? "从草稿继续"
    : completed.length
      ? "继续未完成的任务"
      : "从原版本重试";
  const fork =
    preview?.stale &&
    main === session.branch &&
    session.mode === "solo" &&
    preview.drafts.length > 0;
  const path = "/runs/" + turn.id;
  async function show() {
    if (preview) return set(undefined);
    wait(true);
    try {
      set(await api<Preview>(path + "/recovery"));
    } catch (e) {
      fail(e);
    } finally {
      wait(false);
    }
  }
  async function resume() {
    if (!preview || !guard()) return;
    wait(true);
    try {
      const r = await api<{ branch?: string }>(path + "/resume", {
        confirm: true,
        fingerprint: preview.fingerprint,
        fork: !!fork,
      });
      set(undefined);
      reload(r.branch || session?.branch);
    } catch (e) {
      fail(e);
      set(undefined);
    } finally {
      wait(false);
    }
  }
  return (
    <section className="recovery">
      {session.stop_reason && (
        <p>
          {session.stop_reason.phase}达到 {session.stop_reason.seconds} 秒时限
        </p>
      )}
      <div className="tools wrap">
        <strong className="flex">
          {drafts.length
            ? "已保存 " + drafts.length + " 份草稿"
            : "没有未提交的草稿"}
        </strong>
        <button
          className={preview ? "" : "primary"}
          onClick={show}
          disabled={busy}
        >
          <RotateCcw size={14} />
          {preview ? "收起" : label}
        </button>
      </div>
      {completed.length > 0 && (
        <p>{completed.join("、")} 已提交，保留这些分支。</p>
      )}
      {preview && (
        <>
          {preview.drafts.map((d) => (
            <div key={d.actor}>
              <small>
                {d.actor} · {d.files.length} 个文件 ·{" "}
                {new Date(d.time).toLocaleString()}
              </small>
              <Patch value={d.patch} />
            </div>
          ))}
          {preview.stale ? (
            <p role="alert">
              基线或子分支已变化，已阻止覆盖。
              {fork
                ? "可从旧基线创建恢复分支，审查差异后再合并。"
                : "请对照草稿在新版本中处理。"}
            </p>
          ) : (
            <p>
              从 {session.head.slice(0, 8)}{" "}
              启动新的隔离环境。继续会将代码、上下文和原技能发送给原任务选定的模型，产生新的模型用量。
            </p>
          )}
          {(!preview.stale || fork) && (
            <button className="primary" disabled={busy} onClick={resume}>
              <Play size={14} />
              {fork ? "恢复到独立分支" : "确认" + label}
            </button>
          )}
        </>
      )}
    </section>
  );
}
