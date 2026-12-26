import React from "react";
import styles from "./ui.module.less";

export interface ResultProps {
  status?: "success" | "error" | "info" | "warning" | "404" | "403" | "500";
  title?: React.ReactNode;
  subTitle?: React.ReactNode;
  icon?: React.ReactNode;
  extra?: React.ReactNode;
  children?: React.ReactNode;
  className?: string;
  style?: React.CSSProperties;
}

const ICONS: Record<string, string> = {
  success: "✓",
  error: "✕",
  info: "i",
  warning: "!",
  "404": "404",
  "403": "403",
  "500": "500",
};

export const Result: React.FC<ResultProps> = ({
  status = "info",
  title,
  subTitle,
  icon,
  extra,
  children,
  className,
  style,
}) => {
  const cls = [
    styles.result,
    styles[`result${status[0].toUpperCase()}${status.slice(1)}`],
    className ?? "",
  ].join(" ");
  return (
    <div className={cls} style={style}>
      <div className={styles.resultIcon}>
        {icon ?? <span className={styles.resultIconInner}>{ICONS[status]}</span>}
      </div>
      {title && <div className={styles.resultTitle}>{title}</div>}
      {subTitle && <div className={styles.resultSubTitle}>{subTitle}</div>}
      {extra && <div className={styles.resultExtra}>{extra}</div>}
      {children}
    </div>
  );
};
