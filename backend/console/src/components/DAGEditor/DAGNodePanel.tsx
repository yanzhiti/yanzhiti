// DAGNodePanel — P0e-节点创建面板
// 左侧面板：6种节点类型拖拽到画布创建新节点
import { useCallback, type DragEvent } from "react";
import { Zap, Network, Coins, GitBranch, Dna, Puzzle } from "lucide-react";
import {
  NODE_COLORS,
  toBackendType,
  type DAGNodeType,
  type DAGEditorNode,
} from "./types";
import styles from "./index.module.less";

// ── 节点面板项定义 ──────────────────────────────────────────

export interface NodePaletteItem {
  type: DAGNodeType;
  label: string;
  color: string;
  icon: string;
}

/** 节点面板：6种可拖拽节点 */
export const NODE_PALETTE: NodePaletteItem[] = [
  { type: "decisionBus", label: "决策总线", color: NODE_COLORS.decisionBus, icon: "Zap" },
  { type: "swarm", label: "共识集群", color: NODE_COLORS.swarm, icon: "Network" },
  { type: "economy", label: "经济结算", color: NODE_COLORS.economy, icon: "Coins" },
  { type: "dag", label: "子DAG", color: NODE_COLORS.dag, icon: "GitBranch" },
  { type: "evolution", label: "进化层", color: NODE_COLORS.evolution, icon: "Dna" },
  { type: "custom", label: "自定义", color: NODE_COLORS.custom, icon: "Puzzle" },
];

// ── 拖拽数据 ────────────────────────────────────────────────

export interface DragNodeData {
  nodeType: DAGNodeType;
  position: { x: number; y: number };
}

/** 生成拖拽数据 */
export function getDragData(nodeType: DAGNodeType, x: number, y: number): DragNodeData {
  return { nodeType, position: { x, y } };
}

// ── 节点创建 ────────────────────────────────────────────────

/** 节点类型→中文标签映射 */
const NODE_LABELS: Record<DAGNodeType, string> = {
  decisionBus: "决策总线",
  swarm: "共识集群",
  economy: "经济结算",
  dag: "子DAG",
  evolution: "进化层",
  custom: "自定义",
};

/** 根据节点类型创建新的DAGEditorNode */
export function createNodeFromType(
  type: DAGNodeType,
  id: string,
  x: number,
  y: number,
): DAGEditorNode {
  return {
    id,
    type,
    position: { x, y },
    data: {
      id,
      label: NODE_LABELS[type],
      node_type: toBackendType(type),
      status: "idle",
      selected: false,
    },
  };
}

// ── 图标映射 ────────────────────────────────────────────────

const ICON_COMPONENTS: Record<string, typeof Zap> = {
  Zap, Network, Coins, GitBranch, Dna, Puzzle,
};

// ── DAGNodePanel 组件 ───────────────────────────────────────

export function DAGNodePanel() {
  const onDragStart = useCallback((event: DragEvent, nodeType: DAGNodeType) => {
    event.dataTransfer.setData("application/dag-node-type", nodeType);
    event.dataTransfer.effectAllowed = "move";
  }, []);

  return (
    <div className={styles.nodePanel}>
      <div className={styles.nodePanelTitle}>节点类型</div>
      {NODE_PALETTE.map((item) => {
        const IconComponent = ICON_COMPONENTS[item.icon];
        return (
          <div
            key={item.type}
            className={styles.nodePanelItem}
            draggable
            onDragStart={(e) => onDragStart(e, item.type)}
            style={{ borderLeftColor: item.color }}
          >
            <span className={styles.nodePanelIcon} style={{ color: item.color }}>
              {IconComponent && <IconComponent size={16} />}
            </span>
            <span className={styles.nodePanelLabel}>{item.label}</span>
          </div>
        );
      })}
    </div>
  );
}