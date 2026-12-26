// BaseNode — DAGEditor节点基础组件
// 提供通用的节点布局：图标 + 标签 + 状态指示器 + Handle
import type { ReactNode } from "react";
import { Handle, Position } from "@xyflow/react";
import type { DAGEditorNode } from "../types";
import styles from "../index.module.less";

export interface BaseNodeProps {
  data: DAGEditorNode["data"];
  selected: boolean;
  color: string;
  icon: ReactNode;
  styleClass: string;
}

export default function BaseNode({
  data,
  selected,
  color,
  icon,
  styleClass,
}: BaseNodeProps) {
  const statusMap: Record<string, { label: string; color: string }> = {
    idle: { label: "待命", color: "#8c8c8c" },
    running: { label: "运行中", color: "#1677ff" },
    completed: { label: "已完成", color: "#52c41a" },
    failed: { label: "失败", color: "#ff4d4f" },
  };

  const statusInfo = data.status ? statusMap[data.status] : null;

  return (
    <div
      className={`${styles.dagNode} ${styleClass} ${selected ? styles.dagNodeSelected : ""}`}
      style={{ "--node-color": color } as React.CSSProperties}
    >
      <Handle type="target" position={Position.Top} className={styles.handle} />
      <div className={styles.dagNodeHeader}>
        <span className={styles.dagNodeIcon}>{icon}</span>
        <span className={styles.dagNodeLabel}>{data.label}</span>
      </div>
      {statusInfo && (
        <div className={styles.dagNodeStatus} style={{ color: statusInfo.color }}>
          <span
            className={styles.statusDot}
            style={{ backgroundColor: statusInfo.color }}
          />
          {statusInfo.label}
        </div>
      )}
      <Handle type="source" position={Position.Bottom} className={styles.handle} />
    </div>
  );
}