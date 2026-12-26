import { type ReactNode } from "react";
import { Button, Skeleton, Spin } from "@/components/ui";
import { useTranslation } from "react-i18next";
import styles from "./PageState.module.less";

export interface LoadingStateProps {
  message: string;
  /** Render the error variant (red text + retry button). */
  error?: boolean;
  onRetry?: () => void;
  /** Inline inside a card/list instead of a full-page block. */
  compact?: boolean;
  className?: string;
}

/** Unified loading / error block. Replaces the 3 duplicated local implementations. */
export function LoadingState({
  message,
  error,
  onRetry,
  compact,
  className,
}: LoadingStateProps) {
  const { t } = useTranslation();
  return (
    <div
      className={[
        styles.state,
        error ? styles.error : "",
        compact ? styles.compact : "",
        className ?? "",
      ]
        .filter(Boolean)
        .join(" ")}
    >
      {!error && <Spin />}
      <span className={styles.loadingText}>{message}</span>
      {error && onRetry && (
        <Button onClick={onRetry} style={{ marginTop: 4 }}>
          {t("common.refresh")}
        </Button>
      )}
    </div>
  );
}

export interface EmptyStateProps {
  /** Message text. Accepts `message` as an alias for the Market variant. */
  message?: string;
  text?: string;
  /** Optional icon (emoji or node). Defaults to a neutral box. */
  icon?: ReactNode;
  compact?: boolean;
  className?: string;
  children?: ReactNode;
}

/** Unified empty block. Replaces the 2 duplicated local implementations. */
export function EmptyState({
  message,
  text,
  icon,
  compact,
  className,
  children,
}: EmptyStateProps) {
  const content = message ?? text ?? "";
  return (
    <div
      className={[
        styles.state,
        compact ? styles.compact : "",
        className ?? "",
      ]
        .filter(Boolean)
        .join(" ")}
    >
      <span className={styles.icon}>{icon ?? "📦"}</span>
      <span className={styles.text}>{content}</span>
      {children}
    </div>
  );
}

export interface ErrorStateProps {
  message: string;
  onRetry?: () => void;
  compact?: boolean;
  className?: string;
}

/** Dedicated error block with retry. */
export function ErrorState({
  message,
  onRetry,
  compact,
  className,
}: ErrorStateProps) {
  const { t } = useTranslation();
  return (
    <div
      className={[
        styles.state,
        styles.error,
        compact ? styles.compact : "",
        className ?? "",
      ]
        .filter(Boolean)
        .join(" ")}
    >
      <span className={styles.icon}>⚠️</span>
      <span className={styles.text}>{message}</span>
      {onRetry && (
        <Button danger onClick={onRetry} style={{ marginTop: 4 }}>
          {t("common.refresh")}
        </Button>
      )}
    </div>
  );
}

export interface SkeletonStateProps {
  /** Number of placeholder rows. */
  rows?: number;
  /** Show a title placeholder. */
  title?: boolean;
  compact?: boolean;
  className?: string;
}

/** Skeleton placeholder for content that is still loading. */
export function SkeletonState({
  rows = 3,
  title = true,
  compact,
  className,
}: SkeletonStateProps) {
  return (
    <div
      className={[compact ? styles.compact : "", className ?? ""]
        .filter(Boolean)
        .join(" ")}
      style={{ padding: compact ? "24px 12px" : "32px 24px" }}
    >
      <Skeleton active title={title} paragraph={{ rows }} />
    </div>
  );
}

