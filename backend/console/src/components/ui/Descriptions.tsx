import React from "react";
import styles from "./ui.module.less";

export interface DescriptionsItemProps {
  label?: React.ReactNode;
  span?: number;
  children?: React.ReactNode;
  className?: string;
}

export const DescriptionsItem: React.FC<DescriptionsItemProps> = ({
  label,
  span,
  children,
  className,
}) => (
  <div className={[styles.descCell, className ?? ""].join(" ")} style={span ? { gridColumn: `span ${span}` } : undefined}>
    {label != null && <div className={styles.descLabel}>{label}</div>}
    <div className={styles.descContent}>{children}</div>
  </div>
);

export interface DescriptionsProps {
  title?: React.ReactNode;
  column?: number;
  bordered?: boolean;
  size?: "small" | "default" | "large";
  layout?: "horizontal" | "vertical";
  colon?: boolean;
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}

export const Descriptions: React.FC<DescriptionsProps> & {
  Item: typeof DescriptionsItem;
} = ({
  title,
  column = 1,
  bordered,
  size = "default",
  layout = "horizontal",
  className,
  style,
  children,
}) => (
  <div className={[styles.descriptions, bordered ? styles.descriptionsBordered : "", styles[`descriptionsSize${size[0].toUpperCase()}${size.slice(1)}`], className ?? ""].join(" ")} style={style}>
    {title && <div className={styles.descriptionsTitle}>{title}</div>}
    <div
      className={[styles.descGrid, styles[`descLayout${layout[0].toUpperCase()}${layout.slice(1)}`]].join(" ")}
      style={{ gridTemplateColumns: `repeat(${column}, 1fr)` }}
    >
      {React.Children.map(children, (child) =>
        React.isValidElement(child) ? child : null,
      )}
    </div>
  </div>
);

Descriptions.Item = DescriptionsItem;
