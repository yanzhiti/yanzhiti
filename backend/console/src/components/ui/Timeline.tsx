import React from "react";
import styles from "./ui.module.less";

export interface TimelineItemProps {
  key?: string | number;
  color?: string;
  dot?: React.ReactNode;
  label?: React.ReactNode;
  children?: React.ReactNode;
  className?: string;
}

export const TimelineItem: React.FC<TimelineItemProps> = ({
  color,
  dot,
  label,
  children,
  className,
}) => (
  <li className={[styles.timelineItem, className ?? ""].join(" ")}>
    <div className={styles.timelineTail} style={color ? { background: color } : undefined} />
    <div className={styles.timelineDot} style={color ? { borderColor: color } : undefined}>{dot}</div>
    <div className={styles.timelineContent}>
      {label && <div className={styles.timelineLabel}>{label}</div>}
      {children}
    </div>
  </li>
);

export interface TimelineProps {
  mode?: "left" | "right" | "alternate";
  pending?: React.ReactNode;
  pendingDot?: React.ReactNode;
  reverse?: boolean;
  items?: TimelineItemProps[];
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}

export const Timeline: React.FC<TimelineProps> & {
  Item: typeof TimelineItem;
} = ({ items, reverse, className, style, children }) => {
  const list = items ?? childrenToItems(children);
  const ordered = reverse ? [...list].reverse() : list;
  return (
    <ul className={[styles.timeline, className ?? ""].join(" ")} style={style}>
      {ordered.map((it: any, i: any) => (
        <TimelineItem key={(it.key ?? i) as any} {...it} />
      ))}
    </ul>
  );
};

function childrenToItems(children: React.ReactNode): TimelineItemProps[] {
  const arr: TimelineItemProps[] = [];
  React.Children.forEach(children, (c) => {
    if (React.isValidElement(c)) arr.push(c.props as TimelineItemProps);
  });
  return arr;
}

Timeline.Item = TimelineItem;
