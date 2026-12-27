import { useState } from "react";
import { Badge, Button, Spinner } from "@radix-ui/themes";
import {
  Package,
  CircleCheck,
  CircleX,
  ExternalLink,
  FlaskConical,
  Github,
  RefreshCw,
} from "lucide-react";
import { toast } from "sonner";
import { api } from "./api";
import type { Run } from "./RunStudio";
import type { Delivery } from "./GitHub";
import "./checks.css";

export type Report = {
  environment?: {
    id: string;
    node: string[];
    python: boolean;
    size?: number;
    hit?: boolean;
    requests?: number;
    state: string;
  };
  state: string;
  steps: {
    name: string;
    state: string;
    output?: string;
    code?: number;
    ms?: number;
  }[];
};
export type Repair = {
  round: number;
  number: number;
  head: string;
  base: string;
  owners: string[];
  parent: number;
};
export type CI = {
  state: string;
  checked_at?: string;
  message?: string;
  repair_id?: number;
  runs: {
    id: number;
    name: string;
    result: string | null;
    status: string;
    url: string;
    attempt: number;
    errors?: {
      job: string;
      steps: string[];
      annotations: { path: string; line?: number; message: string }[];
    }[];
  }[];
};
export const checkStates: Record<string, string> = {
  preparing: "准备依赖",
  ready: "已就绪",
  running: "检查中",
  passed: "通过",
  failed: "失败",
  skipped: "未检测到检查项",
  waiting: "等待工作流",
  retrying: "等待重试",
  unavailable: "无法读取",
  stopped: "已停止",
  busy: "等待返工",
  settling: "核对结果",
  incomplete: "未全部通过",
  none: "未发现工作流",
  success: "通过",
  failure: "失败",
  cancelled: "已取消",
  in_progress: "执行中",
  queued: "排队中",
  timed_out: "超时",
  neutral: "中立",
  action_required: "需要处理",
  blocked: "已阻止",
  interrupted: "已中断",
};
export function tracking(state?: string) {
  return (
    !!state &&
    ["running", "waiting", "retrying", "busy", "settling"].includes(state)
  );
}
function Status({ state }: { state: string }) {
  const color = ["passed", "success"].includes(state)
    ? "teal"
    : ["failed", "failure", "unavailable"].includes(state)
      ? "red"
      : tracking(state)
        ? "indigo"
        : "gray";
  return (
    <Badge color={color}>
      {tracking(state) && <Spinner size="1" />}
      {checkStates[state] || state}
    </Badge>
  );
}

export function LocalChecks({ report }: { report: Report }) {
  const env = report.environment;
  return (
    <section aria-label="沙箱检查" className="checkPanel">
      {env && (
        <div className="envBox">
          <div className="checkHead">
            <Package size={16} />
            <strong>项目环境</strong>
            {env.state === "ready" ? (
              <Badge color={env.hit ? "teal" : "indigo"}>
                {env.hit ? "命中缓存" : "新建缓存"}
              </Badge>
            ) : report.state === "interrupted" ? (
              <Status state="interrupted" />
            ) : env.state === "preparing" ? (
              <Badge>
                <Spinner size="1" />
                准备依赖
              </Badge>
            ) : (
              <Status state="failed" />
            )}
          </div>
          <div className="checkCaption">
            <code>{env.id}</code>
            {env.size != null && (
              <span>
                {env.size < 1048576
                  ? Math.ceil(env.size / 1024) + " KiB"
                  : (env.size / 1048576).toFixed(1) + " MiB"}
              </span>
            )}
            {env.node.map((p) => (
              <span key={p}>Node 22 · {p === "." ? "根目录" : p}</span>
            ))}
            {env.python && <span>Python 3.14</span>}
          </div>
          <p>
            {env.state === "ready"
              ? "每个沙箱使用独立副本，运行时断网。"
              : env.state === "failed"
                ? "依赖准备失败，请查看运行日志。"
                : report.state === "interrupted"
                  ? "环境准备已中止。"
                  : "正在安全下载与安装依赖，首次构建可能需要几分钟。"}
          </p>
        </div>
      )}
      {(!env || report.steps.length > 0 || report.state === "skipped") && (
        <>
          <div className="checkHead">
            <FlaskConical size={16} />
            <strong>沙箱检查</strong>
            <Status state={report.state} />
          </div>
          {report.steps.map((item, i) => (
            <details key={item.name + i} open={item.state === "failed"}>
              <summary>
                {item.state === "running" ? (
                  <Spinner size="1" />
                ) : item.state === "passed" ? (
                  <CircleCheck size={15} color="var(--teal-10)" />
                ) : (
                  <CircleX size={15} color="var(--red-10)" />
                )}
                {item.name}
                <small>
                  {item.ms != null
                    ? (item.ms / 1000).toFixed(1) + " s"
                    : checkStates[item.state]}
                </small>
              </summary>
              <pre>
                {item.output ||
                  (item.code != null ? "退出码 " + item.code : "等待命令输出")}
              </pre>
            </details>
          ))}
          {report.state === "passed" &&
            !report.steps.some(({ name }) =>
              /^(Python unittest|pytest|Node 测试|npm run test)( · |$)/.test(
                name,
              ),
            ) && <p>仅完成代码检查，未识别到项目测试。</p>}
          {report.state === "skipped" && (
            <p>没有识别到可运行的离线检查，发布前请手动验证。</p>
          )}
        </>
      )}
    </section>
  );
}

