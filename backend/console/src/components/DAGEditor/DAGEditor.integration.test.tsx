// DAGEditor 集成测试 — P0-可视化编排层
// 测试序列化/反序列化与组件交互逻辑
// jsdom环境下@xyflow/react由mock提供，不测试真实渲染
import { describe, it, expect, vi } from "vitest";
import {
  NODE_TYPES,
  NODE_COLORS,
  NODE_ICONS,
  serializeDAG,
  deserializeDAG,
  type DAGEditorState,
} from "./types";

// ── Mock @xyflow/react ───────────────────────────────────────
vi.mock("@xyflow/react", () => ({
  ReactFlow: () => null,
  Background: () => null,
  Controls: () => null,
  MiniMap: () => null,
  Handle: () => null,
  Position: { Top: "top", Bottom: "bottom", Left: "left", Right: "right" },
  useNodesState: () => [[], vi.fn(), vi.fn()],
  useEdgesState: () => [[], vi.fn(), vi.fn()],
  useReactFlow: () => ({ screenToFlowPosition: vi.fn((p) => p) }),
  addEdge: vi.fn((conn, edges) => [...edges, conn]),
  useOnSelectionChange: () => undefined,
}));

// ── Mock lucide-react ────────────────────────────────────────
vi.mock("lucide-react", () => ({
  Zap: () => null,
  Network: () => null,
  Coins: () => null,
  GitBranch: () => null,
  Dna: () => null,
  Puzzle: () => null,
  Save: () => null,
  Undo2: () => null,
  Redo2: () => null,
  LayoutGrid: () => null,
  Trash2: () => null,
}));

// ── 1. 组件导入测试 ──────────────────────────────────────────

describe("DAGEditor 组件导入", () => {
  it("应能成功导入DAGEditor组件", async () => {
    const mod = await import("./index");
    expect(mod.default).toBeDefined();
    expect(typeof mod.default).toBe("function");
  });

  it("应导出所有类型和工具函数", async () => {
    const mod = await import("./index");
    expect(mod.NODE_TYPES).toBeDefined();
    expect(mod.NODE_COLORS).toBeDefined();
    expect(mod.NODE_ICONS).toBeDefined();
    expect(mod.serializeDAG).toBeDefined();
    expect(mod.deserializeDAG).toBeDefined();
  });
});

// ── 2. 节点组件导入测试 ──────────────────────────────────────

describe("DAGEditor 节点组件导入", () => {
  const nodeModules = [
    { name: "DecisionBusNode", path: "./nodes/DecisionBusNode" },
    { name: "SwarmNode", path: "./nodes/SwarmNode" },
    { name: "EconomyNode", path: "./nodes/EconomyNode" },
    { name: "DAGSubNode", path: "./nodes/DAGSubNode" },
    { name: "EvolutionNode", path: "./nodes/EvolutionNode" },
    { name: "CustomNode", path: "./nodes/CustomNode" },
  ];

  for (const { name, path } of nodeModules) {
    it(`${name} 应能成功导入`, async () => {
      const mod = await import(path);
      expect(mod.default).toBeDefined();
      expect(typeof mod.default).toBe("function");
    });
  }
});

// ── 3. BaseNode导入测试 ──────────────────────────────────────

describe("DAGEditor BaseNode导入", () => {
  it("BaseNode 应能成功导入", async () => {
    const mod = await import("./nodes/BaseNode");
    expect(mod.default).toBeDefined();
    expect(typeof mod.default).toBe("function");
  });
});

// ── 4. 序列化/反序列化端到端测试 ─────────────────────────────

