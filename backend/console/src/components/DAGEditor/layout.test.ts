// layout.test.ts — DAG 自动布局纯函数单测
// 核心回归目标：旧 index.tsx 内 handleAutoLayout 的「BFS 最早可达层」算法
// 会把节点提前到前驱尚未布局的层，造成**边倒流**。这里用旧算法做对照，
// 证明缺陷真实存在，并断言 dagre 实现不再出现。
import { describe, it, expect } from "vitest";
import {
  layoutDag,
  findBackwardEdges,
  nodeSize,
  DEFAULT_LAYOUT_OPTIONS,
} from "./layout";
import type { DAGEditorNode, DAGEditorEdge } from "./types";

// ── 构造辅助 ────────────────────────────────────────────────

function mkNode(id: string, x = 0, y = 0): DAGEditorNode {
  return {
    id,
    type: "custom",
    position: { x, y },
    data: { id, label: id, node_type: "custom" },
  };
}

function mkEdge(source: string, target: string): DAGEditorEdge {
  return { id: `${source}->${target}`, source, target };
}

/** 旧实现（index.tsx handleAutoLayout 原逻辑）的层号计算，仅用于回归对照 */
function legacyLayerOf(
  nodes: DAGEditorNode[],
  edges: DAGEditorEdge[],
): Map<string, number> {
  const inDegree = new Map(nodes.map((n) => [n.id, 0]));
  for (const e of edges) {
    inDegree.set(e.target, (inDegree.get(e.target) ?? 0) + 1);
  }
  const layers: string[][] = [];
  const visited = new Set<string>();
  let queue = nodes.filter((n) => (inDegree.get(n.id) ?? 0) === 0).map((n) => n.id);
  while (queue.length > 0) {
    layers.push(queue);
    queue.forEach((id) => visited.add(id));
    const next: string[] = [];
    for (const id of queue) {
      for (const e of edges) {
        if (e.source === id && !visited.has(e.target)) next.push(e.target);
      }
    }
    queue = [...new Set(next)];
  }
  const remaining = nodes.filter((n) => !visited.has(n.id)).map((n) => n.id);
  if (remaining.length > 0) layers.push(remaining);

  const layerOf = new Map<string, number>();
  layers.forEach((l, i) => l.forEach((id) => layerOf.set(id, i)));
  return layerOf;
}

// ── 用例 ────────────────────────────────────────────────────

