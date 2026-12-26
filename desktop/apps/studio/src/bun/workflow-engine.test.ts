import { expect, test } from "bun:test";
import {
  builtinExecutors,
  runWorkflow,
  topoSort,
  WorkflowError,
  type NodeExecutor,
  type WorkflowGraph,
  type WorkflowNodeKind,
} from "./workflow-engine";

const node = (id: string, kind: WorkflowNodeKind, data: Record<string, unknown> = {}) => ({
  id,
  kind,
  position: { x: 0, y: 0 },
  data,
});
const edge = (source: string, target: string) => ({
  id: `${source}-${target}`,
  source,
  target,
});

// ── topoSort ──────────────────────────────────────────────

test("topoSort: 线性 A→B→C", () => {
  const g: WorkflowGraph = {
    nodes: [node("a", "trigger.manual"), node("b", "llm.chat"), node("c", "output.text")],
    edges: [edge("a", "b"), edge("b", "c")],
  };
  expect(topoSort(g)).toEqual(["a", "b", "c"]);
});

test("topoSort: 分支 A→B, A→C", () => {
  const g: WorkflowGraph = {
    nodes: [node("a", "trigger.manual"), node("b", "llm.chat"), node("c", "kb.search")],
    edges: [edge("a", "b"), edge("a", "c")],
  };
  const order = topoSort(g);
  expect(order[0]).toBe("a");
  expect(order.slice(1).sort()).toEqual(["b", "c"]);
});

test("topoSort: 汇聚 A→C, B→C", () => {
  const g: WorkflowGraph = {
    nodes: [node("a", "trigger.manual"), node("b", "trigger.manual"), node("c", "output.text")],
    edges: [edge("a", "c"), edge("b", "c")],
  };
  const order = topoSort(g);
  expect(order[2]).toBe("c");
  expect(order.slice(0, 2).sort()).toEqual(["a", "b"]);
});

test("topoSort: 环检测抛错", () => {
  const g: WorkflowGraph = {
    nodes: [node("a", "llm.chat"), node("b", "llm.chat")],
    edges: [edge("a", "b"), edge("b", "a")],
  };
  expect(() => topoSort(g)).toThrow(WorkflowError);
  expect(() => topoSort(g)).toThrow(/环/);
});

test("topoSort: 边引用不存在的节点抛错", () => {
  const g: WorkflowGraph = {
    nodes: [node("a", "trigger.manual")],
    edges: [edge("a", "ghost")],
  };
  expect(() => topoSort(g)).toThrow(/不存在/);
});

// ── runWorkflow ───────────────────────────────────────────

test("runWorkflow: 线性执行 + 数据传递", async () => {
  const g: WorkflowGraph = {
    nodes: [node("a", "trigger.manual"), node("b", "llm.chat"), node("c", "output.text")],
    edges: [edge("a", "b"), edge("b", "c")],
  };
  const executors = new Map<WorkflowNodeKind, NodeExecutor>();
  executors.set("trigger.manual", async (_d, _inputs) => ({ text: "hello" }));
  executors.set("llm.chat", async (_d, inputs) => ({ text: `LLM(${inputs.text})` }));
  executors.set("output.text", async (_d, inputs) => ({ text: String(inputs.text) }));
  const r = await runWorkflow(g, executors, {});
  expect(r.status).toBe("succeeded");
  expect(r.nodes.map((n) => n.nodeId)).toEqual(["a", "b", "c"]);
  expect(r.nodes[1]!.output).toEqual({ text: "LLM(hello)" });
  expect(r.output).toBe("LLM(hello)");
});

test("runWorkflow: 分支汇聚合并上游输出", async () => {
  const g: WorkflowGraph = {
    nodes: [
      node("a", "trigger.manual"),
      node("b", "llm.chat"),
      node("c", "kb.search"),
      node("d", "output.text"),
    ],
    edges: [edge("a", "b"), edge("a", "c"), edge("b", "d"), edge("c", "d")],
  };
  const executors = new Map<WorkflowNodeKind, NodeExecutor>();
  executors.set("trigger.manual", async () => ({ seed: 1 }));
  executors.set("llm.chat", async (_d, inputs) => ({ fromLlm: inputs.seed }));
  executors.set("kb.search", async (_d, inputs) => ({ fromKb: inputs.seed }));
  executors.set("output.text", async (_d, inputs) => ({
    text: `llm=${inputs.fromLlm},kb=${inputs.fromKb}`,
  }));
  const r = await runWorkflow(g, executors, {});
  expect(r.status).toBe("succeeded");
  expect(r.output).toBe("llm=1,kb=1");
});

