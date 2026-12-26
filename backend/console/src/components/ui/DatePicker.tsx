import React from "react";
import dayjs from "dayjs";
import styles from "./ui.module.less";

type DateValue = string | dayjs.Dayjs | null;

export interface DatePickerProps {
  value?: DateValue;
  defaultValue?: DateValue;
  format?: string;
  placeholder?: string;
  disabled?: boolean;
  allowClear?: boolean;
  picker?: "date" | "week" | "month" | "quarter" | "year";
  onChange?: (date: dayjs.Dayjs | null, dateString: string) => void;
  showTime?: boolean | { format?: string; showSecond?: boolean };
  disabledDate?: (current: dayjs.Dayjs) => boolean;
  bordered?: boolean;
  minuteStep?: number;
  className?: string;
  style?: React.CSSProperties;
  popupStyle?: React.CSSProperties;
  getPopupContainer?: (triggerNode: HTMLElement) => HTMLElement;
}

const toStr = (v: DateValue): string => (v == null ? "" : dayjs(v as any).format("YYYY-MM-DD"));
const toDayjs = (v: DateValue): dayjs.Dayjs | null => (v == null ? null : dayjs(v as any));

export const DatePicker: React.FC<DatePickerProps> & {
  RangePicker: typeof RangePicker;
} = ({ value, defaultValue, placeholder, disabled, allowClear = true, onChange, disabledDate, className, style }) => {
  const [inner, setInner] = React.useState<DateValue>(defaultValue ?? "");
  const current = value !== undefined ? value : inner;
  const strVal = toStr(current);

  const handleChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const v = e.target.value;
    const dj = v ? dayjs(v) : null;
    if (dj && disabledDate && disabledDate(dj)) return;
    if (value === undefined) setInner(v ? dj : "");
    onChange?.(dj, v);
  };

  return (
    <span className={[styles.datePicker, className ?? ""].join(" ")} style={style}>
      <input
        type="date"
        className={styles.datePickerInput}
        value={strVal}
        placeholder={placeholder}
        disabled={disabled}
        onChange={handleChange}
      />
      {allowClear && current && !disabled && (
        <button className={styles.datePickerClear} onClick={() => { if (value === undefined) setInner(""); onChange?.(null, ""); }}>✕</button>
      )}
    </span>
  );
};

export interface RangePickerProps {
  value?: [DateValue, DateValue];
  defaultValue?: [DateValue, DateValue];
  onChange?: (dates: [dayjs.Dayjs | null, dayjs.Dayjs | null] | null, dateStrings: [string, string]) => void;
  disabled?: boolean;
  disabledDate?: (current: dayjs.Dayjs) => boolean;
  className?: string;
  style?: React.CSSProperties;
}

export const RangePicker: React.FC<RangePickerProps> = ({
  value,
  defaultValue,
  onChange,
  disabled,
  className,
  style,
}) => {
  const [inner, setInner] = React.useState<[DateValue, DateValue]>(defaultValue ?? ["", ""]);
  const current = value !== undefined ? value : inner;

  const handle = (idx: 0 | 1) => (e: React.ChangeEvent<HTMLInputElement>) => {
    const v = e.target.value;
    const dj = v ? dayjs(v) : null;
    const next: [DateValue, DateValue] = [...current] as [DateValue, DateValue];
    next[idx] = v ? dj : "";
    if (value === undefined) setInner(next);
    onChange?.([toDayjs(next[0]), toDayjs(next[1])], [toStr(next[0]), toStr(next[1])]);
  };

  return (
    <span className={[styles.rangePicker, className ?? ""].join(" ")} style={style}>
      <input type="date" className={styles.datePickerInput} value={toStr(current[0])} disabled={disabled} onChange={handle(0)} />
      <span className={styles.rangePickerSep}>~</span>
      <input type="date" className={styles.datePickerInput} value={toStr(current[1])} disabled={disabled} onChange={handle(1)} />
    </span>
  );
};

DatePicker.RangePicker = RangePicker;
