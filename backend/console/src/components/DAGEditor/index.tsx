// DAGEditor — P0-可视化编排层
// DecisionBus DAG可视化编辑器组件
// 基于 @xyflow/react (React Flow) 实现
import { useCallback, useMemo, useRef, useState, type DragEvent } from "react";
import {
  ReactFlow,
  Background,
  Controls,
  MiniMap,
  useNodesState,
  useEdgesState,
  addEdge,
  type Connection,
  type NodeTypes,
  type OnNodesChange,
  type OnEdgesChange,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import {
  NODE_TYPES,
  NODE_COLORS,
  serializeDAG,
  deserializeDAG,
  type DAGEditorState,
  type DAGEditorNode,
  type DAGEditorEdge,
  type DAGNodeType,
  type DAGDefinition,
} from "./types";
import DecisionBusNode from "./nodes/DecisionBusNode";
import SwarmNode from "./nodes/SwarmNode";
import EconomyNode from "./nodes/EconomyNode";
import DAGSubNode from "./nodes/DAGSubNode";
import EvolutionNode from "./nodes/EvolutionNode";
import CustomNode from "./nodes/CustomNode";
import { DAGToolbar, getToolbarState } from "./DAGToolbar";
import { DAGNodePanel, createNodeFromType } from "./DAGNodePanel";
import { layoutDag } from "./layout";
import styles from "./index.module.less";

// ── 节点类型注册 ─────────────────────────────────────────────

const nodeTypes: NodeTypes = {
  decisionBus: DecisionBusNode,
  swarm: SwarmNode,
  economy: EconomyNode,
  dag: DAGSubNode,
  evolution: EvolutionNode,
  custom: CustomNode,
};

// ── Props ────────────────────────────────────────────────────

export interface DAGEditorProps {
  /** 初始DAG定义(从后端加载) */
  initialDAG?: DAGDefinition;
  /** DAG变更回调 */
  onChange?: (state: DAGEditorState) => void;
  /** DAG保存回调(序列化后的DAGDefinition) */
  onSave?: (dag: DAGDefinition) => void;
  /** 是否只读模式 */
  readOnly?: boolean;
  /** 画布类名 */
  className?: string;
}

// ── DAGEditor 组件 ───────────────────────────────────────────

export default function DAGEditor({
  initialDAG,
  onChange,
  onSave,
  readOnly = false,
  className,
}: DAGEditorProps) {
  // ── 初始化节点/边 ────────────────────────────────────────
  const initialState = useMemo<DAGEditorState>(() => {
    if (initialDAG) {
      return deserializeDAG(initialDAG);
    }
    return {
      dagId: "",
      dagName: "",
      isDirty: false,
      isRunning: false,
      nodes: [],
      edges: [],
    };
  }, [initialDAG]);

  const [nodes, setNodes, onNodesChange] = useNodesState<DAGEditorNode>(
    initialState.nodes,
  );
  const [edges, setEdges, onEdgesChange] = useEdgesState<DAGEditorEdge>(
    initialState.edges,
  );

  // ── 拖拽引用 ──────────────────────────────────────────────
  const reactFlowWrapper = useRef<HTMLDivElement>(null);

  // ── 撤销/重做历史 ──────────────────────────────────────────
  const [history, setHistory] = useState<Array<{ nodes: DAGEditorNode[]; edges: DAGEditorEdge[] }>>([
    { nodes: initialState.nodes, edges: initialState.edges },
  ]);
  const [redoStack, setRedoStack] = useState<Array<{ nodes: DAGEditorNode[]; edges: DAGEditorEdge[] }>>([]);
  const [isDirty, setIsDirty] = useState(false);

  const pushHistory = useCallback((newNodes: DAGEditorNode[], newEdges: DAGEditorEdge[]) => {
    setHistory((prev) => [...prev, { nodes: newNodes, edges: newEdges }]);
    setRedoStack([]); // 新操作清空redo栈
    setIsDirty(true);
  }, []);

  // ── 连接边 ────────────────────────────────────────────────
  const onConnect = useCallback(
    (connection: Connection) => {
      if (readOnly) return;
      setEdges((eds) => {
        const newEdges = addEdge<DAGEditorEdge>(connection, eds);
        pushHistory(nodes, newEdges);
        return newEdges;
      });
    },
    [readOnly, setEdges, nodes, pushHistory],
  );

  // ── 节点/边变更通知 ───────────────────────────────────────
  const handleNodesChange: OnNodesChange<DAGEditorNode> = useCallback(
    (changes) => {
      onNodesChange(changes);
      onChange?.({
        dagId: initialState.dagId,
        dagName: initialState.dagName,
        isDirty: true,
        isRunning: initialState.isRunning,
        nodes,
        edges,
      });
    },
    [onNodesChange, onChange, initialState, nodes, edges],
  );

  const handleEdgesChange: OnEdgesChange<DAGEditorEdge> = useCallback(
    (changes) => {
      onEdgesChange(changes);
      onChange?.({
        dagId: initialState.dagId,
        dagName: initialState.dagName,
        isDirty: true,
        isRunning: initialState.isRunning,
        nodes,
        edges,
      });
    },
    [onEdgesChange, onChange, initialState, nodes, edges],
  );

  // ── 保存 ──────────────────────────────────────────────────
  const handleSave = useCallback(() => {
    const state: DAGEditorState = {
      dagId: initialState.dagId,
      dagName: initialState.dagName,
      isDirty: false,
      isRunning: initialState.isRunning,
      nodes,
      edges,
    };
    setIsDirty(false);
    onSave?.(serializeDAG(state));
  }, [initialState, nodes, edges, onSave]);

  // ── 撤销 ──────────────────────────────────────────────────
  const handleUndo = useCallback(() => {
    if (history.length <= 1) return;
    const prev = history[history.length - 2];
    const current = history[history.length - 1];
    setHistory((h) => h.slice(0, -1));
    setRedoStack((r) => [...r, current]);
    setNodes(prev.nodes);
    setEdges(prev.edges);
    setIsDirty(true);
  }, [history, setNodes, setEdges]);

  // ── 重做 ──────────────────────────────────────────────────
  const handleRedo = useCallback(() => {
    if (redoStack.length === 0) return;
    const next = redoStack[redoStack.length - 1];
    setRedoStack((r) => r.slice(0, -1));
    setHistory((h) => [...h, { nodes, edges }]);
    setNodes(next.nodes);
    setEdges(next.edges);
    setIsDirty(true);
  }, [redoStack, nodes, edges, setNodes, setEdges]);

  // ── 删除选中节点 ──────────────────────────────────────────
  const handleDelete = useCallback(() => {
    const selectedIds = new Set(nodes.filter((n) => n.selected).map((n) => n.id));
    if (selectedIds.size === 0) return;
    const newNodes = nodes.filter((n) => !selectedIds.has(n.id));
    const newEdges = edges.filter((e) => !selectedIds.has(e.source) && !selectedIds.has(e.target));
    setNodes(newNodes);
    setEdges(newEdges);
    pushHistory(newNodes, newEdges);
  }, [nodes, edges, setNodes, setEdges, pushHistory]);

  // ── 自动布局(dagre 分层) ──────────────────────────────────
  // 旧实现为手写 BFS 分层：把节点推到「最早可达层」且不校验前驱是否布局完毕，
  // 会造成边倒流（子节点排在父节点之前）。改由 ./layout.ts 的 dagre 实现
  // （longest-path 分层 + 破环 + 交叉最小化），并可在 layout.test.ts 回归验证。
  const handleAutoLayout = useCallback(() => {
    const newNodes = layoutDag(nodes, edges);
    setNodes(newNodes);
    pushHistory(newNodes, edges);
  }, [nodes, edges, setNodes, pushHistory]);

  // ── 拖拽创建节点 ──────────────────────────────────────────
  const onDragOver = useCallback((event: DragEvent) => {
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
  }, []);

  const onDrop = useCallback(
    (event: DragEvent) => {
      event.preventDefault();
      const nodeType = event.dataTransfer.getData("application/dag-node-type") as DAGNodeType;
      if (!nodeType || !NODE_TYPES[nodeType as keyof typeof NODE_TYPES]) return;

      // 获取画布偏移量计算放置位置
      const bounds = reactFlowWrapper.current?.getBoundingClientRect();
      if (!bounds) return;
      const x = event.clientX - bounds.left - 100;
      const y = event.clientY - bounds.top - 50;

      const newNode = createNodeFromType(nodeType, `node-${Date.now()}`, x, y);
      setNodes((nds) => [...nds, newNode]);
      pushHistory([...nodes, newNode], edges);
    },
    [setNodes, nodes, edges, pushHistory],
  );

  // ── MiniMap 节点颜色 ─────────────────────────────────────
  const nodeColor = useCallback((node: DAGEditorNode) => {
    return NODE_COLORS[node.type as DAGNodeType] ?? "#8c8c8c";
  }, []);

  // ── 工具栏状态 ────────────────────────────────────────────
  const toolbarState = getToolbarState({
    history,
    redoStack,
    isDirty,
    readOnly,
    hasSelectedNodes: nodes.some((n) => n.selected),
  });

  return (
    <div
      className={`${styles.dagEditor} ${className ?? ""}`}
      ref={reactFlowWrapper}
    >
      {!readOnly && (
        <DAGToolbar
          toolbarState={toolbarState}
          onSave={handleSave}
          onUndo={handleUndo}
          onRedo={handleRedo}
          onAutoLayout={handleAutoLayout}
          onDelete={handleDelete}
        />
      )}
      {!readOnly && <DAGNodePanel />}
      <ReactFlow
        nodes={nodes}
        edges={edges}
        onNodesChange={handleNodesChange}
        onEdgesChange={handleEdgesChange}
        onConnect={onConnect}
        onDragOver={onDragOver}
        onDrop={onDrop}
        nodeTypes={nodeTypes}
        fitView
        proOptions={{ hideAttribution: true }}
      >
        <Background />
        <Controls />
        <MiniMap nodeColor={nodeColor} />
      </ReactFlow>
    </div>
  );
}

// ── 导出类型和工具函数 ───────────────────────────────────────
export {
  NODE_TYPES,
  NODE_COLORS,
  NODE_ICONS,
  serializeDAG,
  deserializeDAG,
} from "./types";
export type {
  DAGNodeType,
  DAGEditorState,
  DAGEditorNode,
  DAGEditorEdge,
  DAGNodeData,
  DAGEdgeData,
  DAGDefinition,
} from "./types";
export { DAGToolbar, getToolbarState, TOOLBAR_ACTIONS } from "./DAGToolbar";
export type { ToolbarState, ToolbarAction, DAGToolbarProps } from "./DAGToolbar";
export { DAGNodePanel, NODE_PALETTE, createNodeFromType, getDragData } from "./DAGNodePanel";
export type { NodePaletteItem, DragNodeData } from "./DAGNodePanel";
export {
  loadDAGFromApi,
  saveDAGToApi,
  executeDAGOnApi,
  dagDefinitionToEditorState,
  editorStateToDagDefinition,
} from "./useDAGEditorApi";
export type {
  DAGLoadResult,
  DAGSaveResult,
  DAGExecuteResult,
} from "./useDAGEditorApi";