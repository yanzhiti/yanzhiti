import React from "react";
import styles from "./ui.module.less";

export interface FlexProps extends React.HTMLAttributes<HTMLDivElement> {
  align?: "start" | "center" | "end" | "baseline" | "stretch";
  justify?:
    | "start"
    | "center"
    | "end"
    | "between"
    | "around"
    | "evenly"
    | "flex-start"
    | "flex-end"
    | "space-between"
    | "space-around"
    | "space-evenly";
  wrap?: "nowrap" | "wrap" | "wrap-reverse";
  gap?: number | string;
  vertical?: boolean;
  flex?: number | string;
  children?: React.ReactNode;
}

const justifyMap: Record<string, string> = {
  start: "flex-start",
  end: "flex-end",
  between: "space-between",
  around: "space-around",
  evenly: "space-evenly",
};

export const Flex: React.FC<FlexProps> = ({
  align,
  justify,
  wrap,
  gap,
  vertical = false,
  flex,
  className,
  style,
  children,
  ...rest
}) => {
  const cls = [styles.flex, className ?? ""].join(" ");
  const resolvedJustify = justify
    ? justifyMap[justify] ?? justify
    : undefined;
  const cssStyle: React.CSSProperties = {
    display: "flex",
    flexDirection: vertical ? "column" : "row",
    alignItems: align,
    justifyContent: resolvedJustify,
    flexWrap: wrap,
    gap,
    flex,
    ...style,
  };
  return (
    <div className={cls} style={cssStyle} {...rest}>
      {children}
    </div>
  );
};
