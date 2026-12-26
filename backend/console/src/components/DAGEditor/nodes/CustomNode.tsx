// CustomNode — 自定义节点
// 灰色 #8c8c8c | 图标: Puzzle
import { Puzzle } from "lucide-react";  // lucide没有Puzzle,用Extension代替
import { type NodeProps } from "@xyflow/react";
import { NODE_COLORS } from "../types";
import type { DAGEditorNode } from "../types";
import BaseNode from "./BaseNode";
import styles from "../index.module.less";

export default function CustomNode({ data, selected }: NodeProps<DAGEditorNode>) {
  return (
    <BaseNode
      data={data}
      selected={!!selected}
      color={NODE_COLORS.custom}
      icon={<Puzzle size={16} />}
      styleClass={styles.customNode}
    />
  );
}