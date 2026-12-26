import React from "react";
import styles from "./ui.module.less";

export interface SkeletonProps {
  active?: boolean;
  title?: boolean | { width?: number | string };
  avatar?: boolean | { size?: number; shape?: "circle" | "square" };
  paragraph?: boolean | { rows?: number; width?: number | string | Array<number | string> };
  loading?: boolean;
  round?: boolean;
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}

export const Skeleton: React.FC<SkeletonProps> = ({
  active = true,
  title = true,
  avatar = false,
  paragraph = true,
  className,
  style,
  children,
}) => {
  if (children) return <>{children}</>;
  const rows = typeof paragraph === "object" && paragraph.rows ? paragraph.rows : 3;
  return (
    <div className={[styles.skeleton, active ? styles.skeletonActive : "", className ?? ""].join(" ")} style={style}>
      {avatar && <span className={[styles.skeletonAvatar, typeof avatar === "object" && avatar.shape === "square" ? styles.skeletonSquare : ""].join(" ")} />}
      <div className={styles.skeletonContent}>
        {title && <span className={styles.skeletonTitle} />}
        {paragraph && (
          <span className={styles.skeletonParagraph}>
            {Array.from({ length: rows }).map((_: any, i: any) => (
              <span key={i} className={styles.skeletonRow} />
            ))}
          </span>
        )}
      </div>
    </div>
  );
};