describe("DAGEditor 端到端序列化", () => {
  it("完整DAG应能正确序列化→反序列化→序列化(往返一致)", () => {
    const original: DAGEditorState = {
      dagId: "e2e-dag-001",
      dagName: "端到端测试DAG",
      isDirty: true,
      isRunning: false,
      nodes: [
        {
          id: "db-1",
          type: "decisionBus",
          position: { x: 100, y: 50 },
          data: {
            id: "db-1",
            label: "主决策",
            node_type: "decision_bus",
            status: "running",
            selected: false,
          },
        },
        {
          id: "sw-1",
          type: "swarm",
          position: { x: 300, y: 50 },
          data: {
            id: "sw-1",
            label: "共识层",
            node_type: "swarm",
            status: "idle",
            selected: false,
          },
        },
        {
          id: "ec-1",
          type: "economy",
          position: { x: 500, y: 50 },
          data: {
            id: "ec-1",
            label: "经济结算",
            node_type: "economy",
            status: "completed",
            selected: true,
          },
        },
      ],
      edges: [
        {
          id: "e-db-sw",
          source: "db-1",
          target: "sw-1",
          label: "决策→共识",
          data: {
            id: "e-db-sw",
            source: "db-1",
            target: "sw-1",
            label: "决策→共识",
          },
        },
        {
          id: "e-sw-ec",
          source: "sw-1",
          target: "ec-1",
          label: "共识→结算",
          data: {
            id: "e-sw-ec",
            source: "sw-1",
            target: "ec-1",
            label: "共识→结算",
            condition: "consensus_reached == true",
          },
        },
      ],
    };

    // 序列化
    const serialized = serializeDAG(original);
    expect(serialized.dag_id).toBe("e2e-dag-001");
    expect(serialized.name).toBe("端到端测试DAG");
    expect(serialized.nodes).toHaveLength(3);
    expect(serialized.edges).toHaveLength(2);
    expect(serialized.edges[1].condition).toBe("consensus_reached == true");

    // 反序列化
    const deserialized = deserializeDAG(serialized);
    expect(deserialized.dagId).toBe("e2e-dag-001");
    expect(deserialized.nodes).toHaveLength(3);
    expect(deserialized.nodes[0].type).toBe("decisionBus");
    expect(deserialized.nodes[1].type).toBe("swarm");
    expect(deserialized.nodes[2].type).toBe("economy");
    expect(deserialized.edges).toHaveLength(2);

    // 再次序列化(往返一致)
    const reserialized = serializeDAG(deserialized);
    expect(reserialized.dag_id).toBe(serialized.dag_id);
    expect(reserialized.name).toBe(serialized.name);
    expect(reserialized.nodes).toHaveLength(serialized.nodes.length);
    expect(reserialized.edges).toHaveLength(serialized.edges.length);
  });

  it("带config和executor_type的节点应完整保留", () => {
    const state: DAGEditorState = {
      dagId: "cfg-dag",
      dagName: "配置测试",
      isDirty: false,
      isRunning: false,
      nodes: [
        {
          id: "custom-1",
          type: "custom",
          position: { x: 0, y: 0 },
          data: {
            id: "custom-1",
            label: "Python执行器",
            node_type: "custom",
            executor_type: "python",
            config: { timeout: 60, retries: 3, env: "production" },
            status: "idle",
            selected: false,
          },
        },
      ],
      edges: [],
    };

    const serialized = serializeDAG(state);
    expect(serialized.nodes[0].executor_type).toBe("python");
    expect(serialized.nodes[0].config).toEqual({
      timeout: 60,
      retries: 3,
      env: "production",
    });

    const deserialized = deserializeDAG(serialized);
    expect(deserialized.nodes[0].data.executor_type).toBe("python");
    expect(deserialized.nodes[0].data.config).toEqual({
      timeout: 60,
      retries: 3,
      env: "production",
    });
  });
});

// ── 5. NODE_TYPES/NODE_COLORS/NODE_ICONS 一致性 ──────────────

describe("DAGEditor 类型系统一致性", () => {
  it("NODE_TYPES/NODE_COLORS/NODE_ICONS 应有相同的key集合", () => {
    const typesKeys = Object.keys(NODE_TYPES);
    const colorsKeys = Object.keys(NODE_COLORS);
    const iconsKeys = Object.keys(NODE_ICONS);

    expect(typesKeys).toEqual(colorsKeys);
    expect(typesKeys).toEqual(iconsKeys);
  });

  it("每种NODE_TYPE的值应等于其key(双向映射)", () => {
    for (const [key, value] of Object.entries(NODE_TYPES)) {
      expect(value).toBe(key);
    }
  });
});