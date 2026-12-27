import { useState, useRef, useEffect } from "react";
import {
  Terminal,
  Play,
  Monitor,
  Smartphone,
  RotateCw,
  Maximize2,
  Minimize2,
  Square,
  Send,
} from "lucide-react";
import { api } from "./api";
import { type Turn, type Room, type Log, type Branch, fail } from "./studio";
import "./desktop.css";

export function Desktop({
  room,
  branch,
  live,
  logs,
  reload,
  locked,
}: {
  room: Room;
  branch: Branch;
  live?: Turn;
  logs: Log[];
  reload: () => void;
  locked: boolean;
}) {
  const [folder, pick] = useState("."),
    [cmd, type] = useState(""),
    [busy, wait] = useState(false),
    [width, size] = useState(1280),
    [view, show] = useState(false),
    [full, expand] = useState(false),
    [text, fill] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const term = useRef<HTMLDivElement>(null);
  const row = live?.session?.mode === "ide" ? live : undefined;
  const path = "/runs/" + row?.id;
  const frame = logs.filter((v) => v.kind === "frame").at(-1);
  const ready = row?.status === "running";
  const history = logs
    .filter((v) => v.kind === "command")
    .map((v) => v.message);
  const offset = useRef(0);
  useEffect(() => {
    if (term.current) term.current.scrollTop = term.current.scrollHeight;
  }, [logs.length, view]);
  useEffect(() => {
    if (!row) {
      show(false);
      expand(false);
    }
  }, [row?.id]);
  useEffect(() => {
    if (ready) input.current?.focus();
  }, [ready]);
  async function send(action: string, payload: Record<string, unknown> = {}) {
    if (!ready) return;
    try {
      await api(path + "/input", { action, width, ...payload });
      return true;
    } catch (e) {
      fail(e);
    }
  }
  async function start() {
    if (busy || document.querySelector("[data-unsaved=true]"))
      return fail(Error("请先保存修改"));
    wait(true);
    try {
      await api("/rooms/" + room.id + "/turns", {
        mode: "ide",
        branch: branch.name,
        head: branch.head,
        folder,
      });
      reload();
    } catch (e) {
      fail(e);
    } finally {
      wait(false);
    }
  }
  const folders = Array.from(
    new Set([
      ".",
      ...room.files
        .filter(
          (p) =>
            p.includes("/") &&
            /(package\.json|index\.html|requirements\.txt|pyproject\.toml)$/.test(
              p,
            ),
        )
        .map((p) => p.slice(0, p.lastIndexOf("/"))),
    ]),
  );
  return (
    <section
      className={"devDock" + (full ? " dockFull" : "")}
      aria-label="开发沙箱"
    >
      <div className="tools wrap dockBar">
        {!row ? (
          <>
            <Terminal size={14} />
            <strong>开发沙箱</strong>
            <select
              aria-label="工作目录"
              value={folder}
              onChange={(e) => pick(e.target.value)}
            >
              {folders.map((p) => (
                <option key={p} value={p}>
                  {p === "." ? "项目根目录" : p}
                </option>
              ))}
            </select>
            <span className="flex" />
            <button disabled={locked || busy} onClick={start}>
              <Play size={13} />
              启动终端与预览
            </button>
          </>
        ) : (
          <>
            <button aria-pressed={!view} onClick={() => show(false)}>
              <Terminal size={14} />
              终端
            </button>
            <button
              disabled={!ready}
              aria-pressed={view}
              onClick={() => {
                show(true);
                if (!frame) send("preview");
              }}
            >
              <Monitor size={14} />
              实时预览
            </button>
            {view && (
              <>
                <button
                  title="切换桌面或手机"
                  onClick={() => {
                    const w = width === 390 ? 1280 : 390;
                    size(w);
                    send("preview", { width: w });
                  }}
                >
                  <Smartphone size={13} />
                  {width}
                </button>
                <button title="重新构建" onClick={() => send("refresh")}>
                  <RotateCw size={13} />
                </button>
              </>
            )}
            <span className="flex ellipsis">
              {row.session?.branch.split("/").at(-1)}
            </span>
            <button title="切换面板高度" onClick={() => expand(!full)}>
              {full ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
            </button>
            <button
              title="停止开发沙箱"
              onClick={() =>
                ready ? send("stop") : api(path + "/cancel", {}).catch(fail)
              }
            >
              <Square size={12} />
              停止
            </button>
          </>
        )}
      </div>
      {row && (
        <>
          {view ? (
            <>
              <div className="appView">
                {frame ? (
                  <img
                    tabIndex={0}
                    alt="沙箱交互预览"
                    src={"/api" + path + "/frame?v=" + frame.id}
                    onClick={(e) => {
                      e.currentTarget.focus();
                      const r = e.currentTarget.getBoundingClientRect();
                      send("click", {
                        x: (e.clientX - r.x) / r.width,
                        y: (e.clientY - r.y) / r.height,
                      });
                    }}
                    onWheel={(e) =>
                      send("scroll", { delta: Math.sign(e.deltaY) * 300 })
                    }
                    onKeyDown={(e) => {
                      if (e.repeat || e.nativeEvent.isComposing) return;
                      if ((e.ctrlKey || e.metaKey) && e.key === "a") {
                        e.preventDefault();
                        send("key", { text: "Control+a" });
                      } else if (
                        [
                          "Enter",
                          "Tab",
                          "Escape",
                          "Backspace",
                          "ArrowLeft",
                          "ArrowRight",
                          "ArrowUp",
                          "ArrowDown",
                        ].includes(e.key)
                      ) {
                        if (e.key !== "Tab") e.preventDefault();
                        send("key", { text: e.key });
                      } else if (e.key.length === 1 && !e.ctrlKey && !e.metaKey)
                        send("text", { text: e.key });
                    }}
                  />
                ) : (
                  <p>正在准备页面，构建进度见终端。</p>
                )}
              </div>
              <div className="tools">
                <input
                  placeholder="向当前焦点输入文本"
                  value={text}
                  onChange={(e) => fill(e.target.value)}
                />
                <button
                  onClick={() => {
                    send("text", { text });
                    fill("");
                  }}
                >
                  输入
                </button>
                <button onClick={() => send("key", { text: "Enter" })}>
                  回车
                </button>
              </div>
              <small>
                {logs.filter((v) => v.kind === "warning").at(-1)?.message ||
                  "点击画面交互，保存文件后自动刷新"}
              </small>
            </>
          ) : (
            <>
              <div className="consoleOut" ref={term}>
                <small>
                  断网环境 · 2 分钟无输入自动关闭 ·
                  仅编辑器保存的修改进入分支，请勿输入密钥
                </small>
                {logs
                  .filter((l) =>
                    [
                      "command",
                      "status",
                      "warning",
                      "output",
                      "environment",
                    ].includes(l.kind),
                  )
                  .map((l) => (
                    <div key={l.id} data-kind={l.kind}>
                      {l.kind === "command" ? "$ " : ""}
                      {l.message}
                    </div>
                  ))}
              </div>
              <form
                className="tools"
                onSubmit={async (e) => {
                  e.preventDefault();
                  if (await send("command", { text: cmd })) {
                    type("");
                    offset.current = 0;
                    input.current?.focus();
                  }
                }}
              >
                <code>$</code>
                <input
                  aria-label="终端命令"
                  ref={input}
                  disabled={!ready}
                  autoComplete="off"
                  spellCheck={false}
                  value={cmd}
                  maxLength={4000}
                  onChange={(e) => type(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === "ArrowUp" || e.key === "ArrowDown") {
                      e.preventDefault();
                      offset.current = Math.min(
                        history.length,
                        Math.max(
                          0,
                          offset.current + (e.key === "ArrowUp" ? 1 : -1),
                        ),
                      );
                      type(offset.current ? history.at(-offset.current)! : "");
                    }
                  }}
                  placeholder={
                    ready ? "输入命令，按 Enter 执行" : "正在分配沙箱"
                  }
                />
                <button aria-label="运行命令" disabled={!ready}>
                  <Send size={13} />
                </button>
              </form>
            </>
          )}
        </>
      )}
    </section>
  );
}
