// DAGEditor 类型定义 — P0-可视化编排层
// 将 DecisionBus 后端类型映射到 @xyflow/react 节点/边
// 自包含类型 — 不依赖API模块，避免测试环境副作用

import type { Edge, Node } from "@xyflow/react";

// ── 后端类型镜像（与 decisionBus.ts API类型保持同步） ──────────

/** DAG节点数据 — 对应后端 DAGNode */
export interface DAGNodeData {
  id: string;
  label: string;
  node_type: "decision_bus" | "swarm" | "economy" | "dag" | "evolution" | "custom";
  executor_type?: string;
  config?: Record<string, unknown>;

  status?: "idle" | "running" | "completed" | "failed";

  // React Flow v12 要求 Node data 满足 Record<string, unknown>；
  // interface 没有隐式索引签名，需显式声明。
  [key: string]: unknown;

}

/** DAG边数据 — 对应后端 DAG 依赖关系 */
export interface DAGEdgeData {
  id: string;
  source: string;
  target: string;
  label?: string;
  condition?: string;
  [key: string]: unknown;

}

/** DAG定义 — 对应后端 DAG 类 */
export interface DAGDefinition {
  dag_id: string;
  name: string;
  description?: string;
  nodes: DAGNodeData[];
  edges: DAGEdgeData[];
  metadata?: Record<string, unknown>;
  created_at?: string;
  updated_at?: string;
}

// ── DAGEditor 内部节点/边（React Flow v12 泛型） ───────────────

/** DAGEditor 节点 — React Flow v12 Node 泛型 + 业务数据（type 必填） */
export type DAGEditorNode = Node<
  DAGNodeData & {
    /** 节点在画布上的尺寸 */
    width?: number;
    height?: number;
    /** 是否选中 */
    selected?: boolean;
  },
  DAGNodeType
> & { type: DAGNodeType };

/** DAGEditor 边 — React Flow v12 Edge 泛型 + 业务数据 */
export type DAGEditorEdge = Edge<DAGEdgeData>;

// ── 节点类型常量 ──────────────────────────────────────────────

export const NODE_TYPES = {
  decisionBus: "decisionBus",
  swarm: "swarm",
  economy: "economy",
  dag: "dag",
  evolution: "evolution",
  custom: "custom",
} as const;

export type DAGNodeType = (typeof NODE_TYPES)[keyof typeof NODE_TYPES];

// ── 节点颜色主题 ──────────────────────────────────────────────

export const NODE_COLORS: Record<DAGNodeType, string> = {
  decisionBus: "#1677ff",   // 蓝 — 决策中心
  swarm: "#52c41a",         // 绿 — 共识集群
  economy: "#faad14",       // 金 — 经济结算
  dag: "#722ed1",           // 紫 — 子DAG
  evolution: "#eb2f96",     // 粉 — 进化层
  custom: "#8c8c8c",        // 灰 — 自定义
};

// ── 节点图标 ──────────────────────────────────────────────────

export const NODE_ICONS: Record<DAGNodeType, string> = {
  decisionBus: "Zap",
  swarm: "Network",
  economy: "Coins",
  dag: "GitBranch",
  evolution: "Dna",
  custom: "Puzzle",
};

// ── DAG 画布状态 ──────────────────────────────────────────────

/** DAG编辑器完整状态 */
export interface DAGEditorState {
  nodes: DAGEditorNode[];
  edges: DAGEditorEdge[];
  dagId: string;
  dagName: string;
  isDirty: boolean;
  isRunning: boolean;
}

// ── 后端↔前端节点类型映射 ────────────────────────────────────

/** 后端 snake_case → 前端 camelCase */
const BACKEND_TO_FRONTEND: Record<string, DAGNodeType> = {
  decision_bus: "decisionBus",
  swarm: "swarm",
  economy: "economy",
  dag: "dag",
  evolution: "evolution",
  custom: "custom",
};

/** 前端 camelCase → 后端 snake_case */
const FRONTEND_TO_BACKEND: Record<DAGNodeType, DAGNodeData["node_type"]> = {
  decisionBus: "decision_bus",
  swarm: "swarm",
  economy: "economy",
  dag: "dag",
  evolution: "evolution",
  custom: "custom",
};

/** 将后端 node_type 转换为前端 DAGNodeType，未知类型回退到 custom */
export function toFrontendType(backendType: string): DAGNodeType {
  return BACKEND_TO_FRONTEND[backendType] ?? "custom";
}

/** 将前端 DAGNodeType 转换为后端 node_type */
export function toBackendType(frontendType: DAGNodeType): DAGNodeData["node_type"] {
  return FRONTEND_TO_BACKEND[frontendType];
}

// ── 序列化/反序列化 ──────────────────────────────────────────

/** 将 DAGEditor 状态序列化为 DAGDefinition (可发送后端) */
export function serializeDAG(state: DAGEditorState): DAGDefinition {
  return {
    dag_id: state.dagId,
    name: state.dagName,
    nodes: state.nodes.map((n) => ({
      id: n.data.id,
      label: n.data.label,
      node_type: toBackendType(n.type),
      executor_type: n.data.executor_type,
      config: n.data.config,
      status: n.data.status,
    })),
    edges: state.edges.map((e) => ({
      id: e.data?.id ?? e.id,
      source: e.source,
      target: e.target,
      label: typeof e.label === "string" ? e.label : undefined,
      condition: e.data?.condition,
    })),
  };
}

/** 将 DAGDefinition 反序列化为 DAGEditor 状态 */
export function deserializeDAG(dag: DAGDefinition): DAGEditorState {
  return {
    dagId: dag.dag_id,
    dagName: dag.name,
    isDirty: false,
    isRunning: false,
    nodes: dag.nodes.map((n) => ({
      id: n.id,
      type: toFrontendType(n.node_type),
      position: { x: 0, y: 0 }, // 位置由布局算法或用户拖拽决定
      data: {
        ...n,
        selected: false,
      },
    })),
    edges: dag.edges.map((e) => ({
      id: e.id,
      source: e.source,
      target: e.target,
      label: e.label,
      data: e,
    })),
  };
}