export function Actions({
  run,
  update,
  jump,
}: {
  run: Run;
  update: (r: Run) => void;
  jump: (id: number) => void;
}) {
  const [busy, setBusy] = useState(false);
  const d = run.delivery;
  const ci = d?.ci;
  if (!ci || !d.result) return null;
  async function refresh() {
    setBusy(true);
    try {
      const delivery = await api<Delivery>(
        "/runs/" + run.id + "/ci/refresh",
        {},
      );
      update({ ...run, delivery });
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="checkPanel" aria-label="GitHub Actions">
      <div className="checkHead">
        <Github size={16} />
        <strong>GitHub Actions</strong>
        <Status state={ci.state} />
      </div>
      <div className="checkCaption">
        <a href={d.result.url} target="_blank" rel="noreferrer">
          PR #{d.result.number}
        </a>
        <code>{d.result.commit.slice(0, 8)}</code>
        {ci.checked_at && (
          <span>
            {new Date(ci.checked_at).toLocaleTimeString("zh-CN")} 更新
          </span>
        )}
        {!tracking(ci.state) && !ci.repair_id && (
          <Button
            size="1"
            color="gray"
            variant="soft"
            loading={busy}
            onClick={refresh}
          >
            <RefreshCw size={12} />
            重新检查
          </Button>
        )}
      </div>
      {ci.runs.map((w) => (
        <div className="actionRow" key={w.id}>
          <div className="checkHead">
            <a href={w.url} target="_blank" rel="noreferrer">
              {w.name} <ExternalLink size={12} />
            </a>
            {w.attempt > 1 && <small>第 {w.attempt} 次</small>}
            <Status
              state={w.result === "skipped" ? "已跳过" : w.result || w.status}
            />
          </div>
          {w.errors?.map((err, i) => (
            <div className="actionError" key={i}>
              <strong>{[err.job, ...err.steps].join(" / ")}</strong>
              {err.annotations.map((a, j) => (
                <p key={j}>
                  <code>
                    {a.path}
                    {a.line ? " · L" + a.line : ""}
                  </code>{" "}
                  {a.message}
                </p>
              ))}
            </div>
          ))}
        </div>
      ))}
      {ci.message && <p>{ci.message}</p>}
      {ci.repair_id && (
        <Button size="1" variant="soft" onClick={() => jump(ci.repair_id!)}>
          查看返工任务 #{ci.repair_id}
        </Button>
      )}
      {tracking(ci.state) && (
        <p>
          {d.auto_repair
            ? "失败后将按原任务分工返工，更新 PR 前需重新审批。"
            : "仅跟踪此次提交，不自动返工。"}
        </p>
      )}
    </section>
  );
}
