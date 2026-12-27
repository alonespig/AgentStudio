import { lazy, Suspense, useEffect, useState } from "react";
import {
  DropdownMenu,
  Avatar,
  Badge,
  Button,
  IconButton,
  Tooltip,
} from "@radix-ui/themes";
import {
  Folder,
  Plus,
  Ellipsis,
  Pin,
  Archive,
  Search,
  Sun,
  Moon,
  FolderOpen,
  ChartNoAxesColumn,
  Boxes,
  ChevronRight,
  FolderKanban,
  LogOut,
  Menu,
  Network,
  PanelsTopLeft,
  ShieldCheck,
  SquareTerminal,
  Users,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { api, type Project, type User } from "./api";
import { Brand } from "./Brand";
import { Accounts } from "./Accounts";
import { Library } from "./Library";
import { Projects } from "./Projects";
import { Providers } from "./Providers";
import { Metrics } from "./Metrics";

import { fail, guard, type Meta } from "./studio";
const Workbench = lazy(() => import("./Workbench"));
const pages = [
  { id: "projects", name: "我的项目", icon: FolderKanban },
  { id: "agents", name: "我的 Agent", icon: Boxes },
  { id: "skills", name: "技能库", icon: PanelsTopLeft },
  { id: "models", name: "模型连接", icon: Network },
  { id: "metrics", name: "成本与效率", icon: ChartNoAxesColumn },
  { id: "accounts", name: "账号管理", icon: Users, admin: true },
  { id: "runtime", name: "运行环境", icon: SquareTerminal, admin: true },
];

function Runtime() {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{
    ready: boolean;
    agent?: string;
    reason?: string;
  }>();
  async function probe() {
    setBusy(true);
    setResult(undefined);
    try {
      setResult(await api("/admin/runtime/probe", {}));
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <h1>运行环境</h1>
      <p>检查本地执行器的启动状态。</p>
      <div className="sheet">
        <section>
          <div className="line">
            <div className="tile">
              <SquareTerminal />
            </div>
            <div className="grow">
              <strong>Codex App Server</strong>
              <p>只进行协议握手，不调用模型。</p>
              {result && (
                <Badge role="status" color={result.ready ? "teal" : "red"}>
                  {result.ready ? "握手成功 · " + result.agent : result.reason}
                </Badge>
              )}
            </div>
            <Button loading={busy} onClick={probe}>
              检测连接
            </Button>
          </div>
        </section>
      </div>
    </>
  );
}
export function Workspace({
  user,
  onLogout,
  dark,
  theme,
}: {
  dark: boolean;
  theme: () => void;
  user: User;
  onLogout: () => void;
}) {
  const [page, setPage] = useState(pages[0]);
  const [show, toggle] = useState(false);
  const [projects, list] = useState<Project[]>([]),
    [rooms, set] = useState<Meta[]>([]),
    [query, search] = useState(""),
    [folded, fold] = useState<number[]>([]),
    [archived, archive] = useState(false),
    [pending, wait] = useState(false);
  const readLink = () => /^#\/rooms\/(\d+)\/runs\/(\d+)$/.exec(location.hash);
  const [linked, link] = useState(Number(readLink()?.[2]) || undefined);
  const [id, pick] = useState(
    Number(readLink()?.[1]) ||
      Number(sessionStorage.getItem("studio-room-" + user.id)),
  );
  const room = rooms.find((t) => t.id === id),
    project = projects.find((p) => p.id === room?.project_id);
  async function refresh() {
    try {
      const [r, p] = await Promise.all([
        api<Meta[]>("/rooms"),
        api<Project[]>("/projects"),
      ]);
      set(r);
      list(p);
    } catch (e) {
      fail(e);
    }
  }
  useEffect(() => {
    refresh();
    const before = (e: BeforeUnloadEvent) => {
      if (document.querySelector("[data-unsaved=true]")) {
        e.preventDefault();
        e.returnValue = true;
      }
    };
    window.addEventListener("beforeunload", before);
    return () => window.removeEventListener("beforeunload", before);
  }, []);
  useEffect(() => {
    const visit = () => {
      const dest = readLink();
      if (!dest) return;
      if (!guard()) {
        history.replaceState(null, "", location.pathname + location.search);
        return;
      }
      pick(Number(dest[1]));
      link(Number(dest[2]));
      toggle(false);
    };
    window.addEventListener("hashchange", visit);
    return () => window.removeEventListener("hashchange", visit);
  }, []);
  function go(n: number) {
    if (readLink())
      history.replaceState(null, "", location.pathname + location.search);
    link(undefined);
    pick(n);
    sessionStorage.setItem("studio-room-" + user.id, String(n));
    toggle(false);
  }
  async function create(p: Project, branch?: string) {
    if (pending || !guard()) return;
    wait(true);
    try {
      const v = await api<Meta>(
        "/projects/" + p.id + "/rooms",
        branch
          ? {
              fork: id,
              branch,
              title: (room?.title.slice(0, 88) || "") + " · 副本",
            }
          : {},
      );
      await refresh();
      archive(false);
      search("");
      fold(folded.filter((v) => v !== p.id));
      go(v.id);
    } catch (e) {
      fail(e);
    } finally {
      wait(false);
    }
  }
  async function update(t: Meta, body?: unknown) {
    if (!guard()) return;
    if (!body && !confirm("永久删除此对话、分支及记录？")) return;
    try {
      await api("/rooms/" + t.id, body || {}, body ? "PATCH" : "DELETE");
      if (!body && id === t.id) go(0);
      await refresh();
    } catch (e) {
      fail(e);
    }
  }
  const match = (s: string) =>
    s.toLowerCase().includes(query.trim().toLowerCase());
  return (
    <div className="studio">
      <aside className={show ? "open" : ""}>
        <div className="brandRow">
          <Brand />
          <IconButton
            variant="ghost"
            color="gray"
            title="切换主题"
            onClick={theme}
          >
            {dark ? <Sun size={15} /> : <Moon size={15} />}
          </IconButton>
          <IconButton
            className="mobile"
            aria-label="切换菜单"
            variant="ghost"
            aria-expanded={show}
            onClick={() => toggle(!show)}
          >
            {show ? <X /> : <Menu />}
          </IconButton>
        </div>
        <div className="folders">
          <div className="tools find">
            <Search size={15} />
            <input
              className="flex"
              placeholder="查找项目或对话"
              value={query}
              onChange={(e) => search(e.target.value)}
            />
          </div>
          <div className="tools sideLabel">
            <span className="flex">
              {archived ? "已归档" : pending ? "准备工作区…" : "项目"}
            </span>
            <button
              title="归档对话"
              aria-pressed={archived}
              onClick={() => archive(!archived)}
            >
              <Archive size={14} />
            </button>
            <button
              title="管理项目"
              onClick={() => {
                if (guard()) {
                  setPage(pages[0]);
                  go(0);
                }
              }}
            >
              <Plus size={16} />
            </button>
          </div>
          <div className="folderList">
            {projects.map((p) => {
              const open = !!query || !folded.includes(p.id);
              const items = rooms.filter(
                (t) =>
                  t.project_id === p.id &&
                  t.archived === archived &&
                  (match(t.title) || match(p.name)),
              );
              if ((archived || !match(p.name)) && !items.length) return null;
              return (
                <div className="projectFolder" key={p.id}>
                  <div className="tools">
                    <button
                      className="flex"
                      aria-expanded={open}
                      onClick={() =>
                        fold(
                          open
                            ? [...folded, p.id]
                            : folded.filter((n) => n !== p.id),
                        )
                      }
                    >
                      {open ? <FolderOpen size={16} /> : <Folder size={16} />}
                      <span className="ellipsis">{p.name}</span>
                    </button>
                    <button
                      title={"新对话 · " + p.name}
                      disabled={pending}
                      onClick={() => create(p)}
                    >
                      <Plus size={15} />
                    </button>
                  </div>
                  {open &&
                    items.map((t) => (
                      <div
                        key={t.id}
                        className="tools thread"
                        aria-current={t.id === id ? "page" : undefined}
                      >
                        <button
                          className="flex"
                          title={t.title}
                          onClick={() => {
                            if (guard()) go(t.id);
                          }}
                        >
                          {t.pinned && <Pin size={12} />}
                          <span className="ellipsis">{t.title}</span>
                        </button>
                        <DropdownMenu.Root>
                          <DropdownMenu.Trigger>
                            <button title="对话操作">
                              <Ellipsis size={14} />
                            </button>
                          </DropdownMenu.Trigger>
                          <DropdownMenu.Content size="1">
                            <DropdownMenu.Item
                              onSelect={() => {
                                const title = prompt("对话名称", t.title);
                                if (title) update(t, { title });
                              }}
                            >
                              重命名
                            </DropdownMenu.Item>
                            <DropdownMenu.Item
                              onSelect={() => update(t, { pinned: !t.pinned })}
                            >
                              {t.pinned ? "取消置顶" : "置顶"}
                            </DropdownMenu.Item>
                            <DropdownMenu.Item
                              onSelect={() =>
                                update(t, { archived: !t.archived })
                              }
                            >
                              {t.archived ? "恢复" : "归档"}
                            </DropdownMenu.Item>
                            {t.archived && (
                              <DropdownMenu.Item
                                color="red"
                                onSelect={() => update(t)}
                              >
                                永久删除
                              </DropdownMenu.Item>
                            )}
                          </DropdownMenu.Content>
                        </DropdownMenu.Root>
                      </div>
                    ))}
                </div>
              );
            })}
            {!projects.length && <p>导入项目后在这里开始对话。</p>}
          </div>
        </div>
        <nav>
          {pages
            .filter((p) => !p.admin || user.is_admin)
            .map((p) => (
              <button
                key={p.id}
                className={p.id === "accounts" ? "adminStart" : ""}
                aria-current={!room && page.id === p.id ? "page" : undefined}
                onClick={() => {
                  if (!guard()) return;
                  go(0);
                  setPage(p);
                  toggle(false);
                }}
              >
                <p.icon size={18} />
                {p.name}
              </button>
            ))}
        </nav>
        <footer>
          <Avatar size="2" fallback={user.email[0].toUpperCase()} />
          <div title={user.email}>
            {user.email}
            <small>{user.is_admin ? "超级管理员" : "成员"}</small>
          </div>
          <Tooltip content="退出登录">
            <IconButton
              variant="ghost"
              color="gray"
              aria-label="退出登录"
              onClick={onLogout}
            >
              <LogOut size={17} />
            </IconButton>
          </Tooltip>
        </footer>
      </aside>
      <main className="desk">
        {room && project ? (
          <Suspense fallback={<div className="empty">打开会话…</div>}>
            <Workbench
              key={id + ":" + room.archived + ":" + linked}
              linked={linked}
              title={room.title}
              id={id}
              userId={user.id}
              project={project}
              refresh={refresh}
              dark={dark}
              fork={(branch) => create(project, branch)}
            />
          </Suspense>
        ) : (
          <>
            <div className="crumb">
              {page.admin ? <ShieldCheck size={17} /> : <Boxes size={17} />}
              {page.admin ? "平台管理" : "个人空间"}
              <ChevronRight size={14} />
              <span>{page.name}</span>
            </div>
            <div className="content" key={page.id}>
              {page.id === "accounts" && user.is_admin ? (
                <Accounts />
              ) : page.id === "runtime" && user.is_admin ? (
                <Runtime />
              ) : page.id === "metrics" ? (
                <Metrics
                  projects={projects}
                  go={async (n) => {
                    await refresh();
                    go(n);
                  }}
                />
              ) : page.id === "models" ? (
                <Providers />
              ) : page.id === "skills" || page.id === "agents" ? (
                <Library agents={page.id === "agents"} />
              ) : (
                <Projects refresh={refresh} start={create} />
              )}
            </div>
          </>
        )}
      </main>
    </div>
  );
}
