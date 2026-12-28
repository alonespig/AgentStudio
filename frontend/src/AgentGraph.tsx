import { memo, useEffect, useMemo, useRef } from "react";
import {
  ReactFlow,
  Background,
  Controls,
  Handle,
  Position,
  MarkerType,
  BaseEdge,
  useReactFlow,
  type Node,
  type NodeProps,
  type Edge,
  type EdgeProps,
} from "@xyflow/react";
import {
  Blocks,
  CheckCircle2,
  CircleDashed,
  LoaderCircle,
  ShieldCheck,
  Undo2,
  XCircle,
} from "lucide-react";
import "@xyflow/react/dist/style.css";
import "./graph.css";

export type Agent = {
  id: string;
  title: string;
  task: string;
  status: string;
  model: string;
  vendor: string;
  paths: string[];
  depends_on: number[];
  calls?: number;
  attempt?: number;
  started?: string;
  finished?: string;
  history?: {
    attempt: number;
    started: string;
    finished: string;
    status: string;
  }[];
  branch?: string;
  commit?: string;
  executed_model?: string;
  name?: string;
  read_only?: boolean;
  analysis?: boolean;
  asking?: string;
  engine?: string;
  validation?: string;
};
export type Review = {
  round: number;
  approved: boolean;
  summary: string;
  findings: { agent: string; feedback: string }[];
};
export type Team = {
  engine?: string;
  board?: Record<string, { title: string; status: string; owner?: string }>;
  limit?: number;
  phase: string;
  agents: Agent[];
  host?: string;
  runtime?: string;
  dialogue?: boolean;
  smart?: boolean;
  member_engine?: string;
  routes?: Record<string, { model: string; reason: string }>;
  messages?: {
    sender: string;
    target: string;
    kind: "ask" | "send" | "reply";
    text: string;
    time: string;
  }[];
  audit?: Agent;
  reviews?: Review[];
  max_rework?: number;
};
type Step = Node<
  { agent: Agent; retry: boolean; selected: boolean; main: boolean },
  "step"
>;
const states: Record<string, string> = {
  waiting: "待执行",
  running: "执行中",
  cancelled: "已取消",
  skipped: "已跳过",
  succeeded: "完成",
  failed: "失败",
  rejected: "退回",
};
const keyOf = (id: string) =>
  id === "lead" ? "主" : id === "audit" ? "审" : id;

const StepNode = memo(function StepNode({ data }: NodeProps<Step>) {
  const { agent: a, retry, selected, main } = data;
  const Icon =
    a.status === "running"
      ? LoaderCircle
      : a.status === "succeeded"
        ? CheckCircle2
        : a.status === "rejected"
          ? Undo2
          : a.status === "failed"
            ? XCircle
            : CircleDashed;
  const ModelIcon = a.id === "audit" ? ShieldCheck : Blocks;
  return (
    <div
      className={
        "stepNode " +
        a.status +
        (selected ? " highlighted" : "") +
        (retry ? " retry" : "")
      }
      data-agent={a.id}
      title={a.task}
    >
      {a.id !== "lead" && (
        <Handle id="in" type="target" position={Position.Top} />
      )}
      {a.id !== "audit" && (
        <Handle id="out" type="source" position={Position.Bottom} />
      )}
      {a.id === "audit" ? (
        <Handle id="back" type="source" position={Position.Right} />
      ) : (
        <Handle id="redo" type="target" position={Position.Right} />
      )}
      <Handle
        id="left"
        type={a.id === "audit" ? "source" : "target"}
        position={Position.Left}
      />
      <div className="stepTop">
        <span className={main ? "stepId primary" : "stepId"}>
          {keyOf(a.id)}
        </span>
        <strong>{a.title}</strong>
        <Icon size={15} className="stepIcon" />
      </div>
      <div className="stepBottom">
        <ModelIcon size={12} />
        <span title={a.executed_model || a.model}>
          {a.executed_model || a.model}
        </span>
        <b>
          {retry ? "返工中" : states[a.status]}
          {(a.attempt ?? 0) > 1 ? " · 第 " + a.attempt + " 次" : ""}
        </b>
      </div>
    </div>
  );
});

function ReturnPath({
  sourceX: x,
  sourceY: y,
  targetX: tx,
  targetY: ty,
  data,
  markerEnd,
  style,
}: EdgeProps) {
  const side = Number(data?.side);
  const sign = Math.sign(side);
  const margin = side - 8 * sign;
  const approach = Number(data?.inner) ? ty + 50 : ty;
  let d = [
    "M",
    x,
    y,
    "H",
    margin,
    "Q",
    side,
    y,
    side,
    y - 8,
    "V",
    approach + 8,
    "Q",
    side,
    approach,
    margin,
    approach,
  ].join(" ");
  if (data?.inner) d += [" H", tx + 18 * sign, "V", ty].join(" ");
  d += " H " + tx;
  return <BaseEdge path={d} markerEnd={markerEnd} style={style} />;
}

