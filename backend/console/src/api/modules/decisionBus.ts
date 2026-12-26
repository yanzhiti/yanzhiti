// DecisionBus 可视化编排 API 类型定义
// 对应后端 src/yanzhiti/agents/decision_bus/ 模块
// P0-可视化编排层: 前端DAG编辑器与DecisionBus后端集成

import { request } from "../request";

// ── DAG 节点类型 ──────────────────────────────────────────────

/** DAG节点数据 — 对应后端 DAGNode */
export interface DAGNodeData {
  id: string;
  label: string;
  node_type: "decision_bus" | "swarm" | "economy" | "dag" | "evolution" | "custom";
  executor_type?: string;
  config?: Record<string, unknown>;
  status?: "idle" | "running" | "completed" | "failed";
  /** React Flow v12 要求 Node data 满足 Record<string, unknown> */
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

// ── DecisionBus 类型 ──────────────────────────────────────────

/** Bidder信息 — 对应后端 Bidder */
export interface BidderInfo {
  bidder_id: string;
  bid: number;
  bidder_type: string;
  confidence?: number;
  result?: Record<string, unknown>;
}

/** DecisionBus决策结果 — 对应后端 bus.decide() 返回值 */
export interface DecisionResult {
  winner_id: string;
  result: Record<string, unknown>;
  bidders: BidderInfo[];
  latency_ms?: number;
  timestamp?: string;
}

// ── Swarm 类型 ────────────────────────────────────────────────

/** Swarm节点信息 — 对应后端 SwarmNode */
export interface SwarmNodeInfo {
  node_id: string;
  value: unknown;
  weight?: number;
  is_byzantine?: boolean;
}

/** Swarm共识结果 — 对应后端 SwarmDecision */
export interface SwarmDecisionResult {
  accepted: boolean;
  final_value: unknown;
  drift_nodes: string[];
  digest?: string;
  latency_ms?: number;
}

// ── Economy 类型 ──────────────────────────────────────────────

/** 经济状态 — 对应后端 EconomyState */
export interface EconomyStateInfo {
  bidder_id: string;
  balance: number;
  total_earned: number;
  total_spent: number;
  success_count: number;
  failure_count: number;
}

// ── RSI Fortress 类型 ─────────────────────────────────────────

/** RSI安全状态 — 对应后端 RSIFortress */
export interface RSIFortressStatus {
  safe_to_evolve: boolean;
  max_files: number;
  consecutive_failures: number;
  violations: number;
  safety_belt?: Record<string, unknown>;
}

// ── API 端点 ──────────────────────────────────────────────────

/** 获取所有DAG定义 */
export async function listDAGs(): Promise<{ dags: DAGDefinition[] }> {
  return request("/decision-bus/dags");
}

/** 获取单个DAG定义 */
export async function getDAG(dagId: string): Promise<DAGDefinition> {
  return request(`/decision-bus/dags/${encodeURIComponent(dagId)}`);
}

/** 创建/保存DAG定义 */
export async function saveDAG(dag: DAGDefinition): Promise<DAGDefinition> {
  return request("/decision-bus/dags", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(dag),
  });
}

/** 删除DAG定义 */
export async function deleteDAG(dagId: string): Promise<void> {
  return request(`/decision-bus/dags/${encodeURIComponent(dagId)}`, { method: "DELETE" });
}

/** 执行DAG */
export async function executeDAG(
  dagId: string,
  input?: Record<string, unknown>,
): Promise<DecisionResult> {
  return request(`/decision-bus/dags/${encodeURIComponent(dagId)}/execute`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ input }),
  });
}

/** 获取DecisionBus状态 */
export async function getBusStatus(): Promise<{
  running: boolean;
  active_bidders: number;
  total_decisions: number;
}> {
  return request("/decision-bus/status");
}

/** 获取Economy状态 */
export async function getEconomyState(): Promise<{
  bidders: EconomyStateInfo[];
  total_balance: number;
}> {
  return request("/decision-bus/economy");
}

/** 获取RSI Fortress状态 */
export async function getRSIFortressStatus(): Promise<RSIFortressStatus> {
  return request("/decision-bus/rsi-fortress");
}