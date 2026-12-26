// EconomyNode — 经济结算节点
// 金色 #faad14 | 图标: Coins
import { Coins } from "lucide-react";
import { type NodeProps } from "@xyflow/react";
import { NODE_COLORS } from "../types";
import type { DAGEditorNode } from "../types";
import BaseNode from "./BaseNode";
import styles from "../index.module.less";

export default function EconomyNode({ data, selected }: NodeProps<DAGEditorNode>) {
  return (
    <BaseNode
      data={data}
      selected={!!selected}
      color={NODE_COLORS.economy}
      icon={<Coins size={16} />}
      styleClass={styles.economyNode}
    />
  );
}