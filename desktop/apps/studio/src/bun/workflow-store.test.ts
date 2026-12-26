import { expect, test } from "bun:test";
import {
  createWorkflow,
  deleteWorkflow,
  getWorkflow,
  listWorkflows,
  listWorkflowRuns,
  runWorkflowById,
  updateWorkflow,
} from "./workflow-store";
import type { WorkflowGraph } from "./workflow-engine";

const linearGraph: WorkflowGraph = {
  nodes: [
    { id: "a", kind: "trigger.manual", position: { x: 0, y: 0 }, data: {} },
    { id: "b", kind: "llm.chat", position: { x: 200, y: 0 }, data: { prompt: "hi" } },
    { id: "c", kind: "output.text", position: { x: 400, y: 0 }, data: {} },
  ],
  edges: [
    { id: "a-b", source: "a", target: "b" },
    { id: "b-c", source: "b", target: "c" },
  ],
};

test("createWorkflow + getWorkflow: 往返", () => {
  const id = createWorkflow("测试流", linearGraph, "描述");
  const wf = getWorkflow(id);
  expect(wf).not.toBeNull();
  expect(wf!.name).toBe("测试流");
  expect(wf!.description).toBe("描述");
  expect(wf!.graph.nodes).toHaveLength(3);
  expect(wf!.graph.edges).toHaveLength(2);
  expect(wf!.enabled).toBe(true);
  deleteWorkflow(id);
});

test("createWorkflow: 空图默认", () => {
  const id = createWorkflow("空流");
  const wf = getWorkflow(id);
  expect(wf!.graph.nodes).toHaveLength(0);
  expect(wf!.graph.edges).toHaveLength(0);
  deleteWorkflow(id);
});

test("listWorkflows: 按更新时间倒序", () => {
  const a = createWorkflow("a");
  const b = createWorkflow("b");
  updateWorkflow(a, { name: "a-updated" });
  const list = listWorkflows();
  expect(list[0]!.id).toBe(a);
  expect(list[0]!.name).toBe("a-updated");
  expect(list[1]!.id).toBe(b);
  deleteWorkflow(a);
  deleteWorkflow(b);
});

test("updateWorkflow: 更新 graph + enabled", () => {
  const id = createWorkflow("原", linearGraph);
  updateWorkflow(id, { enabled: false, graph: { nodes: [], edges: [] } });
  const wf = getWorkflow(id);
  expect(wf!.enabled).toBe(false);
  expect(wf!.graph.nodes).toHaveLength(0);
  deleteWorkflow(id);
});

test("deleteWorkflow: 删除 + 级联删 runs", async () => {
  const id = createWorkflow("待删", linearGraph);
  await runWorkflowById(
    id,
    {},
    {
      chat: async () => "ok",
      kbSearch: async () => [],
    },
  );
  expect(listWorkflowRuns(id)).toHaveLength(1);
  deleteWorkflow(id);
  expect(getWorkflow(id)).toBeNull();
  expect(listWorkflowRuns(id)).toHaveLength(0);
});

test("runWorkflowById: 线性图执行 + 存 run 记录", async () => {
  const id = createWorkflow("执行测试", linearGraph);
  const result = await runWorkflowById(
    id,
    { userInput: "x" },
    {
      chat: async (prompt) => `LLM(${prompt})`,
      kbSearch: async () => [],
    },
  );
  expect(result.status).toBe("succeeded");
  expect(result.output).toBe("LLM(hi)");
  expect(result.nodes).toHaveLength(3);
  const runs = listWorkflowRuns(id);
  expect(runs).toHaveLength(1);
  expect(runs[0]!.status).toBe("succeeded");
  deleteWorkflow(id);
});

test("runWorkflowById: 不存在的 id 抛错", async () => {
  await expect(
    runWorkflowById(
      999999,
      {},
      {
        chat: async () => "",
        kbSearch: async () => [],
      },
    ),
  ).rejects.toThrow(/不存在/);
});

test("runWorkflowById: 节点失败记 failed run", async () => {
  const g: WorkflowGraph = {
    nodes: [{ id: "a", kind: "llm.chat", position: { x: 0, y: 0 }, data: { prompt: "x" } }],
    edges: [],
  };
  const id = createWorkflow("失败测试", g);
  const result = await runWorkflowById(
    id,
    {},
    {
      chat: async () => {
        throw new Error("llm 挂了");
      },
      kbSearch: async () => [],
    },
  );
  expect(result.status).toBe("failed");
  const runs = listWorkflowRuns(id);
  expect(runs[0]!.status).toBe("failed");
  deleteWorkflow(id);
});
