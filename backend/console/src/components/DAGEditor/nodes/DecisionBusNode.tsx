// DecisionBusNode — 决策总线节点
// 蓝色 #1677ff | 图标: Zap
import { Zap } from "lucide-react";
import { type NodeProps } from "@xyflow/react";
import { NODE_COLORS } from "../types";
import type { DAGEditorNode } from "../types";
import BaseNode from "./BaseNode";
import styles from "../index.module.less";

export default function DecisionBusNode({ data, selected }: NodeProps<DAGEditorNode>) {
  return (
    <BaseNode
      data={data}
      selected={!!selected}
      color={NODE_COLORS.decisionBus}
      icon={<Zap size={16} />}
      styleClass={styles.decisionBusNode}
    />
  );
}