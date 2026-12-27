import { useState, useEffect, useRef, lazy, Suspense } from "react";
import {
  FileCode2,
  FolderClosed,
  FolderOpen,
  Plus,
  PanelLeft,
  Save,
  Pencil,
  Trash2,
  Quote,
  X,
} from "lucide-react";
import { api } from "./api";
import { type Room, type Branch, type Edit, fail, guard } from "./studio";
const Code = lazy(() => import("./Code"));
function Tree({
  list,
  prefix = "",
  open,
  path,
}: {
  list: string[];
  prefix?: string;
  open: (path: string) => void;
  path: string;
}) {
  const [collapsed, toggle] = useState<string[]>([]);
  const items = Array.from(
    new Set(list.map((f) => f.slice(prefix.length).split("/")[0])),
  );
  return (
    <>
      {items.map((n) => {
        const key = prefix + n,
          folder = !list.includes(key),
          show = !collapsed.includes(key),
          Icon = folder ? (show ? FolderOpen : FolderClosed) : FileCode2;
        return (
          <div key={key}>
            <button
              title={key}
              aria-pressed={key === path}
              onClick={() =>
                folder
                  ? toggle(
                      show
                        ? [...collapsed, key]
                        : collapsed.filter((k) => k !== key),
                    )
                  : open(key)
              }
            >
              <Icon size={14} />
              <span>{n}</span>
            </button>
            {folder && show && (
              <div className="indent">
                <Tree
                  prefix={key + "/"}
                  list={list.filter((f) => f.startsWith(key + "/"))}
                  path={path}
                  open={open}
                />
              </div>
            )}
          </div>
        );
      })}
    </>
  );
}
export function Files({
  room,
  branch,
  edit,
  dark,
  quote,
  locked,
}: {
  room: Room;
  branch: Branch;
  edit: Edit;
  dark: boolean;
  quote: (s: string) => void;
  locked: boolean;
}) {
  const [path, select] = useState(""),
    [tabs, set] = useState<string[]>([]),
    [file, show] = useState<{
      text: string | null;
      size: number;
      head: string;
    }>(),
    [draft, type] = useState(""),
    [selection, mark] = useState(""),
    [search, filter] = useState(""),
    [tree, toggle] = useState(true),
    [saving, wait] = useState(false);
  const dirty = file?.text != null && draft !== file.text;
  const unsaved = useRef(false);
  unsaved.current = dirty;
  useEffect(() => {
    let live = true;
    if (!path || unsaved.current) return;
    show(undefined);
    mark("");
    api<{ text: string | null; size: number }>(
      "/rooms/" +
        room.id +
        "/file?" +
        new URLSearchParams({ path, branch: branch.name, head: branch.head }),
    )
      .then((f) => {
        if (live) {
          show({ ...f, head: branch.head });
          type(f.text || "");
        }
      })
      .catch(fail);
    return () => {
      live = false;
    };
  }, [path, branch.head, room.id, branch.name]);
  function open(p: string) {
    if (p === path || !guard()) return;
    show(undefined);
    select(p);
    if (p && !tabs.includes(p)) set([...tabs, p]);
    if (p && window.innerWidth < 1250) toggle(false);
  }
  async function save() {
    if (!dirty || locked || saving || !file) return;
    wait(true);
    try {
      const b = await edit("write", { path, value: draft, head: file.head });
      show({ ...file, text: draft, head: b.head });
    } catch (e) {
      fail(e);
    } finally {
      wait(false);
    }
  }
  async function change(act: string) {
    if (!guard()) return;
    let next = "";
    if (act === "delete") {
      if (!confirm("删除 " + path + "？")) return;
    } else {
      next =
        prompt(
          act === "write" ? "新文件路径" : "重命名为",
          act === "rename" ? path : "",
        )?.trim() || "";
      if (!next || room.files.includes(next)) return;
    }
    try {
      await edit(act, {
        path: act === "write" ? next : path,
        value: act === "rename" ? next : "",
      });
      show(undefined);
      select(next);
      set([
        ...tabs.filter((t) => act === "write" || t !== path),
        ...(next ? [next] : []),
      ]);
    } catch (e) {
      fail(e);
    }
  }
  return (
    <div className="fileView" data-unsaved={dirty}>
      <div className="tools fileTools">
        <button title="文件树" onClick={() => toggle(!tree)}>
          <PanelLeft size={15} />
        </button>
        <button
          title="新建文件"
          disabled={locked}
          onClick={() => change("write")}
        >
          <Plus size={15} />
          文件
        </button>
        <span className="flex ellipsis" title={path}>
          {path}
        </span>
        {!!file && (
          <>
            <button
              disabled={!selection}
              title="引用选中代码"
              onClick={() => quote(path + "\n" + selection.slice(0, 4800))}
            >
              <Quote size={15} />
            </button>
            <button
              title="重命名"
              disabled={locked}
              onClick={() => change("rename")}
            >
              <Pencil size={14} />
            </button>
            <button
              title="删除文件"
              disabled={locked}
              onClick={() => change("delete")}
            >
              <Trash2 size={14} />
            </button>
            <button
              title="保存 Ctrl + S"
              disabled={!dirty || locked || saving}
              onClick={save}
            >
              <Save size={14} />
              保存
            </button>
          </>
        )}
      </div>
      <div className="fileMain">
        {tree && (
          <div className={path ? "tree" : "tree wideTree"}>
            <input
              placeholder="查找文件…"
              value={search}
              onChange={(e) => filter(e.target.value)}
            />
            <Tree
              path={path}
              open={open}
              list={room.files.filter((f) =>
                f.toLowerCase().includes(search.toLowerCase()),
              )}
            />
            {!room.files.length && <p>使用上方「＋ 文件」创建第一个文件。</p>}
          </div>
        )}
        {path && (
          <div className="codePane">
            <div className="tools tabList">
              {tabs.map((t) => (
                <button
                  key={t}
                  aria-pressed={t === path}
                  title={t}
                  onClick={() => open(t)}
                >
                  {t.split("/").pop()}
                  {t === path && dirty ? " •" : ""}
                  <X
                    size={12}
                    onClick={(e) => {
                      e.stopPropagation();
                      if (t === path) {
                        if (!guard()) return;
                        show(undefined);
                        select("");
                        toggle(true);
                      }
                      set(tabs.filter((v) => v !== t));
                    }}
                  />
                </button>
              ))}
            </div>
            {!file ? (
              <p>读取中…</p>
            ) : file.text === null ? (
              <p>二进制或超出 1 MiB，无法编辑。</p>
            ) : (
              <Suspense fallback={<p>正在启动编辑器…</p>}>
                <Code
                  key={path}
                  text={file.text}
                  path={path}
                  dark={dark}
                  readonly={locked}
                  onEdit={type}
                  onSelect={mark}
                  save={save}
                />
              </Suspense>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
