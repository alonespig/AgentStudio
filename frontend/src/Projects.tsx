import { useState } from "react";
import {
  Badge,
  Button,
  Checkbox,
  SegmentedControl,
  TextArea,
  TextField,
} from "@radix-ui/themes";
import {
  FolderGit2,
  Github,
  GitBranch,
  RefreshCw,
  File,
  Folder,
  Plus,
  Pencil,
  PenTool,
  Paintbrush,
  PanelsTopLeft,
  Search,
  Play,
} from "lucide-react";
import { toast } from "sonner";
import { api, type Skill, type Project } from "./api";
import { GithubAccess, RepositoryFields, useGithubRepos } from "./GitHub";
import { RunStudio } from "./RunStudio";
import { Modal, useRows } from "./shared";

export function Projects({ skillsOnly = false }: { skillsOnly?: boolean }) {
  const { items, setItems, state } = useRows<Project>("/projects");
  const skills = useRows<Skill>("/skills");
  const [current, open] = useState<Project>();
  const [edit, setEdit] = useState<Project | null>();
  const [repo, setRepo] = useState<{ project: Project; remove: boolean }>();
  async function link(data: FormData) {
    if (!repo) return;
    const saved = await api<Project>(
      "/projects/" + repo.project.id + "/repository",
      repo.remove ? {} : Object.fromEntries(data),
      repo.remove ? "DELETE" : "PUT",
    );
    setItems((prev) => prev.map((p) => (p.id === saved.id ? saved : p)));
    toast.success(repo.remove ? "已解除项目关联" : "已读取 GitHub 仓库根目录");
    setRepo(undefined);
  }
  const [query, search] = useState("");
  const filtered = items.filter((p) =>
    [
      p.name,
      p.description,
      p.repository?.full_name,
      p.repository?.description,
    ].some((text) => text?.toLowerCase().includes(query.toLowerCase().trim())),
  );
  async function save(data: FormData) {
    const importing = !edit && data.has("repository_id");
    const record = await api<Project>(
      edit
        ? "/projects/" + edit.id
        : importing
          ? "/projects/import"
          : "/projects",
      {
        name: data.get("name"),
        description: data.get("description"),
        skills: data.getAll("skills"),
        ...(importing && {
          repository_id: Number(data.get("repository_id")),
          branch: data.get("branch"),
        }),
      },
      edit ? "PUT" : "POST",
    );
    setItems([record, ...items.filter((p) => p.id !== record.id)]);
    setEdit(undefined);
    search("");
    toast.success(importing ? "已从 GitHub 导入项目" : "项目已保存");
  }
  const empty = <p>服务端未发现已批准的前端 Skills。请检查 SKILLS_DIR。</p>;
  if (current)
    return <RunStudio project={current} back={() => open(undefined)} />;
  if (skillsOnly)
    return (
      <>
        <h1>技能库</h1>
        <p>本机已安装的前端 Skills。在项目设置里选择需要的技能。</p>
        {skills.state ||
          (!skills.items.length ? (
            empty
          ) : (
            <div className="sheet">
              {skills.items.map((s, i) => {
                const Icon = [PenTool, Paintbrush, PanelsTopLeft][i] || PenTool;
                return (
                  <section key={s.id}>
                    <div className="line">
                      <div className="tile">
                        <Icon size={20} />
                      </div>
                      <div className="grow">
                        <strong>{s.title}</strong>
                        <p>{s.description}</p>
                      </div>
                      <Badge variant="soft">
                        {items.filter((p) => p.skills.includes(s.id)).length}{" "}
                        个项目
                      </Badge>
                    </div>
                    <details>
                      <summary>查看版本和关联项目</summary>
                      <p>SKILL.md · {s.revision}</p>
                      {items
                        .filter((p) => p.skills.includes(s.id))
                        .map((p) => (
                          <Badge key={p.id}>{p.name}</Badge>
                        ))}
                    </details>
                  </section>
                );
              })}
            </div>
          ))}
      </>
    );
  return (
    <>
      <header className="projectActions">
        <h1>我的项目</h1>
        <GithubAccess />
        <Button onClick={() => setEdit(null)}>
          <Plus size={17} />
          新建项目
        </Button>
      </header>
      {state ||
        (items.length === 0 ? (
          <div className="empty">
            <div className="folderArt">
              <FolderGit2 size={54} strokeWidth={1.4} />
            </div>
            <h2>还没有项目</h2>
            <p>点击「新建项目」，从 GitHub 导入仓库或手动创建。</p>
          </div>
        ) : (
          <>
            <div className="toolbar">
              <TextField.Root
                value={query}
                onChange={(e) => search(e.target.value)}
                placeholder="搜索项目"
                aria-label="搜索项目"
              >
                <TextField.Slot>
                  <Search size={16} />
                </TextField.Slot>
              </TextField.Root>
              <span>共 {filtered.length} 个项目</span>
            </div>
            {!filtered.length ? (
              <p>没有匹配的项目</p>
            ) : (
              <div className="sheet">
                {filtered.map((p) => (
                  <section key={p.id}>
                    <div className="line">
                      <div className="tile">
                        <FolderGit2 size={22} />
                      </div>
                      <div className="grow">
                        <strong>{p.name}</strong>
                        {p.repository?.description && (
                          <p>{p.repository.description}</p>
                        )}
                        {p.description && (
                          <p className="projectNote">{p.description}</p>
                        )}
                        {!p.description && !p.repository?.description && (
                          <p>暂无备注</p>
                        )}
                        {p.skills.map((id) => (
                          <Badge key={id}>
                            {skills.items.find((s) => s.id === id)?.title || id}
                          </Badge>
                        ))}
                      </div>
                      <div className="actions">
                        <Button
                          variant="outline"
                          color="gray"
                          onClick={() => setRepo({ project: p, remove: false })}
                        >
                          <Github size={17} />
                          {p.repository ? "更新版本" : "关联仓库"}
                        </Button>
                        <Button variant="soft" onClick={() => setEdit(p)}>
                          <Pencil size={16} />
                          编辑
                        </Button>
                        <Button onClick={() => open(p)}>
                          <Play size={15} />
                          运行任务
                        </Button>
                      </div>
                    </div>
                    {p.repository && (
                      <details>
                        <summary>
                          {p.repository.private && "私有 · "}
                          {p.repository.full_name} ·{" "}
                          {p.repository.branch === p.repository.sha
                            ? "固定提交"
                            : p.repository.branch}{" "}
                          · {p.repository.sha.slice(0, 8)}
                        </summary>
                        <div className="repoLinks">
                          <a
                            target="_blank"
                            rel="noreferrer"
                            href={
                              "https://github.com/" +
                              p.repository.full_name +
                              "/tree/" +
                              p.repository.sha
                            }
                          >
                            在 GitHub 查看此版本
                          </a>
                          <Button
                            variant="ghost"
                            color="red"
                            onClick={() =>
                              setRepo({ project: p, remove: true })
                            }
                          >
                            解除关联
                          </Button>
                        </div>
                        {p.repository.entries.map((f) => (
                          <div className="file" key={f.name}>
                            {f.folder ? (
                              <Folder size={16} />
                            ) : (
                              <File size={16} />
                            )}
                            {f.name}
                          </div>
                        ))}
                        {p.repository.truncated && (
                          <p>仅展示部分根目录条目。</p>
                        )}
                      </details>
                    )}
                  </section>
                ))}
              </div>
            )}
          </>
        ))}
      {repo && (
        <Modal
          title={repo.remove ? "解除仓库关联" : "关联 GitHub 仓库"}
          action={repo.remove ? "解除关联" : "读取并保存"}
          close={() => setRepo(undefined)}
          submit={link}
        >
          {repo.remove ? (
            <p>只清除该项目保存的仓库信息，不影响 GitHub 上的代码。</p>
          ) : (
            <RepositoryFields project={repo.project} />
          )}
        </Modal>
      )}
      {edit !== undefined && (
        <ProjectEditor
          project={edit}
          save={save}
          close={() => setEdit(undefined)}
        >
          <fieldset>
            <legend>前端技能</legend>
            {skills.state ||
              (!skills.items.length
                ? empty
                : skills.items.map((s) => (
                    <label className="check" key={s.id}>
                      <Checkbox
                        name="skills"
                        value={s.id}
                        defaultChecked={edit?.skills.includes(s.id)}
                      />
                      {s.title}
                    </label>
                  )))}
          </fieldset>
        </ProjectEditor>
      )}
    </>
  );
}

