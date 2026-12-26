// layout.ts — DAG 自动布局（dagre 分层）
// 从 DAGEditor/index.tsx 的「简易拓扑排序」抽出为纯函数，便于单测与回归。
//
// 旧实现（index.tsx 内 handleAutoLayout）按 BFS 把节点推到「最早可达层」，
// 且不校验前驱是否全部布局完毕，因而存在**边倒流**缺陷：
//   例 A→X、B→X、A→C、C→B，X 会被放到第 1 层，而它的前驱 B 在第 2 层，
//   于是 B→X 这条边从下层指回上层。
// dagre 采用 longest-path 分层 + 破环 + 交叉最小化，天然满足「边只向下游」。
import dagre from "@dagrejs/dagre";
import type { DAGEditorNode, DAGEditorEdge } from "./types";

// ── 布局参数 ────────────────────────────────────────────────

export interface LayoutOptions {
  /** 布局方向：TB 自上而下 / LR 自左而右 */
  rankdir?: "TB" | "LR";
  /** 同层节点间距（px） */
  nodesep?: number;
  /** 层与层间距（px） */
  ranksep?: number;
  /** 节点尺寸缺省值：节点未测量时使用 */
  nodeWidth?: number;
  nodeHeight?: number;
}

export const DEFAULT_LAYOUT_OPTIONS: Required<LayoutOptions> = {
  rankdir: "TB",
  nodesep: 60,
  ranksep: 90,
  nodeWidth: 180,
  nodeHeight: 64,
};

export interface Size {
  width: number;
  height: number;
}

// ── 纯函数 ──────────────────────────────────────────────────

function firstFinite(...values: Array<number | undefined>): number | undefined {
  for (const v of values) {
    if (typeof v === "number" && Number.isFinite(v) && v > 0) return v;
  }
  return undefined;
}

/**
 * 读取节点尺寸，缺失或非法时回退。
 *
 * 注意：dagre 会把非有限尺寸当成有效输入继续计算，最终产出 NaN 坐标，
 * 而 `NaN <= NaN` 为 false，会让「倒流检测」假绿——因此这里必须强校验。
 */
export function nodeSize(node: DAGEditorNode, fallback: Size): Size {
  const measured = (node as { measured?: { width?: number; height?: number } })
    .measured;
  const { width: fallbackWidth, height: fallbackHeight } = fallback;
  return {
    width:
      firstFinite(
        measured?.width,
        (node as { width?: number }).width,
        fallbackWidth,
      ) ?? DEFAULT_LAYOUT_OPTIONS.nodeWidth,
    height:
      firstFinite(
        measured?.height,
        (node as { height?: number }).height,
        fallbackHeight,
      ) ?? DEFAULT_LAYOUT_OPTIONS.nodeHeight,
  };
}

/**
 * 用 dagre 计算分层坐标。
 *
 * 约定（与旧实现的重要差异）：
 * - **不修改入参**，返回新的 nodes 数组；
 * - 丢弃悬空边（source/target 不在节点集合里）与自环，避免 dagre 抛错；
 * - 有环图由 dagre 的破环算法处理，不会死循环；
 * - 空图安全返回空数组；
 * - 产出的坐标恒为有限数（尺寸非法时回退到缺省值）。
 *
 * @returns 赋予新 position 的节点数组（顺序与原数组一致）
 */
export function layoutDag(
  nodes: DAGEditorNode[],
  edges: DAGEditorEdge[],
  options: LayoutOptions = {},
): DAGEditorNode[] {
  if (nodes.length === 0) return [];

  const opts = { ...DEFAULT_LAYOUT_OPTIONS, ...options };
  const fallback: Size = {
    width: opts.nodeWidth,
    height: opts.nodeHeight,
  };

  const g = new dagre.graphlib.Graph();
  g.setGraph({
    rankdir: opts.rankdir,
    nodesep: opts.nodesep,
    ranksep: opts.ranksep,
  });
  g.setDefaultEdgeLabel(() => ({}));

  const ids = new Set(nodes.map((n) => n.id));
  const sizes = new Map<string, Size>();
  for (const node of nodes) {
    const size = nodeSize(node, fallback);
    sizes.set(node.id, size);
    g.setNode(node.id, { width: size.width, height: size.height });
  }

  for (const edge of edges) {
    // 悬空边与自环：dagre 对前者会抛 "node not found"，对后者无意义
    if (!ids.has(edge.source) || !ids.has(edge.target)) continue;
    if (edge.source === edge.target) continue;
    g.setEdge(edge.source, edge.target);
  }

  dagre.layout(g);

  return nodes.map((node) => {
    const laid = g.node(node.id);
    if (!laid || !Number.isFinite(laid.x) || !Number.isFinite(laid.y)) {
      return node;
    }
    const size = sizes.get(node.id) ?? fallback;
    // dagre 给的是中心点，React Flow 用的是左上角
    return {
      ...node,
      position: {
        x: Math.round(laid.x - size.width / 2),
        y: Math.round(laid.y - size.height / 2),
      },
    };
  });
}

/**
 * 校验布局结果是否仍有「边倒流」——即边的 target 排在 source 之前（按布局方向）。
 * 供测试与自检查用：返回倒流边的 id 列表，空数组表示布局正确。
 *
 * 坐标非有限数（NaN）时该边会被判为倒流并计入，避免 NaN 造成假绿。
 */
export function findBackwardEdges(
  nodes: DAGEditorNode[],
  edges: DAGEditorEdge[],
  rankdir: "TB" | "LR" = "TB",
): string[] {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const axis = rankdir === "TB" ? "y" : "x";
  const backward: string[] = [];
  for (const edge of edges) {
    const source = byId.get(edge.source);
    const target = byId.get(edge.target);
    if (!source || !target) continue;
    const sv = source.position[axis];
    const tv = target.position[axis];
    if (!Number.isFinite(sv) || !Number.isFinite(tv) || tv <= sv) {
      backward.push(edge.id);
    }
  }
  return backward;
}
