import React from "react";
import styles from "./ui.module.less";

export interface PaginationProps {
  current?: number;
  defaultCurrent?: number;
  total: number;
  pageSize?: number;
  defaultPageSize?: number;
  onChange?: (page: number, pageSize: number) => void;
  onShowSizeChange?: (current: number, size: number) => void;
  showSizeChanger?: boolean;
  pageSizeOptions?: number[];
  showQuickJumper?: boolean;
  showTotal?: (total: number, range: [number, number]) => React.ReactNode;
  size?: "small" | "default";
  disabled?: boolean;
  className?: string;
  style?: React.CSSProperties;
}

export const Pagination: React.FC<PaginationProps> = ({
  current,
  defaultCurrent = 1,
  total,
  pageSize: pageSizeProp,
  defaultPageSize = 10,
  onChange,
  showSizeChanger = false,
  pageSizeOptions = [10, 20, 50, 100],
  showQuickJumper = false,
  showTotal,
  size = "default",
  disabled,
  className,
  style,
}) => {
  const isControlled = current !== undefined;
  const [page, setPage] = React.useState(defaultCurrent);
  const [pageSize, setPageSize] = React.useState(pageSizeProp ?? defaultPageSize);
  const cur = isControlled ? current! : page;
  const ps = pageSizeProp ?? pageSize;
  const totalPages = Math.max(1, Math.ceil(total / ps));

  const go = (p: number) => {
    const next = Math.max(1, Math.min(totalPages, p));
    if (!isControlled) setPage(next);
    onChange?.(next, ps);
  };

  const pages = pageList(cur, totalPages);

  return (
    <div className={[styles.pagination, disabled ? styles.paginationDisabled : "", size === "small" ? styles.paginationSmall : "", className ?? ""].join(" ")} style={style}>
      {showTotal && (
        <span className={styles.paginationTotal}>
          {showTotal(total, [(cur - 1) * ps + 1, Math.min(cur * ps, total)])}
        </span>
      )}
      <button className={styles.paginationItem} disabled={cur <= 1 || disabled} onClick={() => go(cur - 1)}>
        ‹
      </button>
      {pages.map((p: any, i: any) =>
        p === "..." ? (
          <span key={`e${i}`} className={styles.paginationEllipsis}>···</span>
        ) : (
          <button
            key={p}
            className={[styles.paginationItem, p === cur ? styles.paginationItemActive : ""].join(" ")}
            disabled={disabled}
            onClick={() => go(p as number)}
          >
            {p}
          </button>
        ),
      )}
      <button className={styles.paginationItem} disabled={cur >= totalPages || disabled} onClick={() => go(cur + 1)}>
        ›
      </button>
      {showSizeChanger && (
        <select
          className={styles.paginationSize}
          value={ps}
          disabled={disabled}
          onChange={(e: any) => {
            const ns = Number(e.target.value);
            setPageSize(ns);
            onChange?.(cur, ns);
          }}
        >
          {pageSizeOptions.map((o) => (
            <option key={o} value={o}>{o}/页</option>
          ))}
        </select>
      )}
      {showQuickJumper && (
        <span className={styles.paginationJumper}>
          跳至
          <input
            className={styles.paginationJumperInput}
            type="number"
            disabled={disabled}
            onKeyDown={(e: any) => {
              if (e.key === "Enter") go(Number((e.target as HTMLInputElement).value));
            }}
          />
          页
        </span>
      )}
    </div>
  );
};

function pageList(cur: number, total: number): Array<number | "..."> {
  if (total <= 7) return Array.from({ length: total }, (_: any, i: any) => i + 1);
  const list: Array<number | "..."> = [1];
  const left = Math.max(2, cur - 1);
  const right = Math.min(total - 1, cur + 1);
  if (left > 2) list.push("...");
  for (let i = left; i <= right; i++) list.push(i);
  if (right < total - 1) list.push("...");
  list.push(total);
  return list;
}
