import React from "react";
import styles from "./ui.module.less";

export type AlertType = "success" | "info" | "warning" | "error";

export interface AlertProps {
  type?: AlertType;
  message: React.ReactNode;
  description?: React.ReactNode;
  showIcon?: boolean;
  icon?: React.ReactNode;
  closable?: boolean;
  onClose?: () => void;
  action?: React.ReactNode;
  banner?: boolean;
  style?: React.CSSProperties;
  className?: string;
}

const ICON_MAP: Record<AlertType, string> = {
  success: "✓",
  info: "ℹ",
  warning: "!",
  error: "×",
};

export const Alert: React.FC<AlertProps> = ({
  type = "info",
  message,
  description,
  showIcon = false,
  icon,
  closable = false,
  onClose,
  action,
  banner = false,
  style,
  className,
}) => {
  const [closed, setClosed] = React.useState(false);
  if (closed) return null;

  const classes = [
    styles.alert,
    styles[`alert_${type}`],
    banner ? styles.alertBanner : "",
    className ?? "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className={classes} style={style} role="alert">
      {(showIcon || icon) && (
        <span className={styles.alertIcon}>{icon ?? ICON_MAP[type]}</span>
      )}
      <div className={styles.alertContent}>
        <div className={styles.alertMessage}>{message}</div>
        {description && <div className={styles.alertDescription}>{description}</div>}
      </div>
      {action && <div className={styles.alertAction}>{action}</div>}
      {closable && (
        <span
          className={styles.alertClose}
          onClick={() => {
            setClosed(true);
            onClose?.();
          }}
          role="button"
          aria-label="close"
        >
          ×
        </span>
      )}
    </div>
  );
};

Alert.displayName = "YanzhitiAlert";
