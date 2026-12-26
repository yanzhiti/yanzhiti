import React from "react";
import styles from "./ui.module.less";

export type AlignType = "left" | "right" | "center";
export type SortOrder = "ascend" | "descend" | null;

export interface ColumnType<T = any> {
  title?: React.ReactNode;
  dataIndex?: string | string[];
  key?: string;
  width?: number | string;
  fixed?: "left" | "right" | boolean;
  align?: AlignType;
  render?: (value: any, record: T, index: number) => React.ReactNode;
  sorter?: ((a: T, b: T) => number) | true;
  sortOrder?: SortOrder;
  ellipsis?: boolean;
  className?: string;
  onCell?: (record: T, rowIndex: number) => React.TdHTMLAttributes<HTMLTableCellElement>;
  [key: string]: any;
}

export interface TablePaginationConfig {
  current?: number;
  pageSize?: number;
  pageSizeOptions?: Array<number | string>;
  total?: number;
  showSizeChanger?: boolean;
  showTotal?: (total: number, range: [number, number]) => React.ReactNode;
  size?: "small" | "default" | "large";
  hideOnSinglePage?: boolean;
  onChange?: (page: number, pageSize: number) => void;
}

export interface TableRowSelection<T = any> {
  selectedRowKeys?: Array<React.Key>;
  onChange?: (selectedRowKeys: Array<React.Key>, selectedRows: T[]) => void;
  type?: "checkbox" | "radio";
  fixed?: boolean;
  columnWidth?: number;
  columnTitle?: React.ReactNode;
  renderCell?: (value: any, record: T, index: number, originNode?: React.ReactNode) => React.ReactNode;
  getCheckboxProps?: (record: T) => { disabled?: boolean };
}

export interface TableExpandable<T = any> {
  expandedRowKeys?: Array<string | number>;
  onExpand?: (expanded: boolean, record: T) => void;
  expandedRowRender?: (record: T, index: number) => React.ReactNode;
  rowExpandable?: (record: T) => boolean;
}

export interface TableComponents {
  body?: {
    row?: React.ComponentType<any> | ((props: any) => React.ReactNode);
  };
}

export interface TableProps<T = any> {
  columns: any[];
  dataSource?: T[];
  components?: TableComponents;
  rowKey?: string | ((record: T, index: number) => string | number);
  pagination?: TablePaginationConfig | false;
  scroll?: { x?: number | string; y?: number | string };
  rowSelection?: TableRowSelection<T>;
  expandable?: TableExpandable<T>;
  virtual?: boolean;
  needConfirm?: boolean;
  size?: "small" | "middle" | "large";
  bordered?: boolean;
  loading?: boolean;
  sticky?: boolean;
  onChange?: (pagination: TablePaginationConfig, filters: any, sorter: any) => void;
  locale?: { emptyText?: React.ReactNode };
  rowClassName?: string | ((record: T, index: number) => string);
  className?: string;
  style?: React.CSSProperties;
}

function resolveRowKey<T>(rowKey: TableProps<T>["rowKey"], record: T, index: number): string | number {
  if (typeof rowKey === "function") return rowKey(record, index);
  if (typeof rowKey === "string") return (record as any)[rowKey];
  return index;
}

function getColumnValue(record: any, dataIndex?: string | string[]): any {
  if (dataIndex == null) return undefined;
  if (Array.isArray(dataIndex)) return dataIndex.reduce((acc: any, k: any) => acc?.[k], record);
  return record[dataIndex];
}