function ProjectEditor({
  project,
  save,
  close,
  children,
}: {
  project: Project | null;
  save: (data: FormData) => Promise<void>;
  close: () => void;
  children: React.ReactNode;
}) {
  const [mode, setMode] = useState(project ? "manual" : "github");
  const [selected, select] = useState<number>();
  const [name, setName] = useState<string>();
  const [manualName, setManualName] = useState(project?.name ?? "");
  const [branch, setBranch] = useState<string>();
  const importing = mode === "github";
  const { repos, install, loading, error, refresh } = useGithubRepos(importing);
  const repo = repos.find(
    (r) =>
      r.id === (selected ?? (repos.length === 1 ? repos[0].id : undefined)),
  );
  function choose(id: number) {
    select(id);
    setName(undefined);
    setBranch(undefined);
  }
  return (
    <Modal
      title={project ? "编辑项目" : "新建项目"}
      action={project ? "保存修改" : importing ? "导入项目" : "创建项目"}
      disabled={importing && (!repo || loading || !!error)}
      submit={save}
      close={close}
    >
      {!project && (
        <SegmentedControl.Root size="3" value={mode} onValueChange={setMode}>
          <SegmentedControl.Item value="github">
            <Github size={16} /> 从 GitHub 导入
          </SegmentedControl.Item>
          <SegmentedControl.Item value="manual">手动创建</SegmentedControl.Item>
        </SegmentedControl.Root>
      )}
      {importing && (
        <div className="importSource">
          <div className="repoActions">
            <label htmlFor="importRepo">GitHub 仓库</label>
            {install && (
              <a href={install} target="_blank" rel="noreferrer">
                管理授权
              </a>
            )}
            <Button
              type="button"
              variant="ghost"
              onClick={refresh}
              disabled={loading}
            >
              <RefreshCw size={13} />
              刷新
            </Button>
          </div>
          {loading ? (
            <small>正在获取已授权的仓库…</small>
          ) : error ? (
            <div role="alert">{error}</div>
          ) : !install ? (
            <p>请先在「我的项目」中点击「GitHub 授权」，绑定 GitHub App。</p>
          ) : !repos.length ? (
            <p>暂无可导入的仓库。请在 GitHub 授权仓库后刷新。</p>
          ) : (
            <select
              id="importRepo"
              name="repository_id"
              className="repoSelect"
              value={repo?.id ?? ""}
              required
              onChange={(e) => choose(Number(e.target.value))}
            >
              <option value="" disabled>
                选择已授权的仓库
              </option>
              {repos.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name} · {r.private ? "私有" : "公开"}
                </option>
              ))}
            </select>
          )}
          {repo && (
            <div className="repoSummary">
              <span>
                <GitBranch size={14} /> 默认分支 {repo.default_branch}
              </span>
              {repo.description && <p>{repo.description}</p>}
            </div>
          )}
        </div>
      )}
      {(!importing || repo) && (
        <div className={importing ? "importFields" : ""}>
          <label>
            项目名称
            <TextField.Root
              name="name"
              size="3"
              required
              maxLength={80}
              placeholder="例如，订单管理系统"
              value={
                importing
                  ? (name ?? repo?.name.split("/")[1].slice(0, 80) ?? "")
                  : manualName
              }
              onChange={(e) =>
                (importing ? setName : setManualName)(e.target.value)
              }
            />
          </label>
          {importing && (
            <label>
              导入分支
              <TextField.Root
                name="branch"
                size="3"
                value={branch ?? repo?.default_branch ?? ""}
                maxLength={240}
                placeholder="默认分支"
                onChange={(e) => setBranch(e.target.value)}
              />
            </label>
          )}
        </div>
      )}
      <label>
        项目备注（选填）
        <TextArea
          name="description"
          rows={2}
          maxLength={300}
          defaultValue={project?.description}
          placeholder="仅在 AgentStudio 中保存，不会写回 GitHub"
        />
      </label>
      {children}
    </Modal>
  );
}
