import { useEffect, useState, useRef } from "react";
import { Button, Dialog, Spinner, TextField, TextArea } from "@radix-ui/themes";
import {
  GitBranch,
  GitPullRequest,
  Github,
  CircleDot,
  ExternalLink,
  Check,
  X,
} from "lucide-react";
import { toast } from "sonner";
import { api, type Project } from "./api";
import type { Run } from "./RunStudio";
import { Modal } from "./shared";
import "./github.css";
import { tracking, type CI } from "./Checks";

export type Issue = {
  number: number;
  title: string;
  body: string;
  url: string;
  version: string;
  truncated: boolean;
};
export type Delivery = {
  ci?: CI;
  auto_repair?: boolean;
  state:
    "approved" | "rejected" | "pending" | "publishing" | "published" | "error";
  reviewer: number;
  note: string;
  reviewed_at: string;
  base: string;
  head: string;
  login?: string;
  title?: string;
  body?: string;
  error?: string;
  result?: { url: string; number: number; commit: string };
};
type Login = { login: string | null; via_app?: boolean; install_url?: string };

export function GithubAccess() {
  const [connected, setConnected] = useState<Login>();
  const [action, setAction] = useState<"connect" | "token" | "disconnect">();
  const [error, setError] = useState("");
  useEffect(() => {
    const url = new URL(window.location.href);
    const result = url.searchParams.get("github");
    if (result) {
      url.searchParams.delete("github");
      history.replaceState(null, "", url);
    }
    api<Login>("/github")
      .then((login) => {
        setConnected(login);
        if (!result) return;
        if (result === "connected" && login.via_app) {
          toast.success("已绑定 GitHub 账号 @" + login.login);
        } else if (result === "installed") {
          setAction("connect");
        } else {
          setError(
            result === "cancelled"
              ? "已取消授权"
              : "授权未完成，请从这里重新连接 GitHub",
          );
        }
      })
      .catch((e) => setError(e.message));
  }, []);
  const remove = action === "disconnect";
  const oauth = action === "connect" && connected?.install_url;
  async function submit(form: FormData) {
    if (oauth) {
      const { url } = await api<{ url: string }>("/github/authorize", {});
      window.location.assign(url);
      return;
    }
    const result = await api<Login>(
      "/github",
      remove ? {} : { key: form.get("token") },
      remove ? "DELETE" : "PUT",
    );
    setConnected({ ...connected, login: result.login, via_app: false });
    setError("");
    setAction(undefined);
    toast.success(
      remove ? "已移除平台保存的授权" : "已验证 GitHub 账号 @" + result.login,
    );
  }
  return (
    <div className="githubAccess">
      <Button
        variant="outline"
        color="gray"
        onClick={() => setAction("connect")}
      >
        <Github size={16} />
        {connected?.login ? "@" + connected.login : "GitHub 授权"}
      </Button>
      {connected?.login && (
        <Button
          variant="ghost"
          color="red"
          onClick={() => setAction("disconnect")}
        >
          断开
        </Button>
      )}
      {error && <small role="alert">{error}</small>}
      {action && (
        <Modal
          title={remove ? "断开 GitHub 授权" : "GitHub 仓库授权"}
          action={
            remove ? "确认断开" : oauth ? "前往 GitHub 授权" : "验证并保存"
          }
          submit={submit}
          close={() => setAction(undefined)}
        >
          {remove ? (
            <p>
              删除此账号保存的访问令牌。已创建的分支和 PR 将保留，GitHub
              上的令牌需要另行撤销。
            </p>
          ) : oauth ? (
            <>
              <div className="githubGrant">
                <Github size={25} />
                <div>
                  <strong>
                    {connected?.via_app
                      ? "已绑定 @" + connected.login
                      : "连接 GitHub App"}
                  </strong>
                  <p>
                    只访问你授权的仓库。创建分支、提交代码和发起 PR
                    前都需要你确认。
                  </p>
                </div>
              </div>
              <p>
                已安装应用可直接授权。首次使用请先
                <a
                  href={connected?.install_url}
                  target="_blank"
                  rel="noreferrer"
                >
                  安装应用并选择仓库 <ExternalLink size={13} />
                </a>
                。
              </p>
              {connected?.login && (
                <small>完成授权后将替换当前连接。平台仍然使用邮箱登录。</small>
              )}
              <Button
                type="button"
                variant="ghost"
                color="gray"
                style={{ justifySelf: "start" }}
                onClick={() => setAction("token")}
              >
                改用个人访问令牌
              </Button>
            </>
          ) : (
            <>
              <p>
                用于读取 Issue 和在你确认后创建
                PR。平台仍使用邮箱登录。请仅授权目标仓库。
              </p>
              <p>
                细粒度令牌需要 Issues 和 Actions 只读、Contents 和 Pull requests
                读写权限。读取文件标注可额外授予 Checks 只读权限。
                <a
                  href="https://github.com/settings/personal-access-tokens/new"
                  target="_blank"
                  rel="noreferrer"
                >
                  前往 GitHub 创建
                </a>
              </p>
              <label>
                个人访问令牌
                <TextField.Root
                  name="token"
                  type="password"
                  autoComplete="off"
                  placeholder="github_pat_…"
                  required
                  minLength={12}
                  maxLength={512}
                />
              </label>
              <small>令牌加密保存，不会发送给模型或任务沙箱。</small>
            </>
          )}
        </Modal>
      )}
    </div>
  );
}

