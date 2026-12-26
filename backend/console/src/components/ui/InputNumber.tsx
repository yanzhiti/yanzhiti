import React from "react";
import styles from "./ui.module.less";

export interface InputNumberProps {
  value?: number | null;
  defaultValue?: number;
  min?: number;
  max?: number;
  step?: number;
  disabled?: boolean;
  size?: "small" | "middle" | "large";
  precision?: number;
  onChange?: (value: number | null) => void;
  placeholder?: string;
  addonAfter?: React.ReactNode;
  onPressEnter?: (e: React.KeyboardEvent<HTMLInputElement>) => void;
  onBlur?: (e: React.FocusEvent<HTMLInputElement>) => void;
  className?: string;
  style?: React.CSSProperties;
}

export const InputNumber: React.FC<InputNumberProps> = ({
  value,
  defaultValue,
  min,
  max,
  step = 1,
  disabled,
  size = "middle",
  onChange,
  placeholder,
  className,
  style,
}) => {
  const isControlled = value !== undefined;
  const [inner, setInner] = React.useState<number | null>(defaultValue ?? null);
  const current = isControlled ? value! : inner;

  const clamp = (n: number) => {
    let v = n;
    if (min != null) v = Math.max(min, v);
    if (max != null) v = Math.min(max, v);
    return v;
  };

  const update = (v: number | null) => {
    if (!isControlled) setInner(v);
    onChange?.(v);
  };

  const handleInput = (e: React.ChangeEvent<HTMLInputElement>) => {
    const raw = e.target.value;
    if (raw === "") return update(null);
    const n = Number(raw);
    if (!Number.isNaN(n)) update(n);
  };

  const bump = (dir: 1 | -1) => {
    const base = current ?? 0;
    update(clamp(Number((base + dir * step).toFixed(10))));
  };

  return (
    <span className={[styles.inputNumber, styles[`inputNumberSize${size[0].toUpperCase()}${size.slice(1)}`], className ?? ""].join(" ")} style={style}>
      <button className={styles.inputNumberHandler} disabled={disabled || (max != null && current != null && current >= max)} onClick={() => bump(-1)}>−</button>
      <input
        type="number"
        className={styles.inputNumberInput}
        value={current ?? ""}
        placeholder={placeholder}
        disabled={disabled}
        min={min}
        max={max}
        step={step}
        onChange={handleInput}
      />
      <button className={styles.inputNumberHandler} disabled={disabled || (min != null && current != null && current <= min)} onClick={() => bump(1)}>+</button>
    </span>
  );
};
