import { useState } from "react";
import { api, type Project } from "./api";
import { useRows } from "./shared";
import { fail, status, type Meta, type Usage } from "./studio";
import { Button } from "@radix-ui/themes";
type Sample = {
  id: number;
  room: number;
  project: number;
  mode: string;
  prompt: string;
  leader: string;
  usage: Usage[];
  seconds: number;
  verified: boolean | null;
  paths: number;
  reviews: number;
  base: string;
  status: string;
};
const modes: Record<string, string> = {
  team: "团队",
  solo: "开发",
  plan: "规划",
  ask: "提问",
};
const total = (v: Usage[]) => v.reduce((sum, r) => sum + r.totalTokens, 0);
const money = (v: Usage[]) =>
  v.length && v.every((a) => a.cost != null)
    ? "¥" + v.reduce((s, r) => s + (r.cost || 0), 0).toFixed(4)
    : "未计价";
export function Metrics({
  projects,
  go,
}: {
  projects: Project[];
  go: (n: number) => void;
}) {
  const { items, state } = useRows<Sample>("/metrics");
  const [pid, pick] = useState(0),
    [query, search] = useState(""),
    [mode, filter] = useState("");
  const rows = items.filter(
    (t) =>
      (!pid || t.project === pid) &&
      (!mode || t.mode === mode) &&
      t.prompt.toLowerCase().includes(query.toLowerCase()),
  );
  const usage = rows.flatMap((r) => r.usage);
  const groups = Array.from(new Set(usage.map((u) => u.model)))
    .map((m) => ({ model: m, data: usage.filter((u) => u.model === m) }))
    .sort((a, b) => total(b.data) - total(a.data));
  async function replay(t: Sample) {
    try {
      const r = await api<Meta>("/projects/" + t.project + "/rooms", {
        fork: t.room,
        replay: t.id,
        title: "对比 #" + t.id + " · " + t.prompt.slice(0, 60),
      });
      sessionStorage.setItem("compare-" + r.id, t.prompt);
      go(r.id);
    } catch (e) {
      fail(e);
    }
  }
  return (
    <>
      <h1>执行对比</h1>
      <p>
        最近 200 次模型任务。耗时包含排队，费用按角色设置的每百万 token
        单价估算。没有上报的调用无法计入。
      </p>
      <div className="tools wrap metricsFilters">
        <select value={pid} onChange={(e) => pick(+e.target.value)}>
          <option value={0}>所有项目</option>
          {projects.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
        <select value={mode} onChange={(e) => filter(e.target.value)}>
          <option value="">所有模式</option>
          {Object.entries(modes).map(([v, n]) => (
            <option key={v} value={v}>
              {n}
            </option>
          ))}
        </select>
        <input
          placeholder="筛选相同需求…"
          value={query}
          onChange={(e) => search(e.target.value)}
        />
      </div>
      {state ||
        (!rows.length ? (
          <p>还没有匹配的执行记录。</p>
        ) : (
          <>
            <p>
              共 {rows.length} 次，完成{" "}
              {rows.filter((t) => t.status === "succeeded").length} 次，检查通过{" "}
              {rows.filter((t) => t.verified).length} 次，有用量记录{" "}
              {rows.filter((t) => t.usage.length).length} 次。
            </p>
            <div className="meterWrap">
              {groups.map((g) => (
                <div key={g.model}>
                  <div className="tools wrap">
                    <strong className="flex">{g.model}</strong>
                    {total(g.data).toLocaleString()} tokens　{money(g.data)}
                  </div>
                  <meter
                    value={total(g.data)}
                    max={Math.max(1, total(usage))}
                  />
                  <small>
                    缓存命中{" "}
                    {g.data.reduce((s, r) => s + r.cachedInputTokens, 0)}　输出{" "}
                    {g.data.reduce((s, r) => s + r.outputTokens, 0)}
                  </small>
                </div>
              ))}
            </div>
            <p>
              从原始输入版本新建对话，可换模型重跑同一需求。对比不会自动发起模型调用。
            </p>
            <div className="sheet">
              {rows.map((r) => (
                <section className="line" key={r.id}>
                  <div className="grow">
                    <strong>
                      #{r.id}　{r.prompt.slice(0, 70)}
                    </strong>
                    <p>
                      {modes[r.mode]} · {r.leader}　{status[r.status]}　
                      {r.seconds} 秒　{r.paths} 个文件　审查 {r.reviews} 轮
                    </p>
                    <small>
                      基线 {r.base.slice(0, 8)}　
                      {r.usage.length
                        ? total(r.usage).toLocaleString() + " tokens"
                        : "未上报"}
                      　{money(r.usage)}
                    </small>
                  </div>
                  <Button variant="soft" onClick={() => go(r.room)}>
                    打开
                  </Button>
                  <Button variant="outline" onClick={() => replay(r)}>
                    从原版对比
                  </Button>
                </section>
              ))}
            </div>
          </>
        ))}
    </>
  );
}
