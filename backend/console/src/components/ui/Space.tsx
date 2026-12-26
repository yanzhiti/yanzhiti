import React from "react";
import styles from "./ui.module.less";

export type SpaceSize = "small" | "middle" | "large" | number;

export interface SpaceProps {
  size?: SpaceSize;
  direction?: "horizontal" | "vertical";
  align?: "start" | "end" | "center" | "baseline";
  wrap?: boolean;
  split?: React.ReactNode;
  style?: React.CSSProperties;
  className?: string;
  children?: React.ReactNode;
}

const SIZE_MAP: Record<string, number> = {
  small: 8,
  middle: 16,
  large: 24,
};

const ALIGN_MAP = {
  start: styles.alignStart,
  end: styles.alignEnd,
  center: styles.alignCenter,
  baseline: styles.alignBaseline,
};

export const Space: React.FC<SpaceProps> & {
  Compact: React.FC<SpaceCompactProps>;
} = ({
  size = "small",
  direction = "horizontal",
  align,
  wrap = false,
  split,
  style,
  className,
  children,
}) => {
  const gap = typeof size === "number" ? size : SIZE_MAP[size] ?? 8;

  const classes = [
    styles.space,
    direction === "vertical" ? styles.spaceVertical : styles.spaceHorizontal,
    align ? ALIGN_MAP[align] : "",
    wrap ? styles.spaceWrap : "",
    className ?? "",
  ]
    .filter(Boolean)
    .join(" ");

  const childArray = React.Children.toArray(children).filter(
    (c) => c != null,
  ) as React.ReactElement[];

  return (
    <div
      className={classes}
      style={{ gap, ...style }}
    >
      {childArray.map((child: any, i: any) => (
        <React.Fragment key={i}>
          {child}
          {split && i < childArray.length - 1 && (
            <span className={styles.spaceSplit}>{split}</span>
          )}
        </React.Fragment>
      ))}
    </div>
  );
};

Space.displayName = "YanzhitiSpace";

export interface SpaceCompactProps {
  direction?: "horizontal" | "vertical";
  block?: boolean;
  style?: React.CSSProperties;
  className?: string;
  children?: React.ReactNode;
}

const Compact: React.FC<SpaceCompactProps> = ({
  direction = "horizontal",
  block = false,
  style,
  className,
  children,
}) => {
  const classes = [
    styles.spaceCompact,
    direction === "vertical" ? styles.spaceCompactVertical : styles.spaceCompactHorizontal,
    block ? styles.spaceCompactBlock : "",
    className ?? "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <span className={classes} style={style}>
      {React.Children.map(children, (child) => (
        <span className={styles.spaceCompactItem}>{child}</span>
      ))}
    </span>
  );
};

Compact.displayName = "YanzhitiSpaceCompact";
Space.Compact = Compact;
