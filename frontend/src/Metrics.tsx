import { useState } from "react";
import { api, type Project } from "./api";
import { useRows } from "./shared";
import { fail, status, type Meta, type Usage } from "./studio";
import { Button } from "@radix-ui/themes";
type Sample = {
  id: number;
  created: string;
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
  const { items, state, setItems } = useRows<Sample>("/metrics");
  const [pid, pick] = useState(0),
    [query, search] = useState(""),
    [mode, filter] = useState("");
  const [days, period] = useState(0);
  const rows = items.filter(
    (t) =>
      (!days || Date.parse(t.created) > Date.now() - days * 86400000) &&
      (!pid || t.project === pid) &&
      (!mode || t.mode === mode) &&
      t.prompt.toLowerCase().includes(query.toLowerCase()),
  );
  const usage = rows.flatMap((r) => r.usage);
  const groups = Array.from(new Set(usage.map((u) => u.model)))
    .map((m) => ({ model: m, data: usage.filter((u) => u.model === m) }))
    .sort((a, b) => total(b.data) - total(a.data));
  const billed = usage.filter((u) => u.actual != null);
  const paid = (data: Usage[]) =>
    "¥" + data.reduce((s, r) => s + (r.actual ?? 0), 0).toFixed(5);
  async function settle(r: Sample, u: Usage, index: number) {
    const input = prompt(
      "填写供应商账单金额（元），留空可撤销核对",
      String(u.actual ?? ""),
    );
    if (input === null) return;
    const amount = input.trim() ? Number(input) : null;
    try {
      if (amount !== null && (!Number.isFinite(amount) || amount < 0))
        throw Error("金额无效");
      const next = await api<Usage>(
        "/runs/" + r.id + "/cost/" + index,
        { amount, actor: u.actor, model: u.model },
        "PUT",
      );
      setItems((list) =>
        list.map((v) =>
          v.id === r.id
            ? {
                ...v,
                usage: v.usage.map((entry, i) => (i === index ? next : entry)),
              }
            : v,
        ),
      );
    } catch (e) {
      fail(e);
    }
  }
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
      <h1>成本与效率</h1>
      <p>
        最近 200
        次模型任务，耗时含排队。估算优先采用角色单价，否则按任务开始时段和{" "}
        <a
          href="https://api-docs.deepseek.com/zh-cn/quick_start/pricing/"
          target="_blank"
          rel="noreferrer"
        >
          DeepSeek 参考价
        </a>{" "}
        计算，不含节假日修正或折扣。实际费用来自手动核对。
      </p>
      <div className="tools wrap metricsFilters">
        <select value={days} onChange={(e) => period(+e.target.value)}>
          <option value={0}>全部时间</option>
          <option value={7}>近 7 天</option>
          <option value={30}>近 30 天</option>
        </select>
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
            <div
              className="tools wrap"
              style={{
                paddingBlock: 14,
                borderBlock: "1px solid var(--line)",
                gap: 20,
              }}
            >
              <strong>估算 {money(usage.filter((u) => u.cost != null))}</strong>
              <span>{usage.filter((u) => u.cost == null).length} 次未计价</span>
              <strong>已核账 {billed.length ? paid(billed) : "—"}</strong>
              <span>
                {billed.length} / {usage.length} 次
              </span>
            </div>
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
                    {g.data.length} 次执行 · 已核账{" "}
                    {g.data.some((u) => u.actual != null) ? paid(g.data) : "—"}{" "}
                    ·{" "}
                    {g.data.every((u) => u.seconds != null)
                      ? "平均 " +
                        (
                          g.data.reduce((s, u) => s + u.seconds!, 0) /
                          g.data.length
                        ).toFixed(1) +
                        " 秒 · "
                      : ""}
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
                    {r.usage.length > 0 && (
                      <details>
                        <summary>成员账单 · {r.usage.length} 次</summary>
                        {r.usage.map((u, i) => (
                          <div
                            className="tools wrap"
                            key={i}
                            style={{ paddingBlock: 6 }}
                          >
                            <b>{u.actor}</b>
                            <span>
                              {u.engine || "codex"} / {u.model}
                            </span>
                            <small>
                              {u.totalTokens} tokens · {u.basis} {money([u])}
                            </small>
                            <Button
                              size="1"
                              variant="soft"
                              onClick={() => settle(r, u, i)}
                            >
                              {u.actual == null
                                ? "核对账单"
                                : "实付 " + paid([u])}
                            </Button>
                          </div>
                        ))}
                      </details>
                    )}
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
