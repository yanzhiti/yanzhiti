// DAGEditor TDD 测试 — P0-可视化编排层
// 测试序列化/反序列化、类型系统、节点/边操作
import { describe, it, expect } from "vitest";
import {
  NODE_TYPES,
  NODE_COLORS,
  NODE_ICONS,
  serializeDAG,
  deserializeDAG,
  toBackendType,
  type DAGNodeType,
  type DAGEditorState,
  type DAGDefinition,
} from "./types";

// ── 1. 类型常量测试 ──────────────────────────────────────────

describe("DAGEditor 类型常量", () => {
  it("应有6种节点类型", () => {
    const types = Object.keys(NODE_TYPES);
    expect(types).toHaveLength(6);
    expect(types).toContain("decisionBus");
    expect(types).toContain("swarm");
    expect(types).toContain("economy");
    expect(types).toContain("dag");
    expect(types).toContain("evolution");
    expect(types).toContain("custom");
  });

  it("每种节点类型应有对应颜色", () => {
    for (const type of Object.keys(NODE_TYPES) as DAGNodeType[]) {
      expect(NODE_COLORS[type]).toBeDefined();
      expect(NODE_COLORS[type]).toMatch(/^#[0-9a-f]{6}$/i);
    }
  });

  it("每种节点类型应有对应图标", () => {
    for (const type of Object.keys(NODE_TYPES) as DAGNodeType[]) {
      expect(NODE_ICONS[type]).toBeDefined();
      expect(typeof NODE_ICONS[type]).toBe("string");
      expect(NODE_ICONS[type].length).toBeGreaterThan(0);
    }
  });

  it("decisionBus应为蓝色(#1677ff)", () => {
    expect(NODE_COLORS.decisionBus).toBe("#1677ff");
  });

  it("swarm应为绿色(#52c41a)", () => {
    expect(NODE_COLORS.swarm).toBe("#52c41a");
  });

  it("economy应为金色(#faad14)", () => {
    expect(NODE_COLORS.economy).toBe("#faad14");
  });
});

// ── 2. 序列化测试 ────────────────────────────────────────────

describe("serializeDAG", () => {
  const createState = (): DAGEditorState => ({
    dagId: "test-dag-001",
    dagName: "测试DAG",
    isDirty: false,
    isRunning: false,
    nodes: [
      {
        id: "node-1",
        type: "decisionBus",
        position: { x: 100, y: 100 },
        data: {
          id: "node-1",
          label: "主决策",
          node_type: "decision_bus",
          status: "idle",
          selected: false,
        },
      },
      {
        id: "node-2",
        type: "swarm",
        position: { x: 300, y: 100 },
        data: {
          id: "node-2",
          label: "共识层",
          node_type: "swarm",
          status: "idle",
          selected: false,
        },
      },
    ],
    edges: [
      {
        id: "edge-1",
        source: "node-1",
        target: "node-2",
        label: "决策→共识",
        data: {
          id: "edge-1",
          source: "node-1",
          target: "node-2",
          label: "决策→共识",
        },
      },
    ],
  });

  it("应正确序列化dag_id和name", () => {
    const state = createState();
    const dag = serializeDAG(state);
    expect(dag.dag_id).toBe("test-dag-001");
    expect(dag.name).toBe("测试DAG");
  });

  it("应正确序列化所有节点", () => {
    const state = createState();
    const dag = serializeDAG(state);
    expect(dag.nodes).toHaveLength(2);
    expect(dag.nodes[0].id).toBe("node-1");
    expect(dag.nodes[0].label).toBe("主决策");
    expect(dag.nodes[0].node_type).toBe("decision_bus");
    expect(dag.nodes[1].id).toBe("node-2");
    expect(dag.nodes[1].label).toBe("共识层");
    expect(dag.nodes[1].node_type).toBe("swarm");
  });

  it("应正确序列化所有边", () => {
    const state = createState();
    const dag = serializeDAG(state);
    expect(dag.edges).toHaveLength(1);
    expect(dag.edges[0].id).toBe("edge-1");
    expect(dag.edges[0].source).toBe("node-1");
    expect(dag.edges[0].target).toBe("node-2");
    expect(dag.edges[0].label).toBe("决策→共识");
  });

  it("序列化不应包含画布位置信息(position)", () => {
    const state = createState();
    const dag = serializeDAG(state);
    // DAGDefinition不应包含position — 位置是前端画布状态
    expect("position" in dag.nodes[0]).toBe(false);
  });

  it("序列化空DAG应返回空数组的节点和边", () => {
    const state: DAGEditorState = {
      dagId: "empty",
      dagName: "空DAG",
      isDirty: false,
      isRunning: false,
      nodes: [],
      edges: [],
    };
    const dag = serializeDAG(state);
    expect(dag.nodes).toHaveLength(0);
    expect(dag.edges).toHaveLength(0);
  });
});

// ── 3. 反序列化测试 ──────────────────────────────────────────

describe("deserializeDAG", () => {
  const createDAG = (): DAGDefinition => ({
    dag_id: "dag-002",
    name: "反序列化测试",
    nodes: [
      {
        id: "n1",
        label: "经济结算",
        node_type: "economy",
        status: "idle",
      },
      {
        id: "n2",
        label: "进化层",
        node_type: "evolution",
        status: "running",
      },
    ],
    edges: [
      {
        id: "e1",
        source: "n1",
        target: "n2",
        label: "结算→进化",
      },
    ],
  });

  it("应正确反序列化dagId和dagName", () => {
    const dag = createDAG();
    const state = deserializeDAG(dag);
    expect(state.dagId).toBe("dag-002");
    expect(state.dagName).toBe("反序列化测试");
  });

  it("应正确反序列化节点类型", () => {
    const dag = createDAG();
    const state = deserializeDAG(dag);
    expect(state.nodes).toHaveLength(2);
    expect(state.nodes[0].type).toBe("economy");
    expect(state.nodes[1].type).toBe("evolution");
  });

  it("反序列化后isDirty应为false, isRunning应为false", () => {
    const dag = createDAG();
    const state = deserializeDAG(dag);
    expect(state.isDirty).toBe(false);
    expect(state.isRunning).toBe(false);
  });

  it("反序列化节点应有默认position {x:0, y:0}", () => {
    const dag = createDAG();
    const state = deserializeDAG(dag);
    expect(state.nodes[0].position).toEqual({ x: 0, y: 0 });
    expect(state.nodes[1].position).toEqual({ x: 0, y: 0 });
  });

  it("反序列化节点selected应为false", () => {
    const dag = createDAG();
    const state = deserializeDAG(dag);
    expect(state.nodes[0].data.selected).toBe(false);
  });

  it("应正确反序列化边", () => {
    const dag = createDAG();
    const state = deserializeDAG(dag);
    expect(state.edges).toHaveLength(1);
    expect(state.edges[0].source).toBe("n1");
    expect(state.edges[0].target).toBe("n2");
    expect(state.edges[0].label).toBe("结算→进化");
  });
});

// ── 4. 往返一致性测试 ────────────────────────────────────────

describe("序列化→反序列化 往返一致性", () => {
  it("序列化后反序列化应保持dag_id和name一致", () => {
    const original: DAGEditorState = {
      dagId: "roundtrip-001",
      dagName: "往返测试",
      isDirty: true,
      isRunning: true,
      nodes: [
        {
          id: "rt-1",
          type: "decisionBus",
          position: { x: 50, y: 50 },
          data: {
            id: "rt-1",
            label: "决策",
            node_type: "decision_bus",
            status: "running",
            selected: true,
          },
        },
      ],
      edges: [],
    };

    const serialized = serializeDAG(original);
    const deserialized = deserializeDAG(serialized);

    expect(deserialized.dagId).toBe(original.dagId);
    expect(deserialized.dagName).toBe(original.dagName);
    expect(deserialized.nodes).toHaveLength(1);
    expect(deserialized.nodes[0].data.id).toBe("rt-1");
    expect(deserialized.nodes[0].data.label).toBe("决策");
    expect(deserialized.nodes[0].data.node_type).toBe("decision_bus");
  });

  it("反序列化→序列化 应保持节点和边数据一致", () => {
    const original: DAGDefinition = {
      dag_id: "rt-002",
      name: "反向往返",
      nodes: [
        { id: "a", label: "A", node_type: "swarm" },
        { id: "b", label: "B", node_type: "economy" },
      ],
      edges: [
        { id: "ab", source: "a", target: "b", label: "A→B" },
      ],
    };

    const deserialized = deserializeDAG(original);
    const reserialized = serializeDAG(deserialized);

    expect(reserialized.dag_id).toBe(original.dag_id);
    expect(reserialized.name).toBe(original.name);
    expect(reserialized.nodes).toHaveLength(2);
    expect(reserialized.edges).toHaveLength(1);
    expect(reserialized.nodes[0].id).toBe("a");
    expect(reserialized.nodes[1].id).toBe("b");
    expect(reserialized.edges[0].source).toBe("a");
    expect(reserialized.edges[0].target).toBe("b");
  });
});

// ── 5. 边界条件测试 ──────────────────────────────────────────

describe("DAGEditor 边界条件", () => {
  it("空DAGDefinition应反序列化为空节点和边", () => {
    const dag: DAGDefinition = {
      dag_id: "empty",
      name: "空",
      nodes: [],
      edges: [],
    };
    const state = deserializeDAG(dag);
    expect(state.nodes).toHaveLength(0);
    expect(state.edges).toHaveLength(0);
  });

  it("包含config和executor_type的节点应正确序列化", () => {
    const state: DAGEditorState = {
      dagId: "config-test",
      dagName: "配置测试",
      isDirty: false,
      isRunning: false,
      nodes: [
        {
          id: "cfg-1",
          type: "custom",
          position: { x: 0, y: 0 },
          data: {
            id: "cfg-1",
            label: "自定义节点",
            node_type: "custom",
            executor_type: "python",
            config: { timeout: 30, retries: 3 },
            status: "idle",
            selected: false,
          },
        },
      ],
      edges: [],
    };

    const dag = serializeDAG(state);
    expect(dag.nodes[0].executor_type).toBe("python");
    expect(dag.nodes[0].config).toEqual({ timeout: 30, retries: 3 });
  });

  it("包含condition的边应正确序列化", () => {
    const state: DAGEditorState = {
      dagId: "cond-test",
      dagName: "条件边测试",
      isDirty: false,
      isRunning: false,
      nodes: [],
      edges: [
        {
          id: "cond-e1",
          source: "n1",
          target: "n2",
          label: "条件分支",
          data: {
            id: "cond-e1",
            source: "n1",
            target: "n2",
            label: "条件分支",
            condition: "score > 0.8",
          },
        },
      ],
    };

    const dag = serializeDAG(state);
    expect(dag.edges[0].condition).toBe("score > 0.8");
  });

  it("所有6种节点类型都应能正确序列化和反序列化", () => {
    const allTypes: DAGNodeType[] = [
      "decisionBus", "swarm", "economy", "dag", "evolution", "custom",
    ];

    const state: DAGEditorState = {
      dagId: "all-types",
      dagName: "全类型测试",
      isDirty: false,
      isRunning: false,
      nodes: allTypes.map((t, i) => ({
        id: `node-${i}`,
        type: t,
        position: { x: i * 100, y: 0 },
        data: {
          id: `node-${i}`,
          label: `${t}节点`,
          node_type: toBackendType(t),
          status: "idle" as const,
          selected: false,
        },
      })),
      edges: [],
    };

    const dag = serializeDAG(state);
    const restored = deserializeDAG(dag);

    expect(restored.nodes).toHaveLength(6);
    for (let i = 0; i < 6; i++) {
      expect(restored.nodes[i].type).toBe(allTypes[i]);
      expect(restored.nodes[i].data.node_type).toBe(toBackendType(allTypes[i]));
    }
  });
});