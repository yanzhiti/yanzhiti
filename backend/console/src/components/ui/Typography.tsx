import React, { useState } from "react";
import styles from "./ui.module.less";

/* ── Text ── */
export interface TextProps {
  type?: "secondary" | "success" | "warning" | "danger";
  strong?: boolean;
  disabled?: boolean;
  italic?: boolean;
  ellipsis?: boolean | { tooltip?: React.ReactNode; rows?: number };
  copyable?: boolean | { text?: string; onCopy?: () => void };
  editable?: { text?: string; onChange?: (value: string) => void };
  code?: boolean;
  style?: React.CSSProperties;
  className?: string;
  children?: React.ReactNode;
}

export const Text: React.FC<TextProps> = ({
  type,
  strong,
  disabled,
  italic,
  ellipsis,
  copyable,
  editable,
  code,
  style,
  className,
  children,
}) => {
  const [editValue, setEditValue] = useState(
    typeof children === "string" ? children : editable?.text ?? ""
  );
  const [editing, setEditing] = useState(false);
  const [copied, setCopied] = useState(false);

  const classes = [
    styles.typoText,
    type ? styles[`typoText_${type}`] : "",
    strong ? styles.typoStrong : "",
    italic ? styles.typoItalic : "",
    disabled ? styles.typoDisabled : "",
    code ? styles.typoCode : "",
    className ?? "",
  ]
    .filter(Boolean)
    .join(" ");

  const isEllipsis = !!ellipsis;
  const ellipsisStyle: React.CSSProperties = isEllipsis
    ? {
        display: "-webkit-box",
        WebkitLineClamp: typeof ellipsis === "object" && ellipsis.rows ? ellipsis.rows : 1,
        WebkitBoxOrient: "vertical",
        overflow: "hidden",
        textOverflow: "ellipsis",
        wordBreak: "break-all",
      }
    : {};

  const handleCopy = () => {
    const copyCfg = typeof copyable === "object" && copyable ? copyable : undefined;
    const text = copyCfg?.text ?? (typeof children === "string" ? children : "");
    navigator.clipboard?.writeText(text);
    setCopied(true);
    copyCfg?.onCopy?.();
    setTimeout(() => setCopied(false), 2000);
  };

  if (editing) {
    return (
      <input
        className={styles.typoEditInput}
        autoFocus
        value={editValue}
        onChange={(e: any) => setEditValue(e.target.value)}
        onBlur={() => {
          setEditing(false);
          editable?.onChange?.(editValue);
        }}
        onKeyDown={(e: any) => {
          if (e.key === "Enter") {
            setEditing(false);
            editable?.onChange?.(editValue);
          }
        }}
      />
    );
  }

  return (
    <span
      className={classes}
      style={{ ...ellipsisStyle, ...style }}
      title={typeof ellipsis === "object" ? (ellipsis.tooltip as string) : undefined}
    >
      {children}
      {copyable && (
        <span
          className={styles.typoCopy}
          onClick={handleCopy}
          role="button"
          title={copied ? "已复制" : "复制"}
        >
          {copied ? "✓" : "⧉"}
        </span>
      )}
      {editable && (
        <span
          className={styles.typoEdit}
          onClick={() => setEditing(true)}
          role="button"
          title="编辑"
        >
          ✎
        </span>
      )}
    </span>
  );
};

/* ── Title ── */
export interface TitleProps {
  level?: 1 | 2 | 3 | 4 | 5;
  type?: "secondary" | "success" | "warning" | "danger";
  strong?: boolean;
  italic?: boolean;
  ellipsis?: boolean;
  style?: React.CSSProperties;
  className?: string;
  children?: React.ReactNode;
}

export const Title: React.FC<TitleProps> = ({
  level = 3,
  type,
  strong,
  italic,
  ellipsis,
  style,
  className,
  children,
}) => {
  const Tag = `h${level}` as keyof JSX.IntrinsicElements;
  const classes = [
    styles.typoTitle,
    styles[`typoTitle${level}`],
    type ? styles[`typoText_${type}`] : "",
    strong ? styles.typoStrong : "",
    italic ? styles.typoItalic : "",
    ellipsis ? styles.typoEllipsis : "",
    className ?? "",
  ]
    .filter(Boolean)
    .join(" ");
  return <Tag className={classes} style={style}>{children}</Tag>;
};

/* ── Paragraph ── */
export interface ParagraphProps {
  type?: "secondary" | "success" | "warning" | "danger";
  strong?: boolean;
  italic?: boolean;
  ellipsis?: boolean | { tooltip?: React.ReactNode; rows?: number };
  style?: React.CSSProperties;
  className?: string;
  children?: React.ReactNode;
}

export const Paragraph: React.FC<ParagraphProps> = ({
  type,
  strong,
  italic,
  ellipsis,
  style,
  className,
  children,
}) => {
  const classes = [
    styles.typoPara,
    type ? styles[`typoText_${type}`] : "",
    strong ? styles.typoStrong : "",
    italic ? styles.typoItalic : "",
    className ?? "",
  ]
    .filter(Boolean)
    .join(" ");

  const isEllipsis = !!ellipsis;
  const ellipsisStyle: React.CSSProperties = isEllipsis
    ? {
        display: "-webkit-box",
        WebkitLineClamp: typeof ellipsis === "object" && ellipsis.rows ? ellipsis.rows : 1,
        WebkitBoxOrient: "vertical",
        overflow: "hidden",
        textOverflow: "ellipsis",
      }
    : {};

  return (
    <p
      className={classes}
      style={{ ...ellipsisStyle, ...style }}
      title={typeof ellipsis === "object" ? (ellipsis.tooltip as string) : undefined}
    >
      {children}
    </p>
  );
};

/* ── Link ── */
export interface LinkProps {
  href?: string;
  target?: string;
  strong?: boolean;
  disabled?: boolean;
  style?: React.CSSProperties;
  className?: string;
  onClick?: React.MouseEventHandler<HTMLAnchorElement>;
  children?: React.ReactNode;
}

export const Link: React.FC<LinkProps> = ({
  href,
  target,
  strong,
  disabled,
  style,
  className,
  onClick,
  children,
}) => {
  const classes = [
    styles.typoLink,
    strong ? styles.typoStrong : "",
    disabled ? styles.typoDisabled : "",
    className ?? "",
  ]
    .filter(Boolean)
    .join(" ");
  return (
    <a
      className={classes}
      href={disabled ? undefined : href}
      target={target}
      onClick={onClick}
      style={style}
    >
      {children}
    </a>
  );
};

/* ── Typography 聚合 ── */
export const Typography = {
  Text,
  Title,
  Paragraph,
  Link,
};

Text.displayName = "YanzhitiText";
Title.displayName = "YanzhitiTitle";
Paragraph.displayName = "YanzhitiParagraph";
Link.displayName = "YanzhitiLink";
