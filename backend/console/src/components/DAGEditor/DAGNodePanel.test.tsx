// DAGNodePanel TDD 测试 — P0e-节点创建面板
// 测试面板节点类型列表、拖拽数据生成
import { describe, it, expect } from "vitest";
import {
  NODE_PALETTE,
  getDragData,
  createNodeFromType,} from "./DAGNodePanel";
import { NODE_TYPES, NODE_COLORS, type DAGNodeType } from "./types";

describe("NODE_PALETTE", () => {
  it("应有6种节点类型", () => {
    expect(NODE_PALETTE).toHaveLength(6);
  });

  it("每种节点应有type/label/color/icon", () => {
    for (const item of NODE_PALETTE) {
      expect(item.type).toBeTruthy();
      expect(item.label).toBeTruthy();
      expect(item.color).toBeTruthy();
      expect(item.icon).toBeTruthy();
    }
  });

  it("节点类型应与NODE_TYPES一致", () => {
    const paletteTypes = NODE_PALETTE.map((item) => item.type);
    const expectedTypes = Object.values(NODE_TYPES);
    expect(paletteTypes.sort()).toEqual(expectedTypes.sort());
  });

  it("颜色应与NODE_COLORS一致", () => {
    for (const item of NODE_PALETTE) {
      expect(item.color).toBe(NODE_COLORS[item.type as keyof typeof NODE_COLORS]);
    }
  });
});

describe("getDragData", () => {
  it("应返回正确的拖拽数据结构", () => {
    const data = getDragData("decisionBus", 100, 200);
    expect(data).toEqual({
      nodeType: "decisionBus",
      position: { x: 100, y: 200 },
    });
  });

  it("不同类型应返回不同nodeType", () => {
    const data1 = getDragData("swarm", 0, 0);
    const data2 = getDragData("economy", 0, 0);
    expect(data1.nodeType).toBe("swarm");
    expect(data2.nodeType).toBe("economy");
  });
});

describe("createNodeFromType", () => {
  it("应创建带默认数据的节点", () => {
    const node = createNodeFromType("decisionBus", "test-id", 50, 100);
    expect(node.id).toBe("test-id");
    expect(node.type).toBe("decisionBus");
    expect(node.position).toEqual({ x: 50, y: 100 });
    expect(node.data.label).toBe("决策总线");
    expect(node.data.node_type).toBe("decision_bus");
    expect(node.data.status).toBe("idle");
  });

  it("每种类型应有正确的中文标签", () => {
    const labelMap: Record<string, string> = {
      decisionBus: "决策总线",
      swarm: "共识集群",
      economy: "经济结算",
      dag: "子DAG",
      evolution: "进化层",
      custom: "自定义",
    };
    for (const [type, label] of Object.entries(labelMap)) {
      const node = createNodeFromType(type as DAGNodeType, `id-${type}`, 0, 0);
      expect(node.data.label).toBe(label);
    }
  });

  it("应使用toBackendType转换node_type", () => {
    const node = createNodeFromType("decisionBus", "id", 0, 0);
    expect(node.data.node_type).toBe("decision_bus");
    expect(node.data.node_type).not.toBe("decisionBus");
  });

  it("custom类型应正确转换", () => {
    const node = createNodeFromType("custom", "id", 0, 0);
    expect(node.data.node_type).toBe("custom");
  });
});