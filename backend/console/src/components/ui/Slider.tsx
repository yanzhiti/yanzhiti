import React from "react";
import styles from "./ui.module.less";

export interface SliderProps {
  value?: number;
  defaultValue?: number;
  min?: number;
  max?: number;
  step?: number;
  disabled?: boolean;
  range?: boolean;
  vertical?: boolean;
  onChange?: (value: any) => void;
  onChangeComplete?: (value: any) => void;
  marks?: Record<number, React.ReactNode>;
  tooltip?: { formatter?: (value: number) => React.ReactNode };
  className?: string;
  style?: React.CSSProperties;
}

export const Slider: React.FC<SliderProps> = ({
  value,
  defaultValue = 0,
  min = 0,
  max = 100,
  step = 1,
  disabled,
  onChange,
  className,
  style,
}) => {
  const isControlled = value !== undefined;
  const [inner, setInner] = React.useState(defaultValue);
  const current = isControlled ? value! : inner;
  const pct = ((current as number) - min) / (max - min) * 100;

  const handle = (e: React.ChangeEvent<HTMLInputElement>) => {
    const v = Number(e.target.value);
    if (!isControlled) setInner(v);
    onChange?.(v);
  };

  return (
    <div className={[styles.slider, disabled ? styles.sliderDisabled : "", className ?? ""].join(" ")} style={style}>
      <div className={styles.sliderRail} />
      <div className={styles.sliderTrack} style={{ width: `${pct}%` }} />
      <div className={styles.sliderHandle} style={{ left: `${pct}%` }} />
      <input
        type="range"
        className={styles.sliderInput}
        value={current as number}
        min={min}
        max={max}
        step={step}
        disabled={disabled}
        onChange={handle}
      />
    </div>
  );
};
