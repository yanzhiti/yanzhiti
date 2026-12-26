/**
 * 可视化工作流执行引擎（纯逻辑，不依赖 DB / RPC / electrobun）。
 *
 * 图 = 节点 + 边（DAG）。引擎做拓扑排序后按序执行节点，每个节点接收上游输出、
 * 产生下游输入。节点执行器通过注册表注入，引擎本身不关心具体副作用——
 * 这样引擎可单测，生产执行器单独接 chat / kb / http。
 *
 * MVP 节点类型：
 *  - trigger.manual  ：手动触发，透传外部输入
 *  - llm.chat        ：LLM 调用，data.prompt + 上游 input → { text }
 *  - kb.search       ：知识库检索，data.query + 上游 input → { documents }
 *  - output.text     ：输出，透传上游 input
 *  - http.request    ：HTTP 请求，data.url/method → { status, body }
 */
import type {
  WorkflowNodeKind,
  WorkflowNode,
  WorkflowEdge,
  WorkflowGraph,
} from "../shared/workflow-types";
export type { WorkflowNodeKind, WorkflowNode, WorkflowEdge, WorkflowGraph };

export type NodeOutput = Record<string, unknown>;

export type NodeExecutor = (
  data: Record<string, unknown>,
  inputs: NodeOutput,
) => Promise<NodeOutput>;

export type NodeStatus = "pending" | "running" | "succeeded" | "failed" | "skipped";

export type WorkflowNodeResult = {
  nodeId: string;
  status: NodeStatus;
  output: NodeOutput | null;
  error: string | null;
  startedAt: number;
  finishedAt: number | null;
};

export type WorkflowRunResult = {
  status: "succeeded" | "failed";
  nodes: WorkflowNodeResult[];
  /** output.text 节点的合并输出（按拓扑序拼接）。 */
  output: string;
  startedAt: number;
  finishedAt: number;
};

export class WorkflowError extends Error {
  constructor(
    message: string,
    public code: "cycle" | "missing-node" | "unknown-kind" | "executor-error",
    public detail?: unknown,
  ) {
    super(message);
    this.name = "WorkflowError";
  }
}

// ---------------------------------------------------------------------------
// 拓扑排序（Kahn 算法）
// ---------------------------------------------------------------------------

export function topoSort(graph: WorkflowGraph): string[] {
  const nodeIds = new Set(graph.nodes.map((n) => n.id));
  for (const e of graph.edges) {
    if (!nodeIds.has(e.source) || !nodeIds.has(e.target)) {
      throw new WorkflowError(`边引用了不存在的节点: ${e.source} → ${e.target}`, "missing-node", e);
    }
  }
  const indeg = new Map<string, number>();
  for (const n of graph.nodes) indeg.set(n.id, 0);
  for (const e of graph.edges) indeg.set(e.target, (indeg.get(e.target) ?? 0) + 1);
  const adj = new Map<string, string[]>();
  for (const n of graph.nodes) adj.set(n.id, []);
  for (const e of graph.edges) adj.get(e.source)?.push(e.target);

  const queue: string[] = [];
  for (const [id, d] of indeg) if (d === 0) queue.push(id);
  const order: string[] = [];
  while (queue.length) {
    const id = queue.shift()!;
    order.push(id);
    for (const next of adj.get(id) ?? []) {
      indeg.set(next, (indeg.get(next) ?? 1) - 1);
      if ((indeg.get(next) ?? 0) === 0) queue.push(next);
    }
  }
  if (order.length !== graph.nodes.length) {
    const cyclic = graph.nodes.filter((n) => !order.includes(n.id)).map((n) => n.id);
    throw new WorkflowError(`图中存在环，涉及节点: ${cyclic.join(", ")}`, "cycle", cyclic);
  }
  return order;
}

// ---------------------------------------------------------------------------
// 执行引擎
// ---------------------------------------------------------------------------

