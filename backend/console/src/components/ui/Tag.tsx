import React from "react";
import styles from "./ui.module.less";

export type TagColor =
  | "red"
  | "blue"
  | "green"
  | "gold"
  | "orange"
  | "purple"
  | "cyan"
  | "success"
  | "processing"
  | "error"
  | "warning"
  | "default";

export interface TagProps {
  color?: TagColor | string;
  closable?: boolean;
  onClose?: (e: React.MouseEvent<HTMLElement>) => void;
  icon?: React.ReactNode;
  bordered?: boolean;
  visible?: boolean;
  onClick?: React.MouseEventHandler;
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}

// 语义色 → CSS 类映射
const STATUS_COLOR_MAP: Record<string, string> = {
  success: styles.tagSuccess,
  processing: styles.tagProcessing,
  error: styles.tagError,
  warning: styles.tagWarning,
  default: styles.tagDefault,
};

const PALETTE_COLOR_MAP: Record<string, string> = {
  red: styles.tagRed,
  blue: styles.tagBlue,
  green: styles.tagGreen,
  gold: styles.tagGold,
  orange: styles.tagOrange,
  purple: styles.tagPurple,
  cyan: styles.tagCyan,
};

export const Tag: React.FC<TagProps> = ({
  color = "default",
  closable = false,
  onClose,
  icon,
  bordered = true,
  visible = true,
  className,
  style,
  children,
}) => {
  if (!visible) return null;

  const colorClass =
    STATUS_COLOR_MAP[color] ?? PALETTE_COLOR_MAP[color] ?? "";

  // 自定义颜色（如 #f50 或 rgb）作为内联样式
  const isCustomColor = !colorClass && color !== "default";
  const inlineStyle: React.CSSProperties = isCustomColor
    ? { background: color, color: "#fff", borderColor: color }
    : {};

  const classes = [
    styles.tag,
    colorClass,
    bordered ? "" : styles.tagBorderless,
    className ?? "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <span className={classes} style={{ ...inlineStyle, ...style }}>
      {icon && <span className={styles.tagIcon}>{icon}</span>}
      <span className={styles.tagText}>{children}</span>
      {closable && (
        <span
          className={styles.tagClose}
          onClick={(e: any) => {
            e.stopPropagation();
            onClose?.(e);
          }}
          role="button"
          aria-label="close"
        >
          ×
        </span>
      )}
    </span>
  );
};

Tag.displayName = "YanzhitiTag";