export type RepoChoice = {
  id: number;
  name: string;
  private: boolean;
  description: string;
  default_branch: string;
};

export function useGithubRepos(enabled = true) {
  const [repos, setRepos] = useState<RepoChoice[]>([]);
  const [install, setInstall] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [revision, reload] = useState(0);
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    setLoading(true);
    setInstall("");
    setRepos([]);
    setError("");
    api<Login>("/github")
      .then(async (login) => {
        if (!active || !login.via_app) return;
        setInstall(login.install_url || "");
        const choices = await api<RepoChoice[]>("/github/repositories");
        if (active) setRepos(choices);
      })
      .catch((e) => {
        if (active) setError(e.message);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [revision, enabled]);
  return {
    loading,
    repos,
    install,
    error,
    refresh: () => reload(revision + 1),
  };
}

export function RepositoryFields({ project }: { project: Project }) {
  const [url, setUrl] = useState(
    project.repository
      ? "https://github.com/" + project.repository.full_name
      : "",
  );
  const [branch, setBranch] = useState(project.repository?.branch ?? "");
  const { loading, repos, install, error, refresh } = useGithubRepos();
  function choose(value: string) {
    setUrl(value);
    setBranch("");
  }
  return (
    <>
      {loading ? (
        <small>正在读取仓库授权…</small>
      ) : (
        install && (
          <>
            <label>
              GitHub App 已授权的仓库
              <select
                className="repoSelect"
                value={
                  repos.some((r) => url === "https://github.com/" + r.name)
                    ? url
                    : ""
                }
                onChange={(e) => choose(e.target.value)}
              >
                <option value="">
                  {repos.length ? "选择仓库或在下方输入地址" : "暂无可选仓库"}
                </option>
                {repos.map((r) => (
                  <option key={r.name} value={"https://github.com/" + r.name}>
                    {r.name} · {r.private ? "私有" : "公开"}
                  </option>
                ))}
              </select>
            </label>
            <div className="repoLinks">
              <a href={install} target="_blank" rel="noreferrer">
                管理仓库授权 <ExternalLink size={13} />
              </a>
              <Button type="button" variant="ghost" onClick={refresh}>
                刷新列表
              </Button>
            </div>
          </>
        )
      )}
      {error && <small role="alert">{error}</small>}
      <label>
        仓库地址
        <TextField.Root
          name="url"
          type="url"
          required
          size="3"
          placeholder="https://github.com/owner/repo"
          value={url}
          onChange={(e) => choose(e.target.value)}
        />
      </label>
      <label>
        分支或 40 位提交 SHA（选填）
        <TextField.Root
          name="branch"
          size="3"
          placeholder="留空使用默认分支"
          value={branch}
          onChange={(e) => setBranch(e.target.value)}
        />
      </label>
      {repos.some(
        (r) => r.private && url === "https://github.com/" + r.name,
      ) && <small>私有仓库的代码仅在你确认后才会发送给所选模型供应商。</small>}
    </>
  );
}

export function IssuePicker({
  project,
  choose,
}: {
  project: Project;
  choose: (item: Issue) => void;
}) {
  const [open, setOpen] = useState(false);
  const [number, setNumber] = useState("");
  const [query, search] = useState({ page: 1, number: "" });
  const [result, setResult] = useState<{ items: Issue[]; more: boolean }>();
  const [error, setError] = useState("");
  useEffect(() => {
    if (!open) return;
    let alive = true;
    setError("");
    setResult(undefined);
    api<{ items: Issue[]; more: boolean }>(
      "/projects/" +
        project.id +
        "/issues?page=" +
        query.page +
        (query.number ? "&number=" + encodeURIComponent(query.number) : ""),
    )
      .then((r) => {
        if (alive) setResult(r);
      })
      .catch((e) => {
        if (alive) setError(e.message);
      });
    return () => {
      alive = false;
    };
  }, [query, open, project.id]);
  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Trigger>
        <Button variant="soft">
          <CircleDot size={16} />从 Issue 创建任务
        </Button>
      </Dialog.Trigger>
      <Dialog.Content maxWidth="550px">
        <Dialog.Title>从 Issue 创建任务</Dialog.Title>
        <Dialog.Description size="2" color="gray">
          {project.repository?.full_name} ·
          选择开放的问题，将标题和正文填入任务。此操作会替换已有的任务说明。
        </Dialog.Description>
        <form
          className="issueSearch"
          onSubmit={(e) => {
            e.preventDefault();
            search({ page: 1, number });
          }}
        >
          <TextField.Root
            aria-label="Issue 编号"
            value={number}
            onChange={(e) => setNumber(e.target.value.replace(/\D/g, ""))}
            inputMode="numeric"
            maxLength={10}
            placeholder="输入 Issue 编号"
          />
          <Button>查询</Button>
        </form>
        <div className="issueList">
          {error ? (
            <div role="alert">{error}</div>
          ) : !result ? (
            <Spinner />
          ) : !result.items.length ? (
            <p>此页没有开放的 Issue。</p>
          ) : (
            result.items.map((item) => (
              <button
                type="button"
                key={item.number}
                onClick={() => {
                  choose(item);
                  setOpen(false);
                }}
              >
                <strong>#{item.number}</strong>
                <span>
                  {item.title}
                  <small>{item.body.slice(0, 90) || "无正文"}</small>
                </span>
              </button>
            ))
          )}
        </div>
        <div className="issuePager">
          {query.number ? (
            <Button
              variant="soft"
              onClick={() => {
                setNumber("");
                search({ page: 1, number: "" });
              }}
            >
              查看全部
            </Button>
          ) : (
            <>
              <Button
                variant="soft"
                disabled={query.page <= 1}
                onClick={() => search({ ...query, page: query.page - 1 })}
              >
                上一页
              </Button>
              <Button
                variant="soft"
                disabled={!result?.more}
                onClick={() => search({ ...query, page: query.page + 1 })}
              >
                下一页
              </Button>
            </>
          )}
          <Dialog.Close>
            <Button variant="outline" color="gray">
              关闭
            </Button>
          </Dialog.Close>
        </div>
      </Dialog.Content>
    </Dialog.Root>
  );
}

