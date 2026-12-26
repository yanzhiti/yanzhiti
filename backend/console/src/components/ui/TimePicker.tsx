import React from "react";
import dayjs from "dayjs";
import styles from "./ui.module.less";

type TimeValue = string | dayjs.Dayjs | null;

export interface TimePickerProps {
  value?: TimeValue;
  defaultValue?: TimeValue;
  format?: string;
  placeholder?: string;
  disabled?: boolean;
  allowClear?: boolean;
  bordered?: boolean;
  minuteStep?: number;
  needConfirm?: boolean;
  onChange?: (time: dayjs.Dayjs | null, timeString: string) => void;
  className?: string;
  style?: React.CSSProperties;
}

const toStr = (v: TimeValue): string => (v == null ? "" : dayjs(v as any).format("HH:mm:ss"));
const toDayjs = (v: TimeValue): dayjs.Dayjs | null => (v == null ? null : dayjs(v as any));

export const TimePicker: React.FC<TimePickerProps> & {
  RangePicker: typeof TimeRangePicker;
} = ({ value, defaultValue, placeholder, disabled, allowClear = true, onChange, className, style }) => {
  const [inner, setInner] = React.useState<TimeValue>(defaultValue ?? "");
  const current = value !== undefined ? value : inner;
  const strVal = toStr(current);

  const handleChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const v = e.target.value;
    const dj = v ? dayjs(v, "HH:mm:ss") : null;
    if (value === undefined) setInner(v ? dj : "");
    onChange?.(dj, v);
  };

  return (
    <span className={[styles.timePicker, className ?? ""].join(" ")} style={style}>
      <input
        type="time"
        className={styles.timePickerInput}
        value={strVal}
        placeholder={placeholder}
        disabled={disabled}
        onChange={handleChange}
      />
      {allowClear && current && !disabled && (
        <button className={styles.timePickerClear} onClick={() => { if (value === undefined) setInner(""); onChange?.(null, ""); }}>✕</button>
      )}
    </span>
  );
};

export interface TimeRangePickerProps {
  value?: [TimeValue, TimeValue];
  defaultValue?: [TimeValue, TimeValue];
  onChange?: (times: [dayjs.Dayjs | null, dayjs.Dayjs | null] | null, timeStrings: [string, string]) => void;
  disabled?: boolean;
  className?: string;
  style?: React.CSSProperties;
}

export const TimeRangePicker: React.FC<TimeRangePickerProps> = ({
  value,
  defaultValue,
  onChange,
  disabled,
  className,
  style,
}) => {
  const [inner, setInner] = React.useState<[TimeValue, TimeValue]>(defaultValue ?? ["", ""]);
  const current = value !== undefined ? value : inner;
  const handle = (idx: 0 | 1) => (e: React.ChangeEvent<HTMLInputElement>) => {
    const v = e.target.value;
    const dj = v ? dayjs(v, "HH:mm:ss") : null;
    const next: [TimeValue, TimeValue] = [...current] as [TimeValue, TimeValue];
    next[idx] = v ? dj : "";
    if (value === undefined) setInner(next);
    onChange?.([toDayjs(next[0]), toDayjs(next[1])], [toStr(next[0]), toStr(next[1])]);
  };
  return (
    <span className={[styles.rangePicker, className ?? ""].join(" ")} style={style}>
      <input type="time" className={styles.timePickerInput} value={toStr(current[0])} disabled={disabled} onChange={handle(0)} />
      <span className={styles.rangePickerSep}>~</span>
      <input type="time" className={styles.timePickerInput} value={toStr(current[1])} disabled={disabled} onChange={handle(1)} />
    </span>
  );
};

TimePicker.RangePicker = TimeRangePicker;
