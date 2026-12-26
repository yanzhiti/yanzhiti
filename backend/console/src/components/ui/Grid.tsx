import React from "react";
import styles from "./ui.module.less";

export interface RowProps extends React.HTMLAttributes<HTMLDivElement> {
  gutter?: number | [number, number];
  align?: "top" | "middle" | "bottom";
  justify?: "start" | "end" | "center" | "space-around" | "space-between";
  wrap?: boolean;
  className?: string;
}

export const Row: React.FC<RowProps> = ({
  gutter = 0,
  align = "top",
  justify = "start",
  wrap = true,
  className,
  style,
  children,
  ...rest
}) => {
  const gx = Array.isArray(gutter) ? gutter[0] : gutter;
  const cls = [styles.row, styles[`rowAlign${align[0].toUpperCase()}${align.slice(1)}`], styles[`rowJustify${justify[0].toUpperCase()}${justify.slice(1)}`], className ?? ""].join(" ");
  const cssStyle: React.CSSProperties = {
    marginLeft: -(gx / 2),
    marginRight: -(gx / 2),
    flexWrap: wrap ? "wrap" : "nowrap",
    ...style,
  };
  return (
    <div className={cls} style={cssStyle} {...rest}>
      {React.Children.map(children, (child) =>
        React.isValidElement(child)
          ? React.cloneElement(child as React.ReactElement<any>, { gutter: gx } as any)
          : child,
      )}
    </div>
  );
};

export interface ColProps extends React.HTMLAttributes<HTMLDivElement> {
  span?: number;
  offset?: number;
  flex?: number | string;
  gutter?: number;
  className?: string;
}

export const Col: React.FC<ColProps> = ({
  span,
  offset = 0,
  flex,
  gutter = 0,
  className,
  style,
  children,
}) => {
  const cls = [styles.col, className ?? ""].join(" ");
  const cssStyle: React.CSSProperties = {
    paddingLeft: gutter / 2,
    paddingRight: gutter / 2,
    flex: flex != null ? (typeof flex === "number" ? `${flex} ${flex} auto` : flex) : undefined,
    ...(span != null ? { flex: `0 0 ${(span / 24) * 100}%`, maxWidth: `${(span / 24) * 100}%` } : {}),
    ...(offset ? { marginLeft: `${(offset / 24) * 100}%` } : {}),
    ...style,
  };
  return (
    <div className={cls} style={cssStyle}>
      {children}
    </div>
  );
};
