// SwarmNode — 共识集群节点
// 绿色 #52c41a | 图标: Network
import { Network } from "lucide-react";
import { type NodeProps } from "@xyflow/react";
import { NODE_COLORS } from "../types";
import type { DAGEditorNode } from "../types";
import BaseNode from "./BaseNode";
import styles from "../index.module.less";

export default function SwarmNode({ data, selected }: NodeProps<DAGEditorNode>) {
  return (
    <BaseNode
      data={data}
      selected={!!selected}
      color={NODE_COLORS.swarm}
      icon={<Network size={16} />}
      styleClass={styles.swarmNode}
    />
  );
}