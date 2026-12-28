import { useState, useEffect } from "react";
import { GitBranch, GitMerge, Download, Plus, RotateCcw } from "lucide-react";
import { api } from "./api";
import { type Room, type Branch, type Edit, fail, status } from "./studio";
export type Conflict = {
  ours: string | null;
  theirs: string | null;
  base: string | null;
  markers: string | null;
};
type Review = {
  head: string;
  target: string;
  patch: string;
  conflicts: Record<string, Conflict>;
};
export const decode = (s: string | null) =>
  s === null
    ? "（删除文件）"
    : new TextDecoder().decode(
        Uint8Array.from(atob(s), (v) => v.charCodeAt(0)),
      );
export function encode(s: string) {
  let data = "";
  for (const n of new TextEncoder().encode(s)) data += String.fromCharCode(n);
  return btoa(data);
}
export function Patch({ value }: { value: string }) {
  return (
    <pre className="patch">
      {value.split("\n").map((line, i) => (
        <span
          key={i}
          className={
            line.startsWith("+")
              ? "ins"
              : line.startsWith("-")
                ? "del"
                : line.startsWith("@@")
                  ? "part"
                  : ""
          }
        >
          {line + "\n"}
        </span>
      ))}
    </pre>
  );
}
export function Branches({
  room,
  branch: b,
  edit,
  select,
  locked,
  ask,
}: {
  room: Room;
  branch: Branch;
  edit: Edit;
  select: (v: string) => void;
  locked: boolean;
  ask: (s: string) => void;
}) {
  const [review, set] = useState<Review>(),
    [note, type] = useState(""),
    [fix, resolve] = useState<Record<string, string | null>>({}),
    [busy, wait] = useState(false);
  const main = room.branches[0];
  useEffect(() => {
    let live = true;
    set(undefined);
    resolve({});
    type("");
    api<Review>(
      "/rooms/" + room.id + "/diff?branch=" + encodeURIComponent(b.name),
    )
      .then((v) => {
        if (live) set(v);
      })
      .catch(fail);
    return () => {
      live = false;
    };
  }, [room.id, b.name, b.head, main.head]);
  async function action(kind: string, fields: Record<string, unknown> = {}) {
    wait(true);
    try {
      const next = await edit(kind, {
        target: review?.target,
        note,
        resolutions: fix,
        ...fields,
      });
      if (kind === "review") remember(b.head + JSON.stringify(fix));
      if (kind === "branch") select(next.name);
      if (kind === "merge") select(main.name);
    } catch (e) {
      fail(e);
    } finally {
      wait(false);
    }
  }
  const missing = Object.keys(review?.conflicts || {}).some((p) => !(p in fix));
  const [accepted, remember] = useState("");
  const approved =
    b.state === "approved" &&
    b.review?.target === main.head &&
    (!Object.keys(review?.conflicts || {}).length ||
      accepted === b.head + JSON.stringify(fix));
  return (
    <div className="panelScroll branchView">
      <div className="tools">
        <strong className="flex">工作区分支</strong>
        <a href={"/api/rooms/" + room.id + "/bundle"} title="下载 Git Bundle">
          <Download size={15} />
        </a>
        <button
          disabled={locked || busy || b !== main}
          onClick={() => {
            const value = prompt("子任务名称");
            if (value) action("branch", { value });
          }}
        >
          <Plus size={14} />
          新分支
        </button>
      </div>
      {room.branches.map((v) => (
        <button
          key={v.name}
          className="branchRow"
          aria-pressed={b.name === v.name}
          onClick={() => select(v.name)}
        >
          <GitBranch size={15} />
          <span className="flex">
            {v.title}
            <small>
              {v.name} · {v.head.slice(0, 7)}
            </small>
          </span>
          {status[v.state]}
        </button>
      ))}
      <details>
        <summary>历史版本与恢复</summary>
        {room.history.map((v) => (
          <div className="tools" key={v.sha}>
            <code>{v.sha.slice(0, 7)}</code>
            <span className="flex">{v.title}</span>
            <button
              disabled={locked || v.sha === b.head || busy}
              title="恢复此版本"
              onClick={() =>
                confirm("恢复该版本并创建新提交？") &&
                action("restore", { value: v.sha })
              }
            >
              <RotateCcw size={14} />
            </button>
          </div>
        ))}
      </details>
      {review && (
        <>
          <h3>代码审查</h3>
          {review.patch ? (
            <Patch value={review.patch} />
          ) : (
            <p>当前分支暂无改动</p>
          )}
          {b !== main && !locked && review.patch && (
            <>
              {b.requires?.length ? (
                <p>先合并 {b.requires.join("、")}</p>
              ) : null}
              {Object.entries(review.conflicts).map(([path, c]) => (
                <div className="conflict" key={path}>
                  <strong>
                    {path} · {path in fix ? "已选择" : "冲突"}
                  </strong>
                  <details>
                    <summary>查看双方版本</summary>
                    <pre>
                      {"集成分支\n" +
                        decode(c.ours) +
                        "\n子任务\n" +
                        decode(c.theirs)}
                    </pre>
                  </details>
                  <div className="tools wrap">
                    <button onClick={() => resolve({ ...fix, [path]: c.ours })}>
                      保留集成版
                    </button>
                    <button
                      onClick={() => resolve({ ...fix, [path]: c.theirs })}
                    >
                      使用子任务版
                    </button>
                    <button
                      onClick={() =>
                        ask(
                          "请处理 " +
                            path +
                            " 在合并时的冲突，在当前子任务分支修改并验证。集成版本如下\n" +
                            decode(c.ours).slice(0, 4200),
                        )
                      }
                    >
                      让 Agent 修改
                    </button>
                  </div>
                  <textarea
                    rows={7}
                    value={
                      path in fix
                        ? decode(fix[path])
                        : (c.markers ?? decode(c.theirs))
                    }
                    onChange={(e) =>
                      resolve({ ...fix, [path]: encode(e.target.value) })
                    }
                  />
                </div>
              ))}
              {!Object.keys(review.conflicts).length && <p>未发现文件冲突</p>}
              {b.review?.note && <p>审查意见　{b.review.note}</p>}
              <textarea
                placeholder="审查意见"
                maxLength={800}
                value={note}
                onChange={(e) => type(e.target.value)}
              />
              <div className="tools wrap">
                <button
                  disabled={busy}
                  onClick={() => {
                    action("reject");
                    ask("请根据审查意见返工：" + note);
                  }}
                >
                  退回修改
                </button>
                {approved ? (
                  <button
                    className="primary"
                    disabled={busy || missing}
                    onClick={() =>
                      confirm("合并当前版本到集成分支？") && action("merge")
                    }
                  >
                    <GitMerge size={14} />
                    确认合并
                  </button>
                ) : (
                  <button
                    className="primary"
                    disabled={busy || missing}
                    onClick={() => action("review")}
                  >
                    审查通过
                  </button>
                )}
              </div>
            </>
          )}
        </>
      )}
    </div>
  );
}
