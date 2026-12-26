import React from "react";
import styles from "./ui.module.less";

export interface SpinProps {
  spinning?: boolean;
  size?: "small" | "default" | "large";
  tip?: React.ReactNode;
  delay?: number;
  children?: React.ReactNode;
  className?: string;
  style?: React.CSSProperties;
  /** 包裹模式：有 children 时 spinning=false 显示 children，否则显示 loading */
  wrapperClassName?: string;
}

const SIZE_MAP = {
  small: 14,
  default: 20,
  large: 28,
};

export const Spin: React.FC<SpinProps> = ({
  spinning = true,
  size = "default",
  tip,
  children,
  className,
  style,
  wrapperClassName,
}) => {
  // 独立模式（无 children）
  if (!children) {
    if (!spinning) return null;
    const dim = SIZE_MAP[size];
    return (
      <span
        className={[styles.spin, className].filter(Boolean).join(" ")}
        style={style}
        role="status"
        aria-label="loading"
      >
        <span
          className={styles.spinDot}
          style={{ width: dim, height: dim }}
          aria-hidden
        />
        {tip && <span className={styles.spinTip}>{tip}</span>}
      </span>
    );
  }

  // 包裹模式
  return (
    <div className={[styles.spinWrap, wrapperClassName].filter(Boolean).join(" ")}>
      {spinning && (
        <div className={styles.spinMask} aria-hidden>
          <span
            className={styles.spinDot}
            style={{ width: SIZE_MAP[size], height: SIZE_MAP[size] }}
          />
          {tip && <span className={styles.spinTip}>{tip}</span>}
        </div>
      )}
      <div
        className={[styles.spinContent, !spinning ? styles.spinContentActive : ""].filter(Boolean).join(" ")}
        style={!spinning ? undefined : { visibility: "hidden" }}
      >
        {children}
      </div>
    </div>
  );
};

Spin.displayName = "YanzhitiSpin";
