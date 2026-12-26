import React from "react";
import styles from "./ui.module.less";

export interface DividerProps {
  type?: "horizontal" | "vertical";
  orientation?: "left" | "right" | "center";
  orientationMargin?: number | string;
  dashed?: boolean;
  plain?: boolean;
  children?: React.ReactNode;
  className?: string;
  style?: React.CSSProperties;
}

export const Divider: React.FC<DividerProps> = ({
  type = "horizontal",
  orientation = "center",
  dashed = false,
  children,
  className,
  style,
}) => {
  const cls = [
    styles.divider,
    type === "vertical" ? styles.dividerVertical : styles.dividerHorizontal,
    dashed ? styles.dividerDashed : "",
    children ? styles.dividerWithText : "",
    children ? styles[`dividerOrientation${orientation[0].toUpperCase()}${orientation.slice(1)}`] : "",
    className ?? "",
  ].join(" ");
  return (
    <div className={cls} style={style} role="separator">
      {children}
    </div>
  );
};
