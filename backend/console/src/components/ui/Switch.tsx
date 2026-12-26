import React from "react";
import styles from "./ui.module.less";

export interface SwitchProps {
  checked?: boolean;
  defaultChecked?: boolean;
  disabled?: boolean;
  loading?: boolean;
  checkedChildren?: React.ReactNode;
  unCheckedChildren?: React.ReactNode;
  size?: "small" | "default";
  onChange?: (checked: boolean, e: React.MouseEvent) => void;
  onClick?: (checked: boolean, e?: any) => void;
  className?: string;
  style?: React.CSSProperties;
  "aria-label"?: string;
}

export const Switch: React.FC<SwitchProps> = ({
  checked,
  defaultChecked,
  disabled,
  loading,
  size = "default",
  onChange,
  onClick,
  checkedChildren,
  unCheckedChildren,
  className,
  style,
  ...rest
}) => {
  const isControlled = checked !== undefined;
  const [inner, setInner] = React.useState(defaultChecked ?? false);
  const value = isControlled ? checked : inner;

  const handleClick = (e: React.MouseEvent) => {
    if (disabled || loading) return;
    const next = !value;
    if (!isControlled) setInner(next);
    onClick?.(next, e);
    onChange?.(next, e);
  };

  const cls = [
    styles.switch,
    "yanzhiti-switch",
    value ? styles.switchChecked : "",
    value ? "yanzhiti-switch-checked" : "yanzhiti-switch-unchecked",
    disabled ? styles.switchDisabled : "",
    disabled ? "yanzhiti-switch-disabled" : "",
    loading ? styles.switchLoading : "",
    size === "small" ? styles.switchSmall : "",
    className ?? "",
  ].join(" ");

  return (
    <button
      type="button"
      role="switch"
      aria-checked={value}
      disabled={disabled}
      className={cls}
      style={style}
      onClick={handleClick}
      {...rest}
    >
      <span className={styles.switchHandle} />
      {(checkedChildren || unCheckedChildren) && (
        <span className={`${styles.switchInner} yanzhiti-switch-inner`}>
          {value ? checkedChildren : unCheckedChildren}
        </span>
      )}
    </button>
  );
};