const stages = {
  approved: "已通过 · 待发布",
  rejected: "已驳回",
  pending: "等待发布",
  publishing: "复核补丁并发布",
  published: "已创建 PR",
  error: "发布未完成",
};
export function Approval({
  run,
  update,
  visible,
}: {
  run: Run;
  update: (r: Run) => void;
  visible: boolean;
}) {
  const [action, open] = useState<"approved" | "rejected" | "publish">();
  const [login, setLogin] = useState("");
  const [busy, setBusy] = useState(false);
  const [issue, setIssue] = useState("");
  const latest = useRef(update);
  latest.current = update;
  const d = run.delivery;
  const working = d?.state === "pending" || d?.state === "publishing";
  const polling = tracking(d?.ci?.state);
  const current = useRef(run);
  current.current = run;
  const repair = run.repair;
  const path = "/runs/" + run.id;
  const repo = run.repository;
  const offline = !repo || run.vendor === "fixture";
  useEffect(() => {
    if (!working && !polling) return;
    let alive = true;
    let timer = 0;
    const refresh = async () => {
      try {
        const delivery = await api<Delivery | null>(path + "/delivery");
        if (alive) {
          latest.current({ ...current.current, delivery });
          setIssue("");
        }
      } catch {
        if (alive) setIssue("暂时无法读取发布状态，正在重试…");
      }
      if (alive) timer = window.setTimeout(refresh, polling ? 5000 : 1800);
    };
    timer = window.setTimeout(refresh, 900);
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [path, working, polling]);
  async function prepare() {
    setBusy(true);
    try {
      const account = await api<Login>("/github");
      if (!account.login) {
        toast.error("请先在本页上方连接 GitHub 账号");
        return;
      }
      setLogin(account.login);
      open("publish");
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function submit(form: FormData) {
    const publishing = action === "publish";
    const data = await api<Run>(
      path + (publishing ? "/publish" : "/decision"),
      {
        ...Object.fromEntries(form),
        fingerprint: run.fingerprint,
        ...(publishing
          ? { confirm: true, login, auto_repair: form.has("auto_repair") }
          : { decision: action }),
      },
    );
    update(data);
    open(undefined);
    toast.success(
      publishing
        ? "发布请求已入队"
        : action === "approved"
          ? "审批通过，未写入 GitHub"
          : "已记录驳回意见",
    );
  }
  if (!visible || run.status !== "succeeded" || !run.diff || !run.fingerprint)
    return null;
  if (run.team && run.team.audit?.status !== "succeeded")
    return <p role="alert">缺少主 Agent 通过审查的记录，请重新运行任务。</p>;
  const fixed = !repair && repo?.branch === repo?.sha;
  return (
    <section className="approvalBox" aria-label="人工审批">
      <div className="approvalLine">
        <strong>人工审批</strong>
        {working && <Spinner size="1" />}
        <span>
          {d?.state === "published" && repair
            ? "已更新 PR"
            : d
              ? stages[d.state]
              : "待确认"}
        </span>
      </div>
      <p>
        {repo?.full_name || "内置样例"} · {run.paths.length} 个文件 · 补丁{" "}
        {run.fingerprint.slice(0, 10)}
      </p>
      {!d ? (
        <>
          <p>
            {offline
              ? "本次只演示审批，不发布到 GitHub。"
              : "请核对完整 Git Diff。通过审批后仍需单独确认发布。"}
          </p>
          {/^GIT binary patch$/m.test(run.diff) && (
            <p role="alert">
              包含二进制改动。请下载补丁并核对文件内容后再审批。
            </p>
          )}
          <div className="approvalLine">
            <Button
              variant="outline"
              color="red"
              onClick={() => open("rejected")}
            >
              <X size={15} />
              驳回
            </Button>
            <Button onClick={() => open("approved")}>
              <Check size={15} />
              通过审批
            </Button>
          </div>
        </>
      ) : (
        <>
          <p>
            审批人 #{d.reviewer} ·{" "}
            {new Date(d.reviewed_at).toLocaleString("zh-CN")}
          </p>
          {d.note && <p className="approvalNote">{d.note}</p>}
          {d.state !== "rejected" && !offline && (
            <p className="branchLine">
              <GitBranch size={14} />
              {d.head} → {d.base}
            </p>
          )}
          {offline && <p>样例任务不会写入 GitHub。</p>}
          {d.error && <div role="alert">{d.error}</div>}
          {issue && <small>{issue}</small>}
          {(d.state === "approved" || d.state === "error") && !offline && (
            <Button loading={busy} onClick={prepare}>
              <GitPullRequest size={16} />
              {d.state === "error"
                ? "核对并重试"
                : repair
                  ? "更新原 PR"
                  : "创建 Pull Request"}
            </Button>
          )}
          {d.result && (
            <Button asChild variant="soft">
              <a href={d.result.url} target="_blank" rel="noreferrer">
                <ExternalLink size={15} />
                查看 PR #{d.result.number}
              </a>
            </Button>
          )}
        </>
      )}
      {action && (
        <Modal
          title={
            action === "publish"
              ? repair
                ? "确认更新 PR #" + repair.number
                : "确认创建 Pull Request"
              : action === "approved"
                ? "确认通过人工审批"
                : "驳回这份补丁"
          }
          action={
            action === "publish"
              ? repair
                ? "提交修复并更新 PR"
                : "创建分支并提交 PR"
              : action === "approved"
                ? "确认通过"
                : "确认驳回"
          }
          close={() => open(undefined)}
          submit={submit}
        >
          {action === "publish" && d ? (
            <>
              <p>
                以 @{login} 的身份在 {repo?.full_name}{" "}
                {repair
                  ? "向原工作分支追加一次修复提交，不会强推或新建 PR。"
                  : "创建分支和提交，再向 " + d.base + " 发起 PR。"}
                不会直接合并。
              </p>
              <p className="branchLine">
                {d.head} → {d.base} · {repo?.sha.slice(0, 8)}
              </p>
              {repair ? (
                <input
                  type="hidden"
                  name="title"
                  value={"CI 修复 #" + run.id}
                />
              ) : (
                <>
                  <label>
                    PR 标题
                    <TextField.Root
                      required
                      name="title"
                      maxLength={180}
                      defaultValue={
                        d.title ||
                        run.issue?.title.slice(0, 180) ||
                        "AgentStudio 任务 #" + run.id
                      }
                    />
                  </label>
                  <label>
                    PR 说明
                    <TextArea
                      rows={4}
                      name="body"
                      maxLength={3000}
                      defaultValue={d.body ?? ""}
                    />
                  </label>
                  {run.issue && (
                    <p>
                      说明中会附加 Refs #{run.issue.number}，不自动关闭 Issue。
                    </p>
                  )}
                </>
              )}
              {run.vendor !== "local" && (repair?.round ?? 0) < 2 && (
                <>
                  <label className="autoRepair">
                    <input
                      type="checkbox"
                      name="auto_repair"
                      defaultChecked={d.auto_repair ?? true}
                    />
                    Actions 失败时自动返工
                  </label>
                  <small>
                    将失败步骤、文件标注和当前提交发给原模型进行修复。每个 PR
                    最多返工两轮，更新前需再次人工审批。
                  </small>
                </>
              )}
              <small>
                公开仓库的分支与 PR 对外可见，可能触发仓库已有的自动化流程。
              </small>
            </>
          ) : (
            <>
              <p>
                {action === "approved"
                  ? "请确认已审查完整补丁。本次只记录审批结果。"
                  : "驳回后不能发布该任务。如需修改，请创建新的任务。"}
                补丁 {run.fingerprint.slice(0, 10)}。
              </p>
              {repo &&
                action === "approved" &&
                (fixed ? (
                  <label>
                    目标分支
                    <TextField.Root
                      name="base"
                      placeholder="例如 main"
                      maxLength={240}
                      required
                    />
                  </label>
                ) : (
                  <p>
                    目标分支 {repair?.head || repo.branch} ·{" "}
                    {repo.sha.slice(0, 8)}
                  </p>
                ))}
              <label>
                {action === "approved" ? "审批意见（选填）" : "驳回原因"}
                <TextArea
                  rows={3}
                  name="note"
                  maxLength={800}
                  required={action === "rejected"}
                />
              </label>
            </>
          )}
        </Modal>
      )}
    </section>
  );
}