test("runWorkflow: 节点失败则后续跳过", async () => {
  const g: WorkflowGraph = {
    nodes: [node("a", "llm.chat"), node("b", "output.text")],
    edges: [edge("a", "b")],
  };
  const executors = new Map<WorkflowNodeKind, NodeExecutor>();
  executors.set("llm.chat", async () => {
    throw new Error("boom");
  });
  executors.set("output.text", async (_d, inputs) => ({ text: String(inputs.text) }));
  const r = await runWorkflow(g, executors, {});
  expect(r.status).toBe("failed");
  expect(r.nodes[0]!.status).toBe("failed");
  expect(r.nodes[0]!.error).toBe("boom");
  expect(r.nodes[1]!.status).toBe("skipped");
});

test("runWorkflow: 未注册执行器报错", async () => {
  const g: WorkflowGraph = {
    nodes: [node("a", "kb.search")],
    edges: [],
  };
  const r = await runWorkflow(g, new Map(), {});
  expect(r.status).toBe("failed");
  expect(r.nodes[0]!.error).toMatch(/未注册执行器/);
});

test("runWorkflow: 多个 output.text 按拓扑序拼接", async () => {
  const g: WorkflowGraph = {
    nodes: [
      node("a", "trigger.manual"),
      node("b", "output.text", { text: "first" }),
      node("c", "output.text", { text: "second" }),
    ],
    edges: [edge("a", "b"), edge("b", "c")],
  };
  const executors = new Map<WorkflowNodeKind, NodeExecutor>();
  executors.set("trigger.manual", async () => ({}));
  executors.set("output.text", async (data) => ({ text: String(data.text) }));
  const r = await runWorkflow(g, executors, {});
  expect(r.output).toBe("first\nsecond");
});

test("runWorkflow: trigger.manual 透传外部输入", async () => {
  const g: WorkflowGraph = { nodes: [node("a", "trigger.manual")], edges: [] };
  const executors = new Map<WorkflowNodeKind, NodeExecutor>();
  executors.set("trigger.manual", async (_d, inputs) => inputs);
  const r = await runWorkflow(g, executors, { userInput: "abc" });
  expect(r.nodes[0]!.output).toEqual({ userInput: "abc" });
});

// ── builtinExecutors ──────────────────────────────────────

test("builtinExecutors: llm.chat 调 deps.chat", async () => {
  const ex = builtinExecutors({
    chat: async (prompt, model) => `resp(${prompt},${model ?? "?"})`,
    kbSearch: async () => [],
  });
  const out = await ex.get("llm.chat")!({ prompt: "hi", model: "gpt" }, {});
  expect(out).toEqual({ text: "resp(hi,gpt)" });
});

test("builtinExecutors: llm.chat 无 prompt 时用上游 text", async () => {
  const ex = builtinExecutors({ chat: async (p) => p, kbSearch: async () => [] });
  const out = await ex.get("llm.chat")!({}, { text: "upstream" });
  expect(out).toEqual({ text: "upstream" });
});

test("builtinExecutors: kb.search 返回 documents + text", async () => {
  const ex = builtinExecutors({
    chat: async () => "",
    kbSearch: async (q, k) => [{ title: q, content: `c${k}` }],
  });
  const out = await ex.get("kb.search")!({ query: "q", topK: 5 }, {});
  expect(out).toEqual({
    documents: [{ title: "q", content: "c5" }],
    text: "c5",
  });
});

test("builtinExecutors: output.text 透传上游 text", async () => {
  const ex = builtinExecutors({ chat: async () => "", kbSearch: async () => [] });
  const out = await ex.get("output.text")!({}, { text: "pass-through" });
  expect(out).toEqual({ text: "pass-through" });
});

test("builtinExecutors: http.request 调 fetch", async () => {
  const orig = globalThis.fetch;
  globalThis.fetch = (async () => new Response("body", { status: 200 })) as unknown as typeof fetch;
  try {
    const ex = builtinExecutors({ chat: async () => "", kbSearch: async () => [] });
    const out = await ex.get("http.request")!({ url: "http://x", method: "GET" }, {});
    expect(out).toEqual({ status: 200, body: "body", text: "body" });
  } finally {
    globalThis.fetch = orig;
  }
});
