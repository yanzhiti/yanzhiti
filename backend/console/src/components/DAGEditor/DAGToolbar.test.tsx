// DAGToolbar TDD 测试 — P0b-可视化编排工具栏
// 测试工具栏按钮渲染、回调触发、状态控制
import { describe, it, expect } from "vitest";
import {
  TOOLBAR_ACTIONS,  canUndo,
  canRedo,
  canSave,
  getToolbarState,} from "./DAGToolbar";

describe("DAGToolbar 类型常量", () => {
  it("应有5种工具栏操作", () => {
    expect(TOOLBAR_ACTIONS).toHaveLength(5);
  });

  it("工具栏操作应包含save/undo/redo/autoLayout/delete", () => {
    const actionIds = TOOLBAR_ACTIONS.map((a) => a.id);
    expect(actionIds).toContain("save");
    expect(actionIds).toContain("undo");
    expect(actionIds).toContain("redo");
    expect(actionIds).toContain("autoLayout");
    expect(actionIds).toContain("delete");
  });

  it("每个操作应有id/label/icon", () => {
    for (const action of TOOLBAR_ACTIONS) {
      expect(action.id).toBeTruthy();
      expect(action.label).toBeTruthy();
      expect(action.icon).toBeTruthy();
    }
  });
});

describe("canUndo", () => {
  it("历史栈为空时应返回false", () => {
    expect(canUndo([])).toBe(false);
  });

  it("历史栈只有1个状态时应返回false(当前状态)", () => {
    expect(canUndo([{ nodes: [], edges: [] }])).toBe(false);
  });

  it("历史栈有2个状态时应返回true", () => {
    expect(canUndo([
      { nodes: [], edges: [] },
      { nodes: [{ id: "1" } as any], edges: [] },
    ])).toBe(true);
  });
});

describe("canRedo", () => {
  it("redoStack为空时应返回false", () => {
    expect(canRedo([])).toBe(false);
  });

  it("redoStack有状态时应返回true", () => {
    expect(canRedo([{ nodes: [], edges: [] }])).toBe(true);
  });
});

describe("canSave", () => {
  it("isDirty为false时应返回false", () => {
    expect(canSave(false, false)).toBe(false);
  });

  it("isDirty为true且非只读时应返回true", () => {
    expect(canSave(true, false)).toBe(true);
  });

  it("isDirty为true但只读时应返回false", () => {
    expect(canSave(true, true)).toBe(false);
  });
});

describe("getToolbarState", () => {
  it("应正确计算所有按钮的启用状态", () => {
    const history = [
      { nodes: [], edges: [] },
      { nodes: [{ id: "1" } as any], edges: [] },
    ];
    const redoStack = [{ nodes: [], edges: [] }];
    const state = getToolbarState({
      history,
      redoStack,
      isDirty: true,
      readOnly: false,
      hasSelectedNodes: true,
    });

    expect(state.save).toBe(true);
    expect(state.undo).toBe(true);
    expect(state.redo).toBe(true);
    expect(state.autoLayout).toBe(true);
    expect(state.delete).toBe(true);
  });

  it("只读模式下应禁用所有编辑操作", () => {
    const state = getToolbarState({
      history: [{ nodes: [], edges: [] }],
      redoStack: [],
      isDirty: false,
      readOnly: true,
      hasSelectedNodes: false,
    });

    expect(state.save).toBe(false);
    expect(state.undo).toBe(false);
    expect(state.redo).toBe(false);
    expect(state.autoLayout).toBe(false);
    expect(state.delete).toBe(false);
  });

  it("无选中节点时delete应禁用", () => {
    const state = getToolbarState({
      history: [{ nodes: [], edges: [] }],
      redoStack: [],
      isDirty: false,
      readOnly: false,
      hasSelectedNodes: false,
    });

    expect(state.delete).toBe(false);
  });
});