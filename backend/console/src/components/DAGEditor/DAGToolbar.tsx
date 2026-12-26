// DAGToolbar — P0b-可视化编排工具栏
// 保存/撤销/重做/自动布局/删除 按钮 + 状态控制逻辑
import { Save, Undo2, Redo2, LayoutGrid, Trash2 } from "lucide-react";
import type { DAGEditorNode, DAGEditorEdge } from "./types";
import styles from "./index.module.less";

// ── 工具栏操作定义 ──────────────────────────────────────────

export interface ToolbarAction {
  id: string;
  label: string;
  icon: string; // lucide图标名
}

export const TOOLBAR_ACTIONS: ToolbarAction[] = [
  { id: "save", label: "保存", icon: "Save" },
  { id: "undo", label: "撤销", icon: "Undo2" },
  { id: "redo", label: "重做", icon: "Redo2" },
  { id: "autoLayout", label: "自动布局", icon: "LayoutGrid" },
  { id: "delete", label: "删除", icon: "Trash2" },
];

// ── 工具栏状态计算(纯函数，可测试) ─────────────────────────

export interface ToolbarState {
  save: boolean;
  undo: boolean;
  redo: boolean;
  autoLayout: boolean;
  delete: boolean;
}

export interface ToolbarStateParams {
  history: Array<{ nodes: DAGEditorNode[]; edges: DAGEditorEdge[] }>;
  redoStack: Array<{ nodes: DAGEditorNode[]; edges: DAGEditorEdge[] }>;
  isDirty: boolean;
  readOnly: boolean;
  hasSelectedNodes: boolean;
}

/** 判断是否可以撤销 — 历史栈>1(至少1个可回退状态) */
export function canUndo(
  history: Array<{ nodes: DAGEditorNode[]; edges: DAGEditorEdge[] }>,
): boolean {
  return history.length > 1;
}

/** 判断是否可以重做 — redoStack非空 */
export function canRedo(
  redoStack: Array<{ nodes: DAGEditorNode[]; edges: DAGEditorEdge[] }>,
): boolean {
  return redoStack.length > 0;
}

/** 判断是否可以保存 — isDirty且非只读 */
export function canSave(isDirty: boolean, readOnly: boolean): boolean {
  return isDirty && !readOnly;
}

/** 计算工具栏所有按钮的启用状态 */
export function getToolbarState(params: ToolbarStateParams): ToolbarState {
  const { history, redoStack, isDirty, readOnly, hasSelectedNodes } = params;
  if (readOnly) {
    return { save: false, undo: false, redo: false, autoLayout: false, delete: false };
  }
  return {
    save: canSave(isDirty, readOnly),
    undo: canUndo(history),
    redo: canRedo(redoStack),
    autoLayout: true,
    delete: hasSelectedNodes,
  };
}

// ── 图标映射 ────────────────────────────────────────────────

const ICON_MAP: Record<string, typeof Save> = {
  Save, Undo2, Redo2, LayoutGrid, Trash2,
};

// ── 工具栏组件 ──────────────────────────────────────────────

export interface DAGToolbarProps {
  toolbarState: ToolbarState;
  onSave?: () => void;
  onUndo?: () => void;
  onRedo?: () => void;
  onAutoLayout?: () => void;
  onDelete?: () => void;
}

export function DAGToolbar({
  toolbarState, onSave, onUndo, onRedo, onAutoLayout, onDelete,
}: DAGToolbarProps) {
  const handlers: Record<string, (() => void) | undefined> = {
    save: onSave, undo: onUndo, redo: onRedo, autoLayout: onAutoLayout, delete: onDelete,
  };

  return (
    <div className={styles.toolbar}>
      {TOOLBAR_ACTIONS.map((action) => {
        const Icon = ICON_MAP[action.icon];
        const enabled = toolbarState[action.id as keyof ToolbarState];
        return (
          <button
            key={action.id}
            className={`${styles.toolbarBtn} ${!enabled ? styles.toolbarBtnDisabled : ""}`}
            disabled={!enabled}
            onClick={handlers[action.id]}
            title={action.label}
            type="button"
          >
            {Icon && <Icon size={16} />}
            <span>{action.label}</span>
          </button>
        );
      })}
    </div>
  );
}