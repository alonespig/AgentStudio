import { useEffect, useState } from "react";
import { Clock3, Save } from "lucide-react";
import type { Log, Turn } from "./studio";
const clock = (s: number) =>
  Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
export function RunClock({ turn, logs }: { turn: Turn; logs: Log[] }) {
  const [now, tick] = useState(Date.now);
  useEffect(() => {
    const id = setInterval(() => tick(Date.now()), 1000);
    return () => clearInterval(id);
  }, []);
  const rows = new Map<string, Log>();
  for (const item of logs)
    if (item.kind === "budget") {
      const [name, limit] = item.message.split(" ");
      if (+limit > 0) rows.set(name, item);
      else rows.delete(name);
    }
  const recent = logs.slice().reverse();
  const saved = recent.find((v) => v.kind === "checkpoint");
  const latest = recent.find((v) =>
    ["command", "exit", "edit", "test", "status", "checkpoint"].includes(
      v.kind,
    ),
  );
  const ago = (v: Log) =>
    Math.max(0, Math.floor((now - Date.parse(v.time)) / 1000));
  if (!rows.size && !saved && !latest) return null;
  return (
    <section className="runClock" aria-label="执行进度">
      {[...rows].map(([actor, v]) => {
        const [, limit, offset] = v.message.split(" ");
        const elapsed = Math.min(+limit, ago(v) + +offset);
        return (
          <div key={actor} className="tools">
            <Clock3 size={14} />
            <strong>
              {actor === "solo"
                ? "开发"
                : actor === "lead"
                  ? "规划"
                  : actor === "audit"
                    ? "审查"
                    : actor}
            </strong>
            <progress
              className="flex"
              max={limit}
              value={elapsed}
              aria-label={actor + " 本轮用时"}
            />
            <small>
              {clock(elapsed)} / {clock(+limit)}
            </small>
          </div>
        );
      })}
      {latest && latest.id !== saved?.id && (
        <small className="ellipsis">
          {ago(latest)} 秒前 · {latest.message.slice(0, 100)}
        </small>
      )}
      {saved && (
        <small>
          <Save size={12} /> {saved.actor === "solo" ? "" : saved.actor}{" "}
          {saved.message} · {ago(saved)} 秒前
        </small>
      )}
      {turn.status === "cancelling" && <small>正在停止执行…</small>}
    </section>
  );
}
