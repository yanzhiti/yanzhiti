import React from "react";
import styles from "./ui.module.less";

export interface BadgeProps {
  count?: React.ReactNode;
  dot?: boolean;
  color?: string;
  overflowCount?: number;
  showZero?: boolean;
  status?: "success" | "processing" | "default" | "error" | "warning";
  text?: React.ReactNode;
  offset?: [number, number];
  children?: React.ReactNode;
  className?: string;
  style?: React.CSSProperties;
}

export const Badge: React.FC<BadgeProps> = ({
  count,
  dot = false,
  color,
  showZero = false,
  status,
  text,
  offset,
  children,
  className,
  style,
}) => {
  if (status) {
    return (
      <span className={[styles.badgeStatusWrap, className ?? ""].join(" ")} style={style}>
        <span
          className={styles.badgeStatusDot}
          style={{ background: color ?? statusColor(status) }}
        />
        {text != null && <span className={styles.badgeStatusText}>{text}</span>}
      </span>
    );
  }

  const hasCount = dot || (count !== undefined && (count !== 0 || showZero));
  const badgeStyle: React.CSSProperties = {
    ...(color ? { background: color } : {}),
    ...(offset ? { marginRight: -offset[0], marginTop: offset[1] } : {}),
    ...style,
  };

  return (
    <span className={[styles.badgeWrap, className ?? ""].join(" ")}>
      {children}
      {hasCount && (
        <span className={[styles.badge, dot ? styles.badgeDot : ""].join(" ")} style={badgeStyle}>
          {dot ? "" : count}
        </span>
      )}
    </span>
  );
};

function statusColor(status: string): string {
  switch (status) {
    case "success":
      return "#52c41a";
    case "processing":
      return "#0064fd";
    case "error":
      return "#ff4d4f";
    case "warning":
      return "#faad14";
    default:
      return "#d9d9d9";
  }
}

export type { BadgeProps as BadgePropsType };