export function Table<T extends object = any>({
  columns,
  dataSource = [],
  rowKey = "key",
  pagination,
  scroll,
  rowSelection,
  expandable,
  size = "middle",
  bordered,
  loading,
  onChange,
  rowClassName,
  className,
  style,
  locale,
}: TableProps<T>) {
  const [sortState, setSortState] = React.useState<{ idx: number; order: SortOrder }>({ idx: -1, order: null });
  const [selected, setSelected] = React.useState<Array<string | number>>((rowSelection?.selectedRowKeys as Array<string | number>) ?? []);
  const [expanded, setExpanded] = React.useState<Array<string | number>>(expandable?.expandedRowKeys ?? []);

  const sortedData = React.useMemo(() => {
    if (sortState.idx < 0 || !columns[sortState.idx]?.sorter || columns[sortState.idx].sorter === true) return dataSource;
    const sorter = columns[sortState.idx].sorter as (a: T, b: T) => number;
    const copy = [...dataSource];
    copy.sort((a: any, b: any) => (sortState.order === "descend" ? -1 : 1) * sorter(a, b));
    return copy;
  }, [dataSource, sortState, columns]);

  const pageData = React.useMemo(() => {
    if (!pagination) return sortedData;
    const cur = pagination.current ?? 1;
    const ps = pagination.pageSize ?? 10;
    const start = (cur - 1) * ps;
    return sortedData.slice(start, start + ps);
  }, [sortedData, pagination]);

  const handleSort = (idx: number) => {
    const col = columns[idx];
    if (!col.sorter) return;
    let order: SortOrder;
    if (sortState.idx !== idx) order = "ascend";
    else if (sortState.order === "ascend") order = "descend";
    else order = null;
    setSortState({ idx: order === null ? -1 : idx, order });
    onChange?.(pagination || {} as any, {}, { field: col.dataIndex, order });
  };

  const toggleSelect = (key: string | number) => {
    const isRadio = rowSelection?.type === "radio";
    let next: Array<string | number>;
    if (isRadio) next = [key];
    else next = selected.includes(key) ? selected.filter((k) => k !== key) : [...selected, key];
    setSelected(next);
    const rows = pageData.filter((r: any, i: any) => next.includes(resolveRowKey(rowKey, r, i)));
    rowSelection?.onChange?.(next, rows);
  };

  const toggleExpand = (key: string | number) => {
    const next = expanded.includes(key) ? expanded.filter((k) => k !== key) : [...expanded, key];
    setExpanded(next);
  };

  const showSelection = !!rowSelection;
  const showExpand = !!expandable?.expandedRowRender;

  return (
    <div className={[styles.tableWrap, className ?? ""].join(" ")} style={style}>
      <table
        className={[
          styles.table,
          styles[`tableSize${size[0].toUpperCase()}${size.slice(1)}`],
          bordered ? styles.tableBordered : "",
        ].join(" ")}
        style={scroll?.x ? { minWidth: scroll.x as number } : undefined}
      >
        <thead>
          <tr>
            {showSelection && <th className={styles.tableSelectionCell} />}
            {showExpand && <th className={styles.tableExpandCell} />}
            {columns.map((col: any, idx: any) => (
              <th
                key={col.key ?? col.dataIndex as any}
                className={[col.align ? styles[`tableAlign${col.align[0].toUpperCase()}${col.align.slice(1)}`] : "", col.fixed ? styles.tableFixed : ""].join(" ")}
                style={{ width: col.width }}
                onClick={() => handleSort(idx)}
              >
                {col.title}
                {col.sorter && <span className={styles.tableSorter}>{sortState.idx === idx ? (sortState.order === "ascend" ? "▲" : "▼") : "↕"}</span>}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {pageData.length === 0 && (
            <tr>
              <td colSpan={columns.length + (showSelection ? 1 : 0) + (showExpand ? 1 : 0)} className={styles.tableEmpty}>
                {locale?.emptyText ?? "暂无数据"}
              </td>
            </tr>
          )}
          {pageData.map((record: any, i: any) => {
            const key = resolveRowKey(rowKey, record, i);
            const expandedRow = expanded.includes(key);
            return (
              <React.Fragment key={key}>
                <tr className={[typeof rowClassName === "function" ? rowClassName(record, i) : rowClassName, selected.includes(key) ? styles.tableRowSelected : ""].filter(Boolean).join(" ")}>
                  {showSelection && (
                    <td className={styles.tableSelectionCell}>
                      <input
                        type={rowSelection?.type === "radio" ? "radio" : "checkbox"}
                        checked={selected.includes(key)}
                        onChange={() => toggleSelect(key)}
                      />
                    </td>
                  )}
                  {showExpand && (
                    <td className={styles.tableExpandCell}>
                      {expandable?.rowExpandable?.(record) !== false && (
                        <button className={styles.tableExpandBtn} onClick={() => toggleExpand(key)}>{expandedRow ? "▾" : "▸"}</button>
                      )}
                    </td>
                  )}
                  {columns.map((col) => {
                    const val = getColumnValue(record, col.dataIndex);
                    const content = col.render ? col.render(val, record, i) : val;
                    return (
                      <td
                        key={col.key ?? col.dataIndex as any}
                        className={[col.align ? styles[`tableAlign${col.align[0].toUpperCase()}${col.align.slice(1)}`] : "", col.ellipsis ? styles.tableEllipsis : "", col.className ?? ""].join(" ")}
                        {...(col.onCell?.(record, i) as any)}
                      >
                        {content}
                      </td>
                    );
                  })}
                </tr>
                {showExpand && expandedRow && (
                  <tr className={styles.tableExpandedRow}>
                    <td colSpan={columns.length + 2} className={styles.tableExpandedCell}>
                      {expandable?.expandedRowRender?.(record, i)}
                    </td>
                  </tr>
                )}
              </React.Fragment>
            );
          })}
        </tbody>
      </table>
      {loading && <div className={styles.tableLoading}>加载中…</div>}
      {pagination && (
        <div className={styles.tablePagination}>
          {pagination.showTotal && pagination.total != null && (
            <span className={styles.tableTotal}>
              {pagination.showTotal(pagination.total, [1, pageData.length])}
            </span>
          )}
          <button
            className={styles.tablePageBtn}
            disabled={(pagination.current ?? 1) <= 1}
            onClick={() => pagination.onChange?.((pagination.current ?? 1) - 1, pagination.pageSize ?? 10)}
          >
            ‹
          </button>
          <span className={styles.tablePageInfo}>{pagination.current ?? 1}</span>
          <button
            className={styles.tablePageBtn}
            disabled={pagination.total != null && (pagination.current ?? 1) * (pagination.pageSize ?? 10) >= pagination.total}
            onClick={() => pagination.onChange?.((pagination.current ?? 1) + 1, pagination.pageSize ?? 10)}
          >
            ›
          </button>
        </div>
      )}
    </div>
  );
}

export type { TableProps as TablePropsType };

// 兼容 antd 命名
export type { ColumnType as ColumnsType, ColumnType as ColumnGroupType, ColumnType as TableColumnsType };

// 修复 React.TDHTMLAttributes 拼写
export type TdHTMLAttributes = React.TdHTMLAttributes<HTMLTableCellElement>;
