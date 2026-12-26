import React from "react";
import styles from "./ui.module.less";

export interface ListItemProps {
  key?: string | number;
  actions?: React.ReactNode[];
  extra?: React.ReactNode;
  onClick?: React.MouseEventHandler;
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}

export const ListItem: React.FC<ListItemProps> = ({
  actions,
  extra,
  onClick,
  className,
  style,
  children,
}) => (
  <div className={[styles.listItem, className ?? ""].join(" ")} style={style} onClick={onClick}>
    <div className={styles.listItemMain}>{children}</div>
    {extra && <div className={styles.listItemExtra}>{extra}</div>}
    {actions && (
      <ul className={styles.listItemActions}>
        {actions.map((a: any, i: any) => (
          <li key={i}>{a}</li>
        ))}
      </ul>
    )}
  </div>
);

export interface ListProps {
  dataSource?: any[];
  renderItem?: (item: any, index: number) => React.ReactNode;
  header?: React.ReactNode;
  footer?: React.ReactNode;
  bordered?: boolean;
  loading?: boolean;
  size?: "small" | "default" | "large";
  grid?: { gutter?: number; column?: number };
  hoverable?: boolean;
  split?: boolean;
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}

export const List: React.FC<ListProps> & {
  Item: typeof ListItem;
} = ({
  dataSource,
  renderItem,
  header,
  footer,
  bordered,
  loading,
  size = "default",
  className,
  style,
  children,
}) => (
  <div
    className={[
      styles.list,
      bordered ? styles.listBordered : "",
      styles[`listSize${size[0].toUpperCase()}${size.slice(1)}`],
      className ?? "",
    ].join(" ")}
    style={style}
  >
    {header && <div className={styles.listHeader}>{header}</div>}
    {loading ? (
      <div className={styles.listLoading}>加载中…</div>
    ) : dataSource && renderItem ? (
      dataSource.map((item: any, i: any) => (
        <ListItem key={i}>{renderItem(item, i)}</ListItem>
      ))
    ) : (
      React.Children.map(children, (child) =>
        React.isValidElement(child) && child.type === ListItem ? child : null,
      )
    )}
    {footer && <div className={styles.listFooter}>{footer}</div>}
  </div>
);

List.Item = ListItem;
