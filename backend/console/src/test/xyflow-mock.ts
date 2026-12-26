// @xyflow/react mock — 避免jsdom环境下导入失败
// 仅提供类型占位，实际渲染测试需在E2E中完成
import { vi } from "vitest";

export const Position = {
  Left: "left",
  Top: "top",
  Right: "right",
  Bottom: "bottom",
} as const;

export const MarkerType = {
  Arrow: "arrow",
  ArrowClosed: "arrowclosed",
} as const;

// Node/Edge 类型占位 — 由TypeScript编译器在类型层面使用
export interface Node {
  id: string;
  position: { x: number; y: number };
  data: Record<string, unknown>;
  type?: string;
}

export interface Edge {
  id: string;
  source: string;
  target: string;
  label?: string;
  data?: Record<string, unknown>;
}

export function useNodesState() {
  return [[], vi.fn(), vi.fn()];
}

export function useEdgesState() {
  return [[], vi.fn(), vi.fn()];
}

export function useOnSelectionChange() {
  return undefined;
}

export const ReactFlow = () => null;