import React from "react";
import styles from "./ui.module.less";

export interface CardProps {
  title?: React.ReactNode;
  extra?: React.ReactNode;
  bordered?: boolean;
  size?: "small" | "default";
  hoverable?: boolean;
  loading?: boolean;
  bodyStyle?: React.CSSProperties;
  style?: React.CSSProperties;
  className?: string;
  onClick?: React.MouseEventHandler<HTMLDivElement>;
  onMouseEnter?: React.MouseEventHandler<HTMLDivElement>;
  onMouseLeave?: React.MouseEventHandler<HTMLDivElement>;
  children?: React.ReactNode;
}

export const Card: React.FC<CardProps> = ({
  title,
  extra,
  bordered = true,
  size = "default",
  hoverable = false,
  loading = false,
  bodyStyle,
  style,
  className,
  onClick,
  onMouseEnter,
  onMouseLeave,
  children,
}) => {
  const classes = [
    styles.card,
    bordered ? "" : styles.cardNoBorder,
    size === "small" ? styles.cardSmall : "",
    hoverable ? styles.cardHoverable : "",
    className ?? "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className={classes} style={style} onClick={onClick} onMouseEnter={onMouseEnter} onMouseLeave={onMouseLeave}>
      {(title !== null || extra) && (
        <div className={styles.cardHead}>
          {title !== null && <div className={styles.cardTitle}>{title}</div>}
          {extra && <div className={styles.cardExtra}>{extra}</div>}
        </div>
      )}
      <div className={[styles.cardBody, loading ? styles.cardLoading : ""].filter(Boolean).join(" ")} style={bodyStyle}>
        {loading ? <div className={styles.cardSpin}>加载中…</div> : children}
      </div>
    </div>
  );
};

Card.displayName = "YanzhitiCard";
