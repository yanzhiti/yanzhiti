/** 可视化工作流纯类型（frontend + bun 共享，不依赖 electrobun）。 */

export type WorkflowNodeKind =
  | "trigger.manual"
  | "llm.chat"
  | "kb.search"
  | "output.text"
  | "http.request";

export type WorkflowNode = {
  id: string;
  kind: WorkflowNodeKind;
  position: { x: number; y: number };
  data: Record<string, unknown>;
};

export type WorkflowEdge = {
  id: string;
  source: string;
  target: string;
};

export type WorkflowGraph = {
  nodes: WorkflowNode[];
  edges: WorkflowEdge[];
};
