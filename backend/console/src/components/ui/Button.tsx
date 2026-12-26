import React from "react";
import styles from "./ui.module.less";
import { Tooltip, TooltipPlacement } from "./Tooltip";

export type ButtonType =
  | "primary"
  | "default"
  | "text"
  | "dashed"
  | "link"
  | "primaryLess"
  | "textCompact";
export type ButtonSize = "small" | "middle" | "large";
export type ButtonHtmlType = "button" | "submit" | "reset";

export interface ButtonProps
  extends Omit<React.ButtonHTMLAttributes<HTMLButtonElement>, "type"> {
  type?: ButtonType;
  size?: ButtonSize;
  icon?: React.ReactNode;
  loading?: boolean;
  disabled?: boolean;
  danger?: boolean;
  block?: boolean;
  bordered?: boolean;
  ghost?: boolean;
  htmlType?: ButtonHtmlType;
  onClick?: (e?: any) => void;
  children?: React.ReactNode;
  /** 悬停提示文本。未传时自动回退到 title / aria-label，三者皆无则不显示提示。 */
  tooltip?: React.ReactNode;
  /** Tooltip 出现位置，默认 top。 */
  tooltipPlacement?: TooltipPlacement;
}

const SIZE_CLASS: Record<ButtonSize, string> = {
  small: styles.btnSmall,
  middle: styles.btnMiddle,
  large: styles.btnLarge,
};

const TYPE_CLASS: Record<ButtonType, string> = {
  primary: styles.btnPrimary,
  default: styles.btnDefault,
  text: styles.btnText,
  dashed: styles.btnDashed,
  link: styles.btnLink,
  primaryLess: styles.btnPrimaryLess,
  textCompact: styles.btnTextCompact,
};

export const Button: React.FC<ButtonProps> = ({
  type = "default",
  size = "middle",
  icon,
  loading = false,
  disabled = false,
  danger = false,
  block = false,
  bordered,
  ghost,
  htmlType = "button",
  onClick,
  className,
  children,
  tooltip,
  tooltipPlacement = "top",
  ...rest
}) => {
  const classes = [
    styles.btn,
    TYPE_CLASS[type],
    SIZE_CLASS[size],
    danger ? styles.btnDanger : "",
    block ? styles.btnBlock : "",
    loading ? styles.btnLoading : "",
    className ?? "",
  ]
    .filter(Boolean)
    .join(" ");

  const isDisabled = disabled || loading;

  // tooltip 优先使用显式 tooltip，否则回退到 title / aria-label，保证所有按钮都能有提示
  const tooltipText = tooltip ?? rest.title ?? rest["aria-label"];

  const buttonEl = (
    <button
      type={htmlType}
      className={classes}
      disabled={isDisabled}
      onClick={onClick}
      {...rest}
    >
      {loading && <span className={styles.btnSpinner} aria-hidden />}
      {!loading && icon && <span className={styles.btnIcon}>{icon}</span>}
      {children != null && <span className={styles.btnContent}>{children}</span>}
    </button>
  );

  if (tooltipText == null || tooltipText === "") {
    return buttonEl;
  }

  return (
    <Tooltip title={tooltipText} placement={tooltipPlacement}>
      {buttonEl}
    </Tooltip>
  );
};

Button.displayName = "YanzhitiButton";
