import { useEffect, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { Theme, Button, Spinner } from "@radix-ui/themes";
import { Toaster, toast } from "sonner";
import { ArrowRight } from "lucide-react";
import { Email, Password } from "./Credentials";
import { api, type Session, type User } from "./api";
import { Brand, Blueprint } from "./Brand";
import { Workspace } from "./Workspace";
import "@radix-ui/themes/styles.css";
import "./style.css";

function Access({
  user,
  onSuccess,
  exit,
}: {
  user: User | null;
  onSuccess: (u: User) => void;
  exit: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(e.currentTarget));
    if (user && data.confirm !== data.password) {
      setError("两次输入的新密码不一致");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const result = await api<User>(
        user ? "/auth/password" : "/auth/login",
        user ? { current: data.current, password: data.password } : data,
      );
      onSuccess(result);
      if (user) toast.success("密码已更新");
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <main className="auth">
      <section className="blue">
        <Brand />
        <Blueprint />
        <div className="tagline">
          <h2>多智能体开发工作台</h2>
          <p>让不同模型在同一个项目里协作，从任务拆解到代码审查。</p>
        </div>
      </section>
      <section className="entry">
        <div className="gate">
          <Brand />
          <h1>{user ? "设置新密码" : "登录工作台"}</h1>
          <p>
            {user
              ? "请为 " + user.email + " 设置新密码，完成后进入工作台。"
              : "使用管理员分配的平台账号登录。"}
          </p>
          <form onSubmit={submit}>
            {user ? (
              <>
                <Password name="current" title="临时密码" />
                <Password name="password" title="新密码" create />
                <Password name="confirm" title="确认新密码" create />
              </>
            ) : (
              <>
                <Email login />
                <Password name="password" title="密码" />
              </>
            )}
            {error && <div role="alert">{error}</div>}
            <Button size="3" loading={busy}>
              {user ? "保存并进入工作台" : "登录"}
              <ArrowRight size={18} />
            </Button>
          </form>
          {user ? (
            <Button className="back" variant="ghost" onClick={exit}>
              返回登录
            </Button>
          ) : (
            <small>忘记密码？请联系平台管理员重置。</small>
          )}
        </div>
      </section>
    </main>
  );
}

function App({ dark, theme }: { dark: boolean; theme: () => void }) {
  const [session, setSession] = useState<Session>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const exit = () => setSession({ user: null });
    window.addEventListener("studio-logout", exit);
    api<Session>("/auth/session")
      .then(setSession)
      .catch(() => setFailed(true));
    return () => window.removeEventListener("studio-logout", exit);
  }, []);
  async function logout() {
    try {
      await api("/auth/logout", {});
      setSession({ user: null });
    } catch (e) {
      toast.error((e as Error).message);
    }
  }
  if (!session)
    return (
      <main className="center">
        <Brand />
        {failed ? (
          <>
            <p>后端暂时不可用，请检查 API 和数据库连接。</p>
            <Button onClick={() => location.reload()}>重新连接</Button>
          </>
        ) : (
          <Spinner size="3" />
        )}
      </main>
    );
  if (!session.user || session.user.must_change_password)
    return (
      <Access
        key={session.user?.id || "login"}
        user={session.user}
        onSuccess={(user) => setSession({ user })}
        exit={logout}
      />
    );
  return (
    <Workspace
      user={session.user}
      onLogout={logout}
      dark={dark}
      theme={theme}
    />
  );
}
import "./studio.css";
function Root() {
  const [dark, toggle] = useState(
    localStorage.getItem("studio-theme") === "dark",
  );
  return (
    <Theme
      accentColor="indigo"
      grayColor="slate"
      radius="small"
      appearance={dark ? "dark" : "light"}
    >
      <App
        dark={dark}
        theme={() => {
          localStorage.setItem("studio-theme", dark ? "light" : "dark");
          toggle(!dark);
        }}
      />
      <Toaster position="bottom-right" richColors />
    </Theme>
  );
}
createRoot(document.getElementById("root")!).render(<Root />);
