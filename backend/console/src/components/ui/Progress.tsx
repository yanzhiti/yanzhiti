import React from "react";
import styles from "./ui.module.less";

export interface ProgressProps {
  percent?: number;
  type?: "line" | "circle" | "dashboard";
  size?: "default" | "small" | number;
  status?: "success" | "exception" | "normal" | "active";
  showInfo?: boolean;
  strokeColor?: string;
  strokeLinecap?: "round" | "square";
  strokeWidth?: number;
  trailColor?: string;
  gapPosition?: "top" | "bottom" | "left" | "right";
  format?: (percent: number) => React.ReactNode;
  steps?: number;
  className?: string;
  style?: React.CSSProperties;
}

export const Progress: React.FC<ProgressProps> = ({
  percent = 0,
  type = "line",
  size = "default",
  status = "normal",
  showInfo = true,
  strokeColor,
  strokeLinecap = "round",
  strokeWidth,
  trailColor,
  format,
  steps,
  className,
  style,
}) => {
  const pct = Math.max(0, Math.min(100, percent));
  const color =
    strokeColor ??
    (status === "exception"
      ? "#ff4d4f"
      : status === "success"
        ? "#52c41a"
        : "var(--yz-color-primary, #0064fd)");

  if (type === "circle" || type === "dashboard") {
    const dim = typeof size === "number" ? size : 120;
    const r = (dim - 12) / 2;
    const c = 2 * Math.PI * r;
    const offset = c * (1 - pct / 100);
    return (
      <div
        className={[styles.progressCircle, className ?? ""].join(" ")}
        style={{ width: dim, height: dim, ...style }}
      >
        <svg width={dim} height={dim}>
          <circle
            cx={dim / 2}
            cy={dim / 2}
            r={r}
            fill="none"
            stroke={trailColor ?? "var(--yz-color-border, #e5e6eb)"}
            strokeWidth={strokeWidth ?? 8}
          />
          <circle
            cx={dim / 2}
            cy={dim / 2}
            r={r}
            fill="none"
            stroke={color}
            strokeWidth={strokeWidth ?? 8}
            strokeLinecap={strokeLinecap}
            strokeDasharray={c}
            strokeDashoffset={offset}
            transform={`rotate(-90 ${dim / 2} ${dim / 2})`}
          />
        </svg>
        {showInfo && (
          <span className={styles.progressCircleText}>
            {format ? format(pct) : `${Math.round(pct)}%`}
          </span>
        )}
      </div>
    );
  }

  if (steps) {
    const stepEls = [];
    const filled = Math.round((pct / 100) * steps);
    for (let i = 0; i < steps; i++) {
      stepEls.push(
        <div
          key={i}
          className={[styles.progressStep, i < filled ? styles.progressStepActive : ""].join(" ")}
          style={i < filled ? { background: color } : undefined}
        />,
      );
    }
    return <div className={[styles.progressSteps, className ?? ""].join(" ")} style={style}>{stepEls}</div>;
  }

  return (
    <div className={[styles.progress, className ?? ""].join(" ")} style={style}>
      <div className={styles.progressOuter}>
        <div
          className={styles.progressInner}
          style={{ width: `${pct}%`, background: color, borderRadius: strokeLinecap === "round" ? 100 : 0 }}
        />
      </div>
      {showInfo && (
        <span className={styles.progressText}>
          {format ? format(pct) : `${Math.round(pct)}%`}
        </span>
      )}
    </div>
  );
};
