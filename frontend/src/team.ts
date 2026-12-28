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

export function teamMembers(team: Team) {
  return team.audit ? [...team.agents, team.audit] : team.agents;
}