export async function runWorkflow(
  graph: WorkflowGraph,
  executors: Map<WorkflowNodeKind, NodeExecutor>,
  externalInput: NodeOutput = {},
): Promise<WorkflowRunResult> {
  const order = topoSort(graph);
  const nodeMap = new Map(graph.nodes.map((n) => [n.id, n]));
  if (nodeMap.size !== graph.nodes.length) {
    throw new WorkflowError("工作流包含重复的节点 ID", "unknown-kind");
  }
  const outputs = new Map<string, NodeOutput>();
  const results: WorkflowNodeResult[] = [];
  const startedAt = Date.now();
  let failed = false;

  for (const nodeId of order) {
    const node = nodeMap.get(nodeId)!;
    const startedAtNode = Date.now();
    if (failed) {
      results.push({
        nodeId,
        status: "skipped",
        output: null,
        error: null,
        startedAt: startedAtNode,
        finishedAt: startedAtNode,
      });
      continue;
    }
    const upstream: NodeOutput = {};
    for (const e of graph.edges) {
      if (e.target !== nodeId) continue;
      const up = outputs.get(e.source);
      if (up) Object.assign(upstream, up);
    }
    const initialInput = node.kind === "trigger.manual" ? externalInput : upstream;
    const executor = executors.get(node.kind);
    if (!executor) {
      results.push({
        nodeId,
        status: "failed",
        output: null,
        error: `未注册执行器: ${node.kind}`,
        startedAt: startedAtNode,
        finishedAt: Date.now(),
      });
      failed = true;
      continue;
    }
    try {
      const out = await executor(node.data, initialInput);
      outputs.set(nodeId, out);
      results.push({
        nodeId,
        status: "succeeded",
        output: out,
        error: null,
        startedAt: startedAtNode,
        finishedAt: Date.now(),
      });
    } catch (e) {
      results.push({
        nodeId,
        status: "failed",
        output: null,
        error: e instanceof Error ? e.message : String(e),
        startedAt: startedAtNode,
        finishedAt: Date.now(),
      });
      failed = true;
    }
  }

  const outputParts: string[] = [];
  for (const r of results) {
    if (r.status !== "succeeded" || !r.output) continue;
    const node = nodeMap.get(r.nodeId);
    if (node?.kind === "output.text" && typeof r.output.text === "string") {
      outputParts.push(r.output.text);
    }
  }

  return {
    status: failed ? "failed" : "succeeded",
    nodes: results,
    output: outputParts.join("\n"),
    startedAt,
    finishedAt: Date.now(),
  };
}

// ---------------------------------------------------------------------------
// 内置执行器（生产：接 chat / kb / fetch）
// ---------------------------------------------------------------------------

export const builtinExecutors = (deps: {
  chat: (prompt: string, model?: string) => Promise<string>;
  kbSearch: (query: string, topK?: number) => Promise<{ title: string; content: string }[]>;
}): Map<WorkflowNodeKind, NodeExecutor> => {
  const m = new Map<WorkflowNodeKind, NodeExecutor>();
  m.set("trigger.manual", async (_data, inputs) => inputs);
  m.set("llm.chat", async (data, inputs) => {
    const prompt = String(data.prompt ?? inputs.text ?? "");
    const model = typeof data.model === "string" ? data.model : undefined;
    const text = await deps.chat(prompt, model);
    return { text };
  });
  m.set("kb.search", async (data, inputs) => {
    const query = String(data.query ?? inputs.text ?? "");
    const topK = typeof data.topK === "number" ? data.topK : 3;
    const documents = await deps.kbSearch(query, topK);
    return { documents, text: documents.map((d) => d.content).join("\n\n") };
  });
  m.set("output.text", async (_data, inputs) => ({ text: String(inputs.text ?? "") }));
  m.set("http.request", async (data, _inputs) => {
    const url = String(data.url ?? "");
    const method = String(data.method ?? "GET");
    const res = await fetch(url, { method, signal: AbortSignal.timeout(30_000) });
    const body = await res.text();
    return { status: res.status, body, text: body };
  });
  return m;
};
