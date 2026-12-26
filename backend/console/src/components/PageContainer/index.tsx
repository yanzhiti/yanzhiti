import { type ReactNode } from "react";
import styles from "./PageContainer.module.less";

export interface PageContainerProps {
  /** Rendered above the scrollable body (title, breadcrumb, actions). */
  header?: ReactNode;
  children: ReactNode;
  /** Cap content width for readability on wide screens. */
  bounded?: boolean;
  /** Tighter padding for dense tooling pages. */
  compact?: boolean;
  /** Class applied to the scrollable body only. */
  bodyClassName?: string;
  className?: string;
}

/**
 * Unified page shell replacing the ad-hoc `.settings-page` / `.page-container`
 * wrappers repeated across pages. The body is its own scroll region so the
 * header stays fixed and long lists scroll predictably.
 */
export function PageContainer({
  header,
  children,
  bounded,
  compact,
  bodyClassName,
  className,
}: PageContainerProps) {
  return (
    <div
      className={[
        styles.page,
        compact ? styles.compact : "",
        className ?? "",
      ]
        .filter(Boolean)
        .join(" ")}
    >
      {header != null && <div className={styles.header}>{header}</div>}
      <div
        className={[
          styles.body,
          bounded ? styles.bounded : "",
          bodyClassName ?? "",
        ]
        .filter(Boolean)
        .join(" ")}
      >
        {children}
      </div>
    </div>
  );
}
