// EvolutionNode — 进化层节点
// 粉色 #eb2f96 | 图标: Dna
import { Dna } from "lucide-react";
import { type NodeProps } from "@xyflow/react";
import { NODE_COLORS } from "../types";
import type { DAGEditorNode } from "../types";
import BaseNode from "./BaseNode";
import styles from "../index.module.less";

export default function EvolutionNode({ data, selected }: NodeProps<DAGEditorNode>) {
  return (
    <BaseNode
      data={data}
      selected={!!selected}
      color={NODE_COLORS.evolution}
      icon={<Dna size={16} />}
      styleClass={styles.evolutionNode}
    />
  );
}