import { useState } from "react";
import { Badge, Button, Checkbox, TextArea, TextField } from "@radix-ui/themes";
import {
  FolderGit2,
  Github,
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
import { GithubAccess } from "./GitHub";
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
    p.name.toLowerCase().includes(query.toLowerCase().trim()),
  );
  async function save(data: FormData) {
    const record = await api<Project>(
      edit ? "/projects/" + edit.id : "/projects",
      {
        name: data.get("name"),
        description: data.get("description"),
        skills: data.getAll("skills"),
      },
      edit ? "PUT" : "POST",
    );
    setItems([record, ...items.filter((p) => p.id !== record.id)]);
    setEdit(undefined);
    search("");
    toast.success("项目已保存");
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
            <p>新建项目后，可以为它选择一组开发技能。</p>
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
                        <p>{p.description || "暂无描述"}</p>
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
          title={repo.remove ? "解除仓库关联" : "关联 GitHub 公开仓库"}
          action={repo.remove ? "解除关联" : "读取并保存"}
          close={() => setRepo(undefined)}
          submit={link}
        >
          {repo.remove ? (
            <p>只清除该项目保存的仓库信息，不影响 GitHub 上的代码。</p>
          ) : (
            <>
              <p>
                留空读取默认分支。填写完整提交 SHA
                时会下载公开快照并核对根目录，不执行代码。
              </p>
              <label>
                仓库地址
                <TextField.Root
                  name="url"
                  type="url"
                  required
                  size="3"
                  placeholder="https://github.com/owner/repo"
                  defaultValue={
                    repo.project.repository
                      ? "https://github.com/" +
                        repo.project.repository.full_name
                      : ""
                  }
                />
              </label>
              <label>
                分支或 40 位提交 SHA（选填）
                <TextField.Root
                  name="branch"
                  size="3"
                  placeholder="默认分支"
                  defaultValue={repo.project.repository?.branch}
                />
              </label>
            </>
          )}
        </Modal>
      )}
      {edit !== undefined && (
        <Modal
          title={edit ? "编辑项目" : "新建项目"}
          action={edit ? "保存修改" : "创建项目"}
          submit={save}
          close={() => setEdit(undefined)}
        >
          <label>
            项目名称
            <TextField.Root
              name="name"
              size="3"
              placeholder="例如，订单管理系统"
              defaultValue={edit?.name}
              required
              maxLength={80}
            />
          </label>
          <label>
            项目描述（选填）
            <TextArea
              name="description"
              rows={3}
              maxLength={300}
              defaultValue={edit?.description}
            />
          </label>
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
        </Modal>
      )}
    </>
  );
}
