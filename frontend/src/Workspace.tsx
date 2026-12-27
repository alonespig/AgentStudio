import { useState } from "react";
import { Avatar, Badge, Button, IconButton, Tooltip } from "@radix-ui/themes";
import {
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
import { api, type User } from "./api";
import { Brand } from "./Brand";
import { Accounts } from "./Accounts";
import { Library } from "./Library";
import { Projects } from "./Projects";
import { Providers } from "./Providers";

const pages = [
  { id: "projects", name: "我的项目", icon: FolderKanban },
  { id: "agents", name: "我的 Agent", icon: Boxes },
  { id: "skills", name: "技能库", icon: PanelsTopLeft },
  { id: "models", name: "模型连接", icon: Network },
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
}: {
  user: User;
  onLogout: () => void;
}) {
  const [page, setPage] = useState(pages[0]);
  const [show, toggle] = useState(false);
  return (
    <div className="studio">
      <aside className={show ? "open" : ""}>
        <div className="brandRow">
          <Brand />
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
        <nav>
          {pages
            .filter((p) => !p.admin || user.is_admin)
            .map((p) => (
              <button
                key={p.id}
                className={p.id === "accounts" ? "adminStart" : ""}
                aria-current={page.id === p.id ? "page" : undefined}
                onClick={() => {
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
          ) : page.id === "models" ? (
            <Providers />
          ) : page.id === "skills" || page.id === "agents" ? (
            <Library agents={page.id === "agents"} />
          ) : (
            <Projects />
          )}
        </div>
      </main>
    </div>
  );
}