const nodeTypes = { step: StepNode };
const edgeTypes = { feedback: ReturnPath };
const view = { padding: 0.18, maxZoom: 1.08 };
const arrow = (color: string) => ({
  type: MarkerType.ArrowClosed,
  color,
  width: 15,
  height: 15,
});

function layout(team: Team, actor: string) {
  const agents = team.audit ? [...team.agents, team.audit] : team.agents;
  const depth = new Map<string, number>();
  const layers: Agent[][] = [];
  const edges: Edge[] = [];
  const nodes: Step[] = [];
  const feedback = new Set(
    team.reviews?.flatMap((r) => r.findings.map((f) => f.agent)),
  );
  const current = new Set(
    team.phase === "reworking"
      ? team.reviews?.at(-1)?.findings.map((f) => f.agent)
      : [],
  );
  for (const agent of agents) {
    const deps = agent.depends_on.length
      ? agent.depends_on.map((i) => "A" + i)
      : agent.id === "lead"
        ? []
        : ["lead"];
    const level = deps.length
      ? 1 + Math.max(...deps.map((id) => depth.get(id) ?? 0))
      : 0;
    depth.set(agent.id, level);
    (layers[level] ??= []).push(agent);
    for (const dep of deps) {
      const active = agent.status === "running";
      const color = active
        ? "#435cde"
        : agent.status === "succeeded"
          ? "#759f9c"
          : "#adbbd3";
      edges.push({
        id: dep + "-" + agent.id,
        source: dep,
        sourceHandle: "out",
        target: agent.id,
        targetHandle: "in",
        type: "smoothstep",
        animated: active,
        style: { stroke: color, strokeWidth: active ? 2 : 1.6 },
        markerEnd: arrow(color),
      });
    }
  }
  const side = (Math.max(...layers.map((l) => l.length)) * 114 - 19) * 1.125;
  layers.forEach((layer, d) =>
    layer.forEach((agent, i) => {
      const retry = current.has(agent.id) && agent.status === "running";
      nodes.push({
        id: agent.id,
        type: "step",
        position: { x: (i - (layer.length - 1) / 2) * 228 - 95, y: d * 101 },
        data: {
          agent,
          retry,
          selected: agent.id === actor,
          main: agent.id === "lead" || agent.id === "audit",
        },
        ariaLabel:
          keyOf(agent.id) + " " + agent.title + " " + states[agent.status],
        width: 190,
        height: 66,
      });
      if (team.audit && feedback.has(agent.id)) {
        const live = current.has(agent.id);
        const left = i < (layer.length - 1) / 2;
        const color = live ? "#c36312" : "#c68a4c";
        edges.push({
          id: "back-" + agent.id,
          source: "audit",
          sourceHandle: left ? "left" : "back",
          target: agent.id,
          targetHandle: left ? "left" : "redo",
          type: "feedback",
          data: {
            side: left ? -side : side,
            inner: i > 0 && i < layer.length - 1,
          },
          animated: live,
          style: { stroke: color, strokeWidth: 1.6, strokeDasharray: "5 5" },
          markerEnd: arrow(color),
        });
      }
    }),
  );
  return { nodes, edges, depth: layers.length };
}

function ResizeView() {
  const { fitView } = useReactFlow();
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const canvas = ref.current?.closest(".flowPane");
    if (!canvas) return;
    const resize = new ResizeObserver(() => {
      void fitView(view);
    });
    resize.observe(canvas);
    return () => resize.disconnect();
  }, [fitView]);
  return <div ref={ref} hidden />;
}

export default memo(function AgentGraph({
  team,
  actor,
  select,
}: {
  team: Team;
  actor: string;
  select: (id: string) => void;
}) {
  const { nodes, edges, depth } = useMemo(
    () => layout(team, actor),
    [team, actor],
  );
  if (!nodes.length)
    return (
      <div className="graphPending">
        <CircleDashed size={17} />
        等待主 Agent 接收任务
      </div>
    );
  return (
    <div
      className="flowPane"
      onKeyDownCapture={(e) => {
        if (e.key !== "Enter" && e.key !== " ") return;
        const id = (e.target as HTMLElement).closest<HTMLElement>(
          ".react-flow__node",
        )?.dataset.id;
        if (id) {
          e.preventDefault();
          e.stopPropagation();
          select(actor === id ? "" : id);
        }
      }}
      style={{ height: Math.min(550, Math.max(194, depth * 101 + 16)) }}
    >
      <ReactFlow<Step, Edge>
        key={nodes.length}
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        nodesDraggable={false}
        nodesConnectable={false}
        edgesFocusable={false}
        deleteKeyCode={null}
        onNodeClick={(_, n) => select(actor === n.id ? "" : n.id)}
        onPaneClick={() => select("")}
        fitView
        fitViewOptions={view}
        minZoom={0.22}
        maxZoom={1.75}
        zoomOnScroll={false}
        aria-label="Agent 任务依赖"
      >
        <Background gap={16} size={1.2} color="#d8deeb" />
        <Controls
          showInteractive={false}
          fitViewOptions={view}
          position="bottom-left"
        />
        <ResizeView />
      </ReactFlow>
    </div>
  );
});
