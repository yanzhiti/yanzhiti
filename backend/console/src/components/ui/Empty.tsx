import React from "react";
import styles from "./ui.module.less";

export const PRESENTED_IMAGE_SIMPLE = (
  <svg viewBox="0 0 64 41" width="64" height="41" fill="none">
    <path
      d="M.5 28.5C.5 13.7 12.7 1.5 27.5 1.5h9C51.3 1.5 63.5 13.7 63.5 28.5v11c0 1.1-.9 2-2 2H2.5c-1.1 0-2-.9-2-2v-11z"
      fill="#f5f5f5"
      stroke="#d9d9d9"
    />
    <circle cx="32" cy="20" r="5" fill="#bfbfbf" />
  </svg>
);

export const PRESENTED_IMAGE_DEFAULT = PRESENTED_IMAGE_SIMPLE;

export interface EmptyProps {
  description?: React.ReactNode;
  image?: React.ReactNode;
  imageStyle?: React.CSSProperties;
  style?: React.CSSProperties;
  className?: string;
  children?: React.ReactNode;
}

export const Empty: any = ({
  description = "暂无数据",
  image = PRESENTED_IMAGE_SIMPLE,
  imageStyle,
  style,
  className,
  children,
}: EmptyProps) => {
  return (
    <div className={[styles.empty, className ?? ""].filter(Boolean).join(" ")} style={style}>
      <div className={styles.emptyImage} style={imageStyle}>
        {image}
      </div>
      {description && <div className={styles.emptyDesc}>{description}</div>}
      {children && <div className={styles.emptyFooter}>{children}</div>}
    </div>
  );
};

Empty.displayName = "YanzhitiEmpty";
(Empty as any).PRESENTED_IMAGE_SIMPLE = PRESENTED_IMAGE_SIMPLE;
(Empty as any).PRESENTED_IMAGE_DEFAULT = PRESENTED_IMAGE_DEFAULT;
