import type { Run } from "./RunStudio";
import type { Project } from "./api";
import type { Agent } from "./Library";
import { toast } from "sonner";
export type Branch = {
  name: string;
  head: string;
  base: string;
  state: string;
  title: string;
  requires?: string[];
  review?: { note: string; target: string };
  actor?: string;
  run?: number;
};
export type Task = {
  title: string;
  task: string;
  depends_on: number[];
  slot: number;
  auto?: boolean;
  engine?: string | null;
  analysis: boolean;
  review: boolean;
  slug: string;
  skills: string[];
  paths: string[];
};
export type Meta = {
  id: number;
  title: string;
  project_id: number;
  pinned: boolean;
  archived: boolean;
  updated: string;
};
export type Usage = {
  actor: string;
  model: string;
  totalTokens: number;
  cachedInputTokens: number;
  outputTokens: number;
  cost: number | null;
  vendor: string;
  inputTokens: number;
  actual?: number | null;
  basis?: string;
  engine?: string;
  seconds?: number;
};
export type Turn = Run & {
  session?: {
    branch: string;
    head: string;
    commit?: string;
    source_run?: number;
    stop_reason?: { phase: string; seconds: number };
    recovery?: { drafts: string[]; completed: string[] };
    resumed_from?: number;
    continued?: number | "branch";
    integration?: { sha: string; check: number; note: string; time: string };
    mode: string;
    engine?: string;
    answer?: string;
    plan?: Task[];
    skills: string[];
    lead: Agent;
    usage?: Usage[];
    publish_head?: string;
    preview?: { width: number; findings: string[] }[];
  };
  team: (NonNullable<Run["team"]> & { pool: Agent[] }) | null;
};
export type Handoff = {
  action: string;
  head: string;
  run?: number;
  branches?: string[];
  files?: number;
  checks?: string;
  url?: string;
  publication?: Omit<Handoff, "head">;
};
export type Room = Meta & {
  handoff?: Handoff;
  repository: Project["repository"];
  memory: string;
  branches: Branch[];
  files: string[];
  history: { sha: string; title: string; time: string }[];
  runs: Turn[];
};
export type Log = {
  actor?: string;
  id: number;
  kind: string;
  message: string;
  time: string;
};
export function runFailure(rows: Log[]) {
  const warning = rows.filter((row) => row.kind === "warning").at(-1)?.message;
  if (warning?.includes("主会话中断 · max-tokens"))
    return "主 Agent 的单次输出达到上限，这次任务已中断。可将大文件拆成多次编辑后重试。";
  return warning;
}
export type Edit = (
  action: string,
  fields?: Record<string, unknown>,
) => Promise<Branch>;
export const fail = (e: unknown) => {
  toast.error((e as Error).message);
};
export const active = (s?: string) =>
  !!s && ["queued", "running", "cancelling"].includes(s);
export const status: Record<string, string> = {
  queued: "排队中",
  waiting: "等待",
  running: "执行中",
  succeeded: "已完成",
  failed: "失败",
  cancelled: "已停止",
  cancelling: "停止中",
  open: "待审查",
  approved: "已通过",
  rejected: "已退回",
  merged: "已合并",
  main: "集成分支",
  skipped: "跳过",
};
export const agentKey = (a: Agent) =>
  a.name ? "@" + a.name : a.vendor + "/" + a.model;
export function guard() {
  return (
    !document.querySelector("[data-unsaved=true]") ||
    confirm("尚有文件未保存，放弃修改？")
  );
}
