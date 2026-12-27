import { useState } from "react";
import { Button, TextField, TextArea, Checkbox, Badge } from "@radix-ui/themes";
import { Bot, Download, Plus, Trash2, BookOpen } from "lucide-react";
import { toast } from "sonner";
import { api, type Provider, type Skill } from "./api";
import { Modal, useRows } from "./shared";

export type Agent = {
  name: string;
  vendor: string;
  model: string;
  skills: string[];
  instructions: string;
  readonly: boolean;
  tools: boolean;
  paths: string[];
  timeout: number;
  retries: number;
  fallback: string;
  rates: number[];
};
type Item = Skill & {
  personal?: boolean;
  url?: string;
  files?: string[];
  text?: string;
};
export function Library({ agents = false }: { agents?: boolean }) {
  const skills = useRows<Item>("/skills"),
    profiles = useRows<Agent>("/agents"),
    providers = useRows<Provider>("/providers");
  const [editing, edit] = useState<Agent | null>();
  const [adding, add] = useState<string>();
  const [preview, show] = useState<Item>();
  const [form, setForm] = useState({});
  const choices = providers.items
    .filter((p) => p.checked_at)
    .flatMap((p) => p.models.map((m) => p.vendor + "/" + m));
  async function install(data: FormData) {
    if (preview) {
      const item = await api<Item>("/skills", {
        ...form,
        confirm: preview.revision,
      });
      skills.setItems([item, ...skills.items.filter((s) => s.id !== item.id)]);
      add(undefined);
      show(undefined);
      toast.success("技能已安装");
      return;
    }
    const file = data.get("archive") as File;
    if (file.size > 670000) throw Error("ZIP 请控制在 650 KiB 以内");
    let archive = "";
    if (file.size)
      archive = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(",")[1]);
        reader.onerror = reject;
        reader.readAsDataURL(file);
      });
    const body = {
      url: String(data.get("url")).trim(),
      text: data.get("text"),
      archive,
    };
    setForm(body);
    show(await api<Item>("/skills", body));
  }
  async function save(data: FormData) {
    const [vendor, model] = String(data.get("choice")).split("/");
    const record = await api<Agent>(
      "/agents",
      {
        name: data.get("name"),
        vendor,
        model,
        instructions: data.get("instructions"),
        readonly: data.has("readonly"),
        tools: data.has("tools"),
        paths: String(data.get("paths"))
          .split(",")
          .map((v) => v.trim())
          .filter(Boolean),
        skills: data.getAll("skills"),
        timeout: Number(data.get("timeout")),
        retries: Number(data.get("retries")),
        fallback: data.get("fallback"),
        rates: data.getAll("rate").map(Number),
      },
      "PUT",
    );
    profiles.setItems([
      record,
      ...profiles.items.filter((a) => a.name !== record.name),
    ]);
    edit(undefined);
  }
  async function remove(name: string) {
    if (!confirm("移除 " + name + "？")) return;
    try {
      await api(
        "/library/" +
          (agents ? "agent" : "skill") +
          "/" +
          encodeURIComponent(name),
        {},
        "DELETE",
      );
      if (agents)
        profiles.setItems(profiles.items.filter((a) => a.name !== name));
      else skills.setItems(skills.items.filter((a) => a.id !== name));
    } catch (e) {
      toast.error((e as Error).message);
    }
  }
  return (
    <>
      <header>
        <h1>{agents ? "我的 Agent" : "技能库"}</h1>
        <Button onClick={() => (agents ? edit(null) : add(""))}>
          <Plus size={16} />
          {agents ? "创建 Agent" : "安装技能"}
        </Button>
      </header>
      <p>
        {agents
          ? "配置可复用的角色。创建任务时可以重新选择主 Agent 和执行成员。"
          : "项目和 Agent 都能选用这里的技能。任务启动时会锁定版本。"}
      </p>
      <div className="sheet">
        {agents
          ? profiles.state ||
            (!profiles.items.length ? (
              <section>
                还没有自定义角色。
                {choices.length
                  ? "可以从代码审查、前端开发等职责开始。"
                  : "请先在模型连接中验证密钥。"}
              </section>
            ) : (
              profiles.items.map((a) => (
                <section key={a.name} className="line">
                  <Bot size={19} />
                  <div className="grow">
                    <strong>{a.name}</strong>{" "}
                    <Badge>{a.readonly ? "只读" : "开发"}</Badge>
                    <p>
                      {a.vendor} / {a.model}　{a.paths.join(", ") || "全部路径"}
                      　{a.skills.join("、")}
                    </p>
                  </div>
                  <Button variant="soft" onClick={() => edit(a)}>
                    编辑
                  </Button>
                  <Button
                    color="gray"
                    variant="ghost"
                    aria-label="删除角色"
                    onClick={() => remove(a.name)}
                  >
                    <Trash2 size={16} />
                  </Button>
                </section>
              ))
            ))
          : skills.state ||
            skills.items.map((s) => (
              <section key={s.id}>
                <div className="line">
                  <BookOpen size={18} />
                  <div className="grow">
                    <strong>{s.title}</strong>{" "}
                    <Badge color="gray">{s.personal ? "个人" : "内置"}</Badge>
                    <p>{s.description}</p>
                  </div>
                  {s.url && (
                    <Button variant="soft" onClick={() => add(s.url)}>
                      检查更新
                    </Button>
                  )}
                  <a
                    title="下载 ZIP"
                    href={"/api/skills/" + s.id + "/download"}
                  >
                    <Download size={17} />
                  </a>
                  {s.personal && (
                    <Button
                      variant="ghost"
                      color="gray"
                      aria-label="卸载"
                      onClick={() => remove(s.id)}
                    >
                      <Trash2 size={16} />
                    </Button>
                  )}
                </div>
                <details>
                  <summary>版本 {s.revision.slice(0, 12)}</summary>
                  <p>{s.url}</p>
                  {s.files?.join(" · ") || "SKILL.md"}
                </details>
              </section>
            ))}
      </div>
      {adding !== undefined && (
        <Modal
          title={preview ? "检查技能内容" : "安装个人技能"}
          action={preview ? "确认安装" : "预览"}
          close={() => {
            add(undefined);
            show(undefined);
          }}
          submit={install}
        >
          <div hidden={!!preview}>
            <p>任选一种来源，脚本仅在任务沙箱中使用。</p>
            <label>
              公开 GitHub 仓库或子目录
              <TextField.Root
                name="url"
                defaultValue={adding}
                placeholder="https://github.com/owner/repo/tree/main/skills/name"
              />
            </label>
            <label>
              上传技能包
              <input type="file" name="archive" accept=".zip" />
            </label>
            <label>
              或编写 SKILL.md
              <TextArea
                rows={7}
                name="text"
                placeholder={
                  "---\nname: check-api\ndescription: 检查接口\n---\n核对返回字段。"
                }
              />
            </label>
          </div>
          {preview && (
            <>
              <strong>{preview.id}</strong>
              <p>
                {skills.items.find((s) => s.id === preview.id)?.revision ===
                preview.revision
                  ? "已是相同版本"
                  : preview.files?.join(" · ")}
              </p>
              <pre
                style={{
                  whiteSpace: "pre-wrap",
                  overflow: "auto",
                  maxHeight: "45vh",
                }}
              >
                {preview.text}
              </pre>
              <p>技能可读取任务代码并影响模型行为，请仅安装可信来源。</p>
              <Button
                type="button"
                variant="ghost"
                onClick={() => show(undefined)}
              >
                返回修改
              </Button>
            </>
          )}
        </Modal>
      )}
      {editing !== undefined && (
        <Modal
          title={editing ? "编辑 Agent" : "创建 Agent"}
          action="保存"
          disabled={!choices.length}
          close={() => edit(undefined)}
          submit={save}
        >
          <label>
            角色名
            <TextField.Root
              required
              readOnly={!!editing}
              name="name"
              defaultValue={editing?.name}
              placeholder="例如，前端工程师"
            />
          </label>
          <label>
            模型
            <select
              name="choice"
              required
              defaultValue={editing ? editing.vendor + "/" + editing.model : ""}
            >
              {!choices.length && <option>请先验证模型连接</option>}
              {choices.map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
          </label>
          <label>
            职责与约束
            <TextArea
              rows={3}
              name="instructions"
              defaultValue={editing?.instructions}
            />
          </label>
          <label>
            <Checkbox name="readonly" defaultChecked={editing?.readonly} />{" "}
            仅分析和审查，不允许提交修改
          </label>
          <label>
            <Checkbox name="tools" defaultChecked={editing?.tools ?? true} />{" "}
            允许模型使用沙箱工具
          </label>
          <label>
            允许改动的路径，逗号分隔
            <TextField.Root
              name="paths"
              defaultValue={editing?.paths.join(",")}
              placeholder="frontend/**, tests/*.ts"
            />
          </label>
          <fieldset>
            <legend>附加技能</legend>
            {skills.items.map((s) => (
              <label key={s.id}>
                <Checkbox
                  name="skills"
                  value={s.id}
                  defaultChecked={editing?.skills.includes(s.id)}
                />{" "}
                {s.title}
              </label>
            ))}
          </fieldset>
          <details>
            <summary>超时、重试与费用</summary>
            <label>
              超时秒数
              <TextField.Root
                type="number"
                name="timeout"
                defaultValue={editing?.timeout ?? 300}
                min={30}
                max={600}
              />
            </label>
            <label>
              重试次数
              <TextField.Root
                type="number"
                name="retries"
                defaultValue={editing?.retries ?? 0}
                min={0}
                max={2}
              />
            </label>
            <label>
              失败后切换模型，沿用当前权限
              <select name="fallback" defaultValue={editing?.fallback}>
                <option value="">不切换</option>
                {profiles.items
                  .filter((a) => a.name !== editing?.name)
                  .map((a) => (
                    <option key={a.name}>{a.name}</option>
                  ))}
              </select>
            </label>
            {["输入", "缓存命中", "输出"].map((n, i) => (
              <label key={n}>
                {n}单价（元 / 百万 token）
                <TextField.Root
                  type="number"
                  min={0}
                  step="any"
                  name="rate"
                  defaultValue={editing?.rates[i] ?? 0}
                />
              </label>
            ))}
          </details>
        </Modal>
      )}
    </>
  );
}
