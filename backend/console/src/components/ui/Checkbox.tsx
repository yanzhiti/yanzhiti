import React from "react";
import styles from "./ui.module.less";

export type CheckboxValueType = string | number | boolean;

export interface CheckboxProps {
  checked?: boolean;
  defaultChecked?: boolean;
  disabled?: boolean;
  indeterminate?: boolean;
  value?: CheckboxValueType;
  loading?: boolean;
  onClick?: React.MouseEventHandler;
  onChange?: (checked: boolean, e?: React.MouseEvent | React.KeyboardEvent) => void;
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}

export const Checkbox: React.FC<CheckboxProps> & {
  Group: typeof CheckboxGroup;
} = ({
  checked,
  defaultChecked,
  disabled,
  indeterminate,
  value,
  onChange,
  className,
  style,
  children,
}) => {
  const isControlled = checked !== undefined;
  const [inner, setInner] = React.useState(defaultChecked ?? false);
  const isChecked = isControlled ? checked : inner;

  return (
    <label className={[styles.checkboxWrap, className ?? ""].join(" ")} style={style}>
      <input
        type="checkbox"
        className={styles.checkboxInput}
        checked={isChecked}
        disabled={disabled}
        value={value as any}
        onChange={(e: any) => {
          if (!isControlled) setInner(e.target.checked);
          onChange?.(e.target.checked, e as any);
        }}
      />
      <span
        className={[
          styles.checkboxBox,
          isChecked ? styles.checkboxChecked : "",
          indeterminate ? styles.checkboxIndeterminate : "",
        ].join(" ")}
      >
        {indeterminate ? "–" : isChecked ? "✓" : ""}
      </span>
      {children != null && <span className={styles.checkboxLabel}>{children}</span>}
    </label>
  );
};

export interface CheckboxGroupProps {
  value?: CheckboxValueType[];
  defaultValue?: CheckboxValueType[];
  disabled?: boolean;
  options?: Array<{ label: React.ReactNode; value: CheckboxValueType; disabled?: boolean }>;
  onChange?: (checkedValue: CheckboxValueType[]) => void;
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
}

export const CheckboxGroup: React.FC<CheckboxGroupProps> = ({
  value,
  defaultValue,
  disabled,
  options,
  onChange,
  className,
  style,
  children,
}) => {
  const isControlled = value !== undefined;
  const [inner, setInner] = React.useState<CheckboxValueType[]>(defaultValue ?? []);
  const current = isControlled ? value! : inner;

  const toggle = (val: CheckboxValueType, checked: boolean) => {
    const next = checked
      ? [...current, val]
      : current.filter((v) => v !== val);
    if (!isControlled) setInner(next);
    onChange?.(next);
  };

  return (
    <div className={[styles.checkboxGroup, className ?? ""].join(" ")} style={style}>
      {options
        ? options.map((opt) => (
            <Checkbox
              key={String(opt.value)}
              value={opt.value}
              checked={current.includes(opt.value)}
              disabled={disabled || opt.disabled}
              onChange={(checked: any) => toggle(opt.value, checked)}
            >
              {opt.label}
            </Checkbox>
          ))
        : React.Children.map(children, (child) => {
            if (!React.isValidElement(child)) return child;
            const v = (child.props as any).value;
            return React.cloneElement(child as React.ReactElement<any>, {
              checked: current.includes(v),
              disabled: disabled || (child.props as any).disabled,
              onChange: (e: any) => toggle(v, e.target.checked),
            });
          })}
    </div>
  );
};

Checkbox.Group = CheckboxGroup;
