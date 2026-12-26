// DAGSubNode — 子DAG节点
// 紫色 #722ed1 | 图标: GitBranch
import { GitBranch } from "lucide-react";
import { type NodeProps } from "@xyflow/react";
import { NODE_COLORS } from "../types";
import type { DAGEditorNode } from "../types";
import BaseNode from "./BaseNode";
import styles from "../index.module.less";

export default function DAGSubNode({ data, selected }: NodeProps<DAGEditorNode>) {
  return (
    <BaseNode
      data={data}
      selected={!!selected}
      color={NODE_COLORS.dag}
      icon={<GitBranch size={16} />}
      styleClass={styles.dagSubNode}
    />
  );
}