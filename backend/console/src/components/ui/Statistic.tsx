import React from "react";
import styles from "./ui.module.less";

export interface StatisticProps {
  title?: React.ReactNode;
  value?: number | string;
  precision?: number;
  prefix?: React.ReactNode;
  suffix?: React.ReactNode;
  valueStyle?: React.CSSProperties;
  formatter?: (value: number | string) => React.ReactNode;
  loading?: boolean;
  className?: string;
  style?: React.CSSProperties;
}

export const Statistic: React.FC<StatisticProps> = ({
  title,
  value,
  precision,
  prefix,
  suffix,
  valueStyle,
  formatter,
  className,
  style,
}) => {
  let display: React.ReactNode = value;
  if (typeof value === "number" && precision != null) {
    display = value.toFixed(precision);
  }
  if (formatter) display = formatter(value ?? "");
  return (
    <div className={[styles.statistic, className ?? ""].join(" ")} style={style}>
      {title && <div className={styles.statisticTitle}>{title}</div>}
      <div className={styles.statisticContent} style={valueStyle}>
        {prefix && <span className={styles.statisticPrefix}>{prefix}</span>}
        <span className={styles.statisticValue}>{display}</span>
        {suffix && <span className={styles.statisticSuffix}>{suffix}</span>}
      </div>
    </div>
  );
};
