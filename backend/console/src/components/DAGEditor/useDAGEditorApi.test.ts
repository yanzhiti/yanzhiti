// useDAGEditorApi TDD 测试 — P0c-API集成
// 测试DAGEditor与DecisionBus API的集成逻辑
import { describe, it, expect, vi, beforeEach } from "vitest";
import {
  loadDAGFromApi,
  saveDAGToApi,
  executeDAGOnApi,
  dagDefinitionToEditorState,
  editorStateToDagDefinition,} from "./useDAGEditorApi";
import type { DAGDefinition } from "./types";

// ── Mock API模块 ──────────────────────────────────────────────
const mockGetDAG = vi.fn();
const mockSaveDAG = vi.fn();
const mockExecuteDAG = vi.fn();

vi.mock("../../api/modules/decisionBus", () => ({
  getDAG: (...args: unknown[]) => mockGetDAG(...args),
  saveDAG: (...args: unknown[]) => mockSaveDAG(...args),
  executeDAG: (...args: unknown[]) => mockExecuteDAG(...args),
}));

// ── 测试数据 ──────────────────────────────────────────────────
const sampleDAG: DAGDefinition = {
  dag_id: "test-dag-001",
  name: "测试DAG",
  nodes: [
    { id: "n1", label: "决策", node_type: "decision_bus", status: "idle" },
    { id: "n2", label: "共识", node_type: "swarm", status: "idle" },
  ],
  edges: [
    { id: "e1", source: "n1", target: "n2", label: "决策→共识" },
  ],
};

describe("dagDefinitionToEditorState", () => {
  it("应正确转换DAGDefinition为DAGEditorState", () => {
    const state = dagDefinitionToEditorState(sampleDAG);
    expect(state.dagId).toBe("test-dag-001");
    expect(state.dagName).toBe("测试DAG");
    expect(state.isDirty).toBe(false);
    expect(state.isRunning).toBe(false);
    expect(state.nodes).toHaveLength(2);
    expect(state.nodes[0].type).toBe("decisionBus");
    expect(state.nodes[1].type).toBe("swarm");
    expect(state.edges).toHaveLength(1);
  });

  it("空DAG应返回空状态", () => {
    const emptyDAG: DAGDefinition = { dag_id: "", name: "", nodes: [], edges: [] };
    const state = dagDefinitionToEditorState(emptyDAG);
    expect(state.nodes).toHaveLength(0);
    expect(state.edges).toHaveLength(0);
  });
});

describe("editorStateToDagDefinition", () => {
  it("应正确转换DAGEditorState为DAGDefinition", () => {
    const state = dagDefinitionToEditorState(sampleDAG);
    const dag = editorStateToDagDefinition(state);
    expect(dag.dag_id).toBe("test-dag-001");
    expect(dag.name).toBe("测试DAG");
    expect(dag.nodes).toHaveLength(2);
    expect(dag.nodes[0].node_type).toBe("decision_bus");
    expect(dag.nodes[1].node_type).toBe("swarm");
    expect(dag.edges).toHaveLength(1);
  });
});

describe("loadDAGFromApi", () => {
  beforeEach(() => {
    mockGetDAG.mockReset();
  });

  it("成功加载DAG应返回success", async () => {
    mockGetDAG.mockResolvedValue(sampleDAG);
    const result = await loadDAGFromApi("test-dag-001");
    expect(result.success).toBe(true);
    if (result.success) {
      expect(result.dag.dag_id).toBe("test-dag-001");
    }
  });

  it("加载失败应返回error", async () => {
    mockGetDAG.mockRejectedValue(new Error("DAG不存在"));
    const result = await loadDAGFromApi("nonexistent");
    expect(result.success).toBe(false);
    if (!result.success) {
      expect(result.error).toBe("DAG不存在");
    }
  });
});

describe("saveDAGToApi", () => {
  beforeEach(() => {
    mockSaveDAG.mockReset();
  });

  it("成功保存DAG应返回success", async () => {
    mockSaveDAG.mockResolvedValue(sampleDAG);
    const result = await saveDAGToApi(sampleDAG);
    expect(result.success).toBe(true);
    expect(mockSaveDAG).toHaveBeenCalledWith(sampleDAG);
  });

  it("保存失败应返回error", async () => {
    mockSaveDAG.mockRejectedValue(new Error("网络错误"));
    const result = await saveDAGToApi(sampleDAG);
    expect(result.success).toBe(false);
    if (!result.success) {
      expect(result.error).toBe("网络错误");
    }
  });
});

describe("executeDAGOnApi", () => {
  beforeEach(() => {
    mockExecuteDAG.mockReset();
  });

  it("成功执行DAG应返回success", async () => {
    mockExecuteDAG.mockResolvedValue({ decision: "ok", confidence: 0.95 });
    const result = await executeDAGOnApi("test-dag-001", { input: "test" });
    expect(result.success).toBe(true);
  });

  it("执行失败应返回error", async () => {
    mockExecuteDAG.mockRejectedValue(new Error("执行超时"));
    const result = await executeDAGOnApi("test-dag-001");
    expect(result.success).toBe(false);
    if (!result.success) {
      expect(result.error).toBe("执行超时");
    }
  });
});