describe("layoutDag", () => {
  it("空图安全返回空数组", () => {
    expect(layoutDag([], [])).toEqual([]);
  });

  it("产出的坐标恒为有限数（NaN 会让倒流检测假绿）", () => {
    const nodes = [mkNode("A"), mkNode("B"), mkNode("C")];
    const edges = [mkEdge("A", "B"), mkEdge("B", "C")];
    const out = layoutDag(nodes, edges);
    for (const n of out) {
      expect(Number.isFinite(n.position.x)).toBe(true);
      expect(Number.isFinite(n.position.y)).toBe(true);
    }
  });

  it("单节点不报错且保留在结果中", () => {
    const out = layoutDag([mkNode("A")], []);
    expect(out).toHaveLength(1);
    expect(out[0].id).toBe("A");
  });

  it("线性链 A→B→C 沿 TB 方向逐层下移", () => {
    const nodes = [mkNode("A"), mkNode("B"), mkNode("C")];
    const edges = [mkEdge("A", "B"), mkEdge("B", "C")];
    const out = layoutDag(nodes, edges);
    const byId = new Map(out.map((n) => [n.id, n]));
    expect(byId.get("A")!.position.y).toBeLessThan(byId.get("B")!.position.y);
    expect(byId.get("B")!.position.y).toBeLessThan(byId.get("C")!.position.y);
  });

  it("LR 方向下沿 x 轴展开", () => {
    const nodes = [mkNode("A"), mkNode("B"), mkNode("C")];
    const edges = [mkEdge("A", "B"), mkEdge("B", "C")];
    const out = layoutDag(nodes, edges, { rankdir: "LR" });
    const byId = new Map(out.map((n) => [n.id, n]));
    expect(byId.get("A")!.position.x).toBeLessThan(byId.get("B")!.position.x);
    expect(byId.get("B")!.position.x).toBeLessThan(byId.get("C")!.position.x);
  });

  it("回归：长路径菱形不产生边倒流（旧算法在此倒流）", () => {
    // 拓扑：A→X、A→C、C→B、B→X
    //   X 有两个前驱：A（第 0 层）与 B（第 2 层），正确层号应为 X 在 B 之后。
    const nodes = [mkNode("A"), mkNode("B"), mkNode("C"), mkNode("X")];
    const edges = [
      mkEdge("A", "X"),
      mkEdge("A", "C"),
      mkEdge("C", "B"),
      mkEdge("B", "X"),
    ];

    // 对照：旧算法确实把 X 放到了 B 之前（证明缺陷存在）
    const legacy = legacyLayerOf(nodes, edges);
    expect(legacy.get("X")!).toBeLessThan(legacy.get("B")!);

    // 新算法：所有边都指向下游
    const out = layoutDag(nodes, edges);
    expect(findBackwardEdges(out, edges, "TB")).toEqual([]);
  });

  it("回归：复杂图无倒流边", () => {
    const nodes = ["A", "B", "C", "D", "E", "F"].map((id) => mkNode(id));
    const edges = [
      mkEdge("A", "C"),
      mkEdge("A", "D"),
      mkEdge("B", "D"),
      mkEdge("C", "E"),
      mkEdge("D", "F"),
      mkEdge("E", "F"),
      mkEdge("B", "F"),
    ];
    // 倒流检测必须按各自布局方向的轴来判：TB 看 y，LR 看 x
    const outTB = layoutDag(nodes, edges, { rankdir: "TB" });
    expect(findBackwardEdges(outTB, edges, "TB")).toEqual([]);
    const outLR = layoutDag(nodes, edges, { rankdir: "LR" });
    expect(findBackwardEdges(outLR, edges, "LR")).toEqual([]);
  });

  it("悬空边不会抛错（source/target 不在节点集合）", () => {
    const nodes = [mkNode("A"), mkNode("B")];
    const edges = [mkEdge("A", "B"), mkEdge("B", "GHOST"), mkEdge("GHOST", "A")];
    expect(() => layoutDag(nodes, edges)).not.toThrow();
    expect(layoutDag(nodes, edges)).toHaveLength(2);
  });

  it("自环不会抛错", () => {
    const nodes = [mkNode("A"), mkNode("B")];
    const edges = [mkEdge("A", "A"), mkEdge("A", "B")];
    expect(() => layoutDag(nodes, edges)).not.toThrow();
  });

  it("有环图不死循环且节点不丢失", () => {
    const nodes = [mkNode("A"), mkNode("B"), mkNode("C")];
    const edges = [mkEdge("A", "B"), mkEdge("B", "C"), mkEdge("C", "A")];
    const out = layoutDag(nodes, edges);
    expect(out).toHaveLength(3);
    expect(new Set(out.map((n) => n.id))).toEqual(new Set(["A", "B", "C"]));
  });

  it("孤立节点被保留（无边的节点）", () => {
    const nodes = [mkNode("A"), mkNode("B"), mkNode("LONELY")];
    const edges = [mkEdge("A", "B")];
    const out = layoutDag(nodes, edges);
    expect(out.map((n) => n.id)).toContain("LONELY");
    expect(out.find((n) => n.id === "LONELY")!.position).toBeDefined();
  });

  it("不修改入参（返回新数组与新 position）", () => {
    const nodes = [mkNode("A", 11, 22), mkNode("B", 33, 44)];
    const edges = [mkEdge("A", "B")];
    const snapshot = JSON.parse(JSON.stringify(nodes));
    layoutDag(nodes, edges);
    expect(nodes).toEqual(snapshot);
  });

  it("同层节点不会重叠（至少间隔一个节点宽度）", () => {
    const nodes = [mkNode("A"), mkNode("B"), mkNode("C")];
    // 三个互不相连的节点会被分到同一层
    const out = layoutDag(nodes, []);
    const xs = out.map((n) => n.position.x).sort((a, b) => a - b);
    for (let i = 1; i < xs.length; i += 1) {
      expect(xs[i] - xs[i - 1]).toBeGreaterThanOrEqual(
        DEFAULT_LAYOUT_OPTIONS.nodeWidth,
      );
    }
  });
});

describe("nodeSize", () => {
  it("优先使用 measured 尺寸", () => {
    const n = { ...mkNode("A"), measured: { width: 300, height: 120 } };
    expect(nodeSize(n, { width: 180, height: 64 })).toEqual({
      width: 300,
      height: 120,
    });
  });

  it("回退到节点自带 width/height", () => {
    const n = { ...mkNode("A"), width: 200, height: 80 };
    expect(nodeSize(n, { width: 180, height: 64 })).toEqual({
      width: 200,
      height: 80,
    });
  });

  it("都缺失时使用缺省值", () => {
    expect(nodeSize(mkNode("A"), { width: 180, height: 64 })).toEqual({
      width: 180,
      height: 64,
    });
  });
});

describe("findBackwardEdges", () => {
  it("识别反向边", () => {
    const nodes = [
      mkNode("A", 0, 100), // A 在下
      mkNode("B", 0, 0), // B 在上
    ];
    const edges = [mkEdge("A", "B")]; // A→B 但从下往上 → 倒流
    expect(findBackwardEdges(nodes, edges, "TB")).toEqual(["A->B"]);
  });

  it("忽略悬空边", () => {
    const nodes = [mkNode("A", 0, 0)];
    const edges = [mkEdge("A", "GHOST")];
    expect(findBackwardEdges(nodes, edges, "TB")).toEqual([]);
  });
});
