import React from "react";
import styles from "./ui.module.less";

export interface RadioProps {
  value?: string | number;
  checked?: boolean;
  defaultChecked?: boolean;
  disabled?: boolean;
  loading?: boolean;
  onChange?: (e: { target: { value: any; checked: boolean } }) => void;
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}

export const Radio: React.FC<RadioProps> & {
  Group: typeof RadioGroup;
  Button: typeof Radio;
} = ({ value, checked, defaultChecked, disabled, onChange, className, style, children }) => {
  const isControlled = checked !== undefined;
  const [inner, setInner] = React.useState(defaultChecked ?? false);
  const isChecked = isControlled ? checked : inner;

  return (
    <label className={[styles.radioWrap, className ?? ""].join(" ")} style={style}>
      <input
        type="radio"
        className={styles.radioInput}
        checked={isChecked}
        disabled={disabled}
        value={value}
        onChange={(e: any) => {
          if (!isControlled) setInner(e.target.checked);
          onChange?.({ target: { value, checked: e.target.checked } });
        }}
      />
      <span className={styles.radioDot} />
      {children != null && <span className={styles.radioLabel}>{children}</span>}
    </label>
  );
};

export interface RadioGroupProps {
  value?: any;
  defaultValue?: any;
  disabled?: boolean;
  onChange?: (e: { target: { value: any } }) => void;
  options?: Array<{ label: React.ReactNode; value: any; disabled?: boolean }>;
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}

export const RadioGroup: React.FC<RadioGroupProps> = ({
  value,
  defaultValue,
  disabled,
  onChange,
  options,
  className,
  style,
  children,
}) => {
  const isControlled = value !== undefined;
  const [inner, setInner] = React.useState(defaultValue);
  const current = isControlled ? value : inner;

  const handleChange = (val: any) => {
    if (!isControlled) setInner(val);
    onChange?.({ target: { value: val } });
  };

  return (
    <div
      className={[styles.radioGroup, className ?? ""].join(" ")}
      style={style}
      role="radiogroup"
    >
      {options
        ? options.map((opt) => (
            <Radio
              key={String(opt.value)}
              value={opt.value}
              checked={current === opt.value}
              disabled={disabled || opt.disabled}
              onChange={() => handleChange(opt.value)}
            >
              {opt.label}
            </Radio>
          ))
        : React.Children.map(children, (child) => {
            if (!React.isValidElement(child)) return child;
            return React.cloneElement(child as React.ReactElement<any>, {
              checked: current === (child.props as any).value,
              onChange: () => handleChange((child.props as any).value),
              disabled: disabled || (child.props as any).disabled,
            });
          })}
    </div>
  );
};

Radio.Group = RadioGroup;
Radio.Button = Radio;
