import React from "react";
import ReactDOM from "react-dom";
import styles from "./ui.module.less";

export interface DrawerProps {
  open?: boolean;
  visible?: boolean;
  onClose?: (e: React.MouseEvent) => void;
  title?: React.ReactNode;
  width?: number | string;
  height?: number | string;
  placement?: "left" | "right" | "top" | "bottom";
  footer?: React.ReactNode;
  maskClosable?: boolean;
  mask?: boolean;
  closable?: boolean;
  destroyOnClose?: boolean;
  destroyOnHidden?: boolean;
  styles?: { body?: React.CSSProperties; header?: React.CSSProperties; mask?: React.CSSProperties };
  keyboard?: boolean;
  getContainer?: HTMLElement | (() => HTMLElement) | false;
  bodyStyle?: React.CSSProperties;
  drawerStyle?: React.CSSProperties;
  className?: string;
  style?: React.CSSProperties;
  children?: React.ReactNode;
  afterOpenChange?: (open: boolean) => void;
}

export const Drawer: React.FC<DrawerProps> = ({
  open,
  visible,
  onClose,
  title,
  width = 378,
  height = 378,
  placement = "right",
  footer,
  maskClosable = true,
  closable = true,
  destroyOnClose: _destroyOnClose,
  destroyOnHidden: _destroyOnHidden,
  getContainer = false,
  bodyStyle,
  drawerStyle,
  styles: stylesProp,
  className,
  style,
  children,
}) => {
  const isOpen = open ?? visible ?? false;

  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && isOpen) onClose?.(null as any);
    };
    if (isOpen) document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const content = (
    <div className={styles.drawerRoot} style={style}>
      <div className={styles.drawerMask} onClick={() => maskClosable && onClose?.(null as any)} />
      <div
        className={[styles.drawer, styles[`drawer${placement[0].toUpperCase()}${placement.slice(1)}`], className ?? ""].join(" ")}
        style={{
          width: placement === "left" || placement === "right" ? width : undefined,
          height: placement === "top" || placement === "bottom" ? height : undefined,
          ...drawerStyle,
        }}
      >
        {(title || closable) && (
          <div className={styles.drawerHeader}>
            <div className={styles.drawerTitle}>{title}</div>
            {closable && (
              <button
                className={styles.drawerClose}
                aria-label="Close"
                onClick={(e: any) => onClose?.(e)}
              >
                ✕
              </button>
            )}
          </div>
        )}
        <div className={styles.drawerBody} style={{ ...bodyStyle, ...(stylesProp?.body ?? {}) }}>
          {children}
        </div>
        {footer && <div className={styles.drawerFooter}>{footer}</div>}
      </div>
    </div>
  );

  if (getContainer === false) return content;
  const container = typeof getContainer === "function" ? getContainer() : getContainer;
  return ReactDOM.createPortal(content, container ?? document.body);
};
