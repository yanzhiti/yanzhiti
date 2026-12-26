// useDAGEditorApi — P0c-DAGEditor与DecisionBus API集成
// 提供DAG加载/保存/执行的纯函数和异步操作
import { getDAG, saveDAG, executeDAG } from "../../api/modules/decisionBus";
import {
  deserializeDAG,
  serializeDAG,
  type DAGDefinition,
  type DAGEditorState,
} from "./types";

// ── 类型定义 ──────────────────────────────────────────────────

export interface DAGLoadSuccess {
  success: true;
  dag: DAGDefinition;
  state: DAGEditorState;
}

export interface DAGLoadError {
  success: false;
  error: string;
}

export type DAGLoadResult = DAGLoadSuccess | DAGLoadError;

export interface DAGSaveSuccess {
  success: true;
  dag: DAGDefinition;
}

export interface DAGSaveError {
  success: false;
  error: string;
}

export type DAGSaveResult = DAGSaveSuccess | DAGSaveError;

export interface DAGExecuteSuccess {
  success: true;
  result: unknown;
}

export interface DAGExecuteError {
  success: false;
  error: string;
}

export type DAGExecuteResult = DAGExecuteSuccess | DAGExecuteError;

// ── 纯函数转换 ────────────────────────────────────────────────

/** 将后端DAGDefinition转换为DAGEditor内部状态 */
export function dagDefinitionToEditorState(dag: DAGDefinition): DAGEditorState {
  return deserializeDAG(dag);
}

/** 将DAGEditor内部状态转换为后端DAGDefinition */
export function editorStateToDagDefinition(state: DAGEditorState): DAGDefinition {
  return serializeDAG(state);
}

// ── 异步API操作 ───────────────────────────────────────────────

/** 从API加载DAG定义 */
export async function loadDAGFromApi(dagId: string): Promise<DAGLoadResult> {
  try {
    const dag = await getDAG(dagId);
    const state = dagDefinitionToEditorState(dag);
    return { success: true, dag, state };
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return { success: false, error: message };
  }
}

/** 保存DAG定义到API */
export async function saveDAGToApi(dag: DAGDefinition): Promise<DAGSaveResult> {
  try {
    const saved = await saveDAG(dag);
    return { success: true, dag: saved };
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return { success: false, error: message };
  }
}

/** 执行DAG */
export async function executeDAGOnApi(
  dagId: string,
  input?: Record<string, unknown>,
): Promise<DAGExecuteResult> {
  try {
    const result = await executeDAG(dagId, input);
    return { success: true, result };
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return { success: false, error: message };
  }
}