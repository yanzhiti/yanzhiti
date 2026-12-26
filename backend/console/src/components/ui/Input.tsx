import React, {
  forwardRef,
  useRef,
  useState,
  useImperativeHandle,
} from "react";
import styles from "./ui.module.less";

export interface InputProps
  extends Omit<
    React.InputHTMLAttributes<HTMLInputElement>,
    "size" | "prefix" | "onChange"
  > {
  value?: string;
  defaultValue?: string;
  size?: "small" | "middle" | "large";
  prefix?: React.ReactNode;
  suffix?: React.ReactNode;
  allowClear?: boolean;
  onPressEnter?: (e: React.KeyboardEvent<HTMLInputElement>) => void;
  status?: "error" | "warning";
  onChange?: (e: React.ChangeEvent<HTMLInputElement>) => void;
  onBlur?: (e: React.FocusEvent<HTMLInputElement>) => void;
  onClear?: () => void;
  autoComplete?: string;
  addonBefore?: React.ReactNode;
  addonAfter?: React.ReactNode;
  bordered?: boolean;
  hidden?: boolean;
  className?: string;
}

export interface InputRef {
  focus: () => void;
  blur: () => void;
  select: () => void;
}

const SIZE_CLASS = {
  small: styles.inputSmall,
  middle: styles.inputMiddle,
  large: styles.inputLarge,
};

export const Input: any = forwardRef<InputRef, InputProps>(
  (
    {
      value,
      defaultValue,
      size = "middle",
      prefix,
      suffix,
      allowClear = false,
      onPressEnter,
      status,
      disabled,
      className,
      onChange,
      addonBefore,
      addonAfter,
      ...rest
    },
    ref
  ) => {
    const innerRef = useRef<HTMLInputElement>(null);
    const [innerValue, setInnerValue] = useState(defaultValue ?? "");

    useImperativeHandle(ref, () => ({
      focus: () => innerRef.current?.focus(),
      blur: () => innerRef.current?.blur(),
      select: () => innerRef.current?.select(),
    }));

    const isControlled = value !== undefined;
    const currentValue = isControlled ? value : innerValue;

    const handleChange = (e: React.ChangeEvent<HTMLInputElement>) => {
      if (!isControlled) setInnerValue(e.target.value);
      onChange?.(e);
    };

    const handleClear = () => {
      if (!isControlled) setInnerValue("");
      const syntheticEvent = {
        target: { value: "" },
        currentTarget: { value: "" },
      } as React.ChangeEvent<HTMLInputElement>;
      onChange?.(syntheticEvent);
      innerRef.current?.focus();
    };

    const classes = [
      styles.inputWrap,
      SIZE_CLASS[size],
      disabled ? styles.inputDisabled : "",
      status ? (status === "error" ? styles.inputError : styles.inputWarning) : "",
      className ?? "",
    ]
      .filter(Boolean)
      .join(" ");

    return (
      <span className={classes}>
        {addonBefore && <span className={styles.inputAffix}>{addonBefore}</span>}
        {prefix && <span className={styles.inputAffix}>{prefix}</span>}
        <input
          ref={innerRef}
          className={styles.input}
          value={currentValue}
          disabled={disabled}
          onChange={handleChange}
          onKeyDown={(e: any) => {
            if (e.key === "Enter") onPressEnter?.(e);
          }}
          {...rest}
        />
        {allowClear && currentValue && (
          <span className={styles.inputClear} onClick={handleClear} role="button" aria-label="clear">
            ×
          </span>
        )}
        {suffix && <span className={styles.inputAffix}>{suffix}</span>}
        {addonAfter && <span className={styles.inputAffix}>{addonAfter}</span>}
      </span>
    );
  }
);

Input.displayName = "YanzhitiInput";

/* ── Input.Password ── */
export interface PasswordProps extends Omit<InputProps, "type"> {
  visibilityToggle?: boolean;
}

export const Password = forwardRef<InputRef, PasswordProps>(
  ({ visibilityToggle = true, ...rest }, ref) => {
    const [visible, setVisible] = useState(false);
    return (
      <Input
        ref={ref}
        type={visible ? "text" : "password"}
        suffix={
          visibilityToggle ? (
            <span
              className={styles.inputPwdToggle}
              onClick={() => setVisible((v) => !v)}
              role="button"
            >
              {visible ? "🙈" : "👁"}
            </span>
          ) : undefined
        }
        {...rest}
      />
    );
  }
);
Password.displayName = "YanzhitiInputPassword";

/* ── Input.TextArea ── */
export interface TextAreaProps
  extends Omit<
    React.TextareaHTMLAttributes<HTMLTextAreaElement>,
    "value" | "onChange" | "size"
  > {
  value?: string;
  defaultValue?: string;
  rows?: number;
  autoSize?: boolean | { minRows?: number; maxRows?: number };
  onChange?: (e: React.ChangeEvent<HTMLTextAreaElement>) => void;
  onPressEnter?: (e: React.KeyboardEvent<HTMLTextAreaElement>) => void;
  status?: "error" | "warning";
  className?: string;
}

export const TextArea = forwardRef<HTMLTextAreaElement, TextAreaProps>(
  (
    {
      value,
      defaultValue,
      rows = 3,
      autoSize,
      disabled,
      status,
      className,
      onChange,
      style,
      onInput,
      ...rest
    },
    ref
  ) => {
    const innerRef = useRef<HTMLTextAreaElement>(null);
    const [innerValue, setInnerValue] = useState(defaultValue ?? "");

    const isControlled = value !== undefined;
    const currentValue = isControlled ? value : innerValue;

    const handleChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
      if (!isControlled) setInnerValue(e.target.value);
      onChange?.(e);
    };

    const classes = [
      styles.textarea,
      disabled ? styles.inputDisabled : "",
      status ? (status === "error" ? styles.inputError : styles.inputWarning) : "",
      className ?? "",
    ]
      .filter(Boolean)
      .join(" ");

    return (
      <textarea
        ref={ref ?? innerRef}
        className={classes}
        value={currentValue}
        rows={rows}
        disabled={disabled}
        onChange={handleChange}
        style={{ ...(autoSize ? { resize: "none" } : {}), ...style }}
        {...rest}
      />
    );
  }
);
TextArea.displayName = "YanzhitiTextArea";

// 挂载子组件
(Input as any).Password = Password;
(Input as any).TextArea = TextArea;
