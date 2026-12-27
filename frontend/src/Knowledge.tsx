import { useState } from "react";
import { api } from "./api";
import { useRows } from "./shared";
import { fail, type Turn } from "./studio";

type Note = {
  id: number;
  text: string;
  source?: number;
  pin: boolean;
  enabled: boolean;
  automatic?: boolean;
};
export function Knowledge({ pid, turns }: { pid: number; turns: Turn[] }) {
  const url = "/projects/" + pid + "/memory";
  const { items, setItems, state } = useRows<Note>(url);
  const [draft, set] = useState<Note>({
      id: 0,
      text: "",
      pin: true,
      enabled: true,
    }),
    [busy, wait] = useState(false);
  const fresh = () => set({ id: 0, text: "", pin: false, enabled: true });
  const save = async (n: Note, remove = false) => {
    wait(true);
    try {
      if (remove) {
        if (!confirm("删除这条项目记忆？")) return;
        await api(url + "/" + n.id, undefined, "DELETE");
        setItems((v) => v.filter((k) => k.id !== n.id));
      } else {
        const row = await api<Note>(
          url + (n.id ? "?mid=" + n.id : ""),
          n,
          "PUT",
        );
        setItems((v) => [row, ...v.filter((k) => k.id !== row.id)]);
      }
      if (n.id === draft.id) fresh();
    } catch (e) {
      fail(e);
    } finally {
      wait(false);
    }
  };
  return (
    <section style={{ borderTop: "1px solid var(--line)", paddingTop: 12 }}>
      <strong>项目记忆 · {items.length}</strong>
      <p>
        跨对话共享。置顶约定优先，再按任务内容检索，共取 5
        条。自动记录只保留最近 20 条测试摘要。请勿保存密钥。
      </p>
      <select
        style={{ maxWidth: "100%" }}
        value={draft.source || ""}
        onChange={(e) => {
          const r = turns.find((t) => t.id === +e.target.value);
          set({
            ...draft,
            source: r?.id,
            text: r?.session?.answer?.slice(0, 1200) || "",
          });
        }}
      >
        <option value="">手动记录经验</option>
        {turns
          .filter((t) => t.session?.answer && t.status === "succeeded")
          .map((t) => (
            <option key={t.id} value={t.id}>
              从 #{t.id} 提取 · {t.prompt.slice(0, 22)}
            </option>
          ))}
      </select>
      <textarea
        rows={3}
        maxLength={1200}
        style={{ width: "100%" }}
        value={draft.text}
        placeholder="写下项目约定、排障经验或测试方法"
        onChange={(e) => set({ ...draft, text: e.target.value })}
      />
      <div className="tools wrap">
        <label>
          <input
            type="checkbox"
            checked={draft.pin}
            onChange={(e) => set({ ...draft, pin: e.target.checked })}
          />
          置顶
        </label>
        <button
          type="button"
          disabled={busy || !draft.text.trim()}
          onClick={() => save(draft)}
        >
          {draft.id ? "更新记忆" : "添加记忆"}
        </button>
        {!!draft.id && (
          <button type="button" onClick={fresh}>
            取消编辑
          </button>
        )}
      </div>
      {state ||
        items.map((n) => (
          <details key={n.id}>
            <summary>
              #{n.id} {n.pin ? "置顶" : n.automatic ? "验证" : "经验"}{" "}
              {n.enabled ? "" : "已停用"}　{n.text.slice(0, 32)}
            </summary>
            <p style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
              {n.text}
            </p>
            <div className="tools wrap">
              {n.source && <small>来源 #{n.source}</small>}
              <button type="button" onClick={() => set(n)}>
                编辑
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => save({ ...n, enabled: !n.enabled })}
              >
                {n.enabled ? "停用" : "启用"}
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => save(n, true)}
              >
                删除
              </button>
            </div>
          </details>
        ))}
    </section>
  );
}
