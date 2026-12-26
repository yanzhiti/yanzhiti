import React, {
  useState,
  useEffect,
  useCallback,
  useRef,
} from "react";
import ReactDOM from "react-dom";
import { createRoot } from "react-dom/client";
import { Button, type ButtonProps } from "./Button";
import styles from "./ui.module.less";

export interface ModalProps {
  open?: boolean;
  visible?: boolean;
  title?: React.ReactNode;
  onOk?: (e: React.MouseEvent) => void | Promise<void>;
  onCancel?: (e: React.MouseEvent) => void;
  footer?: React.ReactNode | null;
  width?: number | string;
  centered?: boolean;
  maskClosable?: boolean;
  closable?: boolean;
  confirmLoading?: boolean;
  okText?: string;
  cancelText?: string;
  okButtonProps?: ButtonProps;
  cancelButtonProps?: ButtonProps;
  destroyOnHidden?: boolean;
  destroyOnClose?: boolean;
  keyboard?: boolean;
  zIndex?: number;
  className?: string;
  style?: React.CSSProperties;
  styles?: { body?: React.CSSProperties; header?: React.CSSProperties; mask?: React.CSSProperties; content?: React.CSSProperties };
  afterOpenChange?: (open: boolean) => void;
  content?: React.ReactNode;
  children?: React.ReactNode;
}

export const Modal: React.FC<ModalProps> & {
  confirm: (config: ModalStaticConfig) => void;
  error: (config: ModalStaticConfig) => void;
  warning: (config: ModalStaticConfig) => void;
  info: (config: ModalStaticConfig) => void;
} = ({
  open,
  visible,
  title,
  onOk,
  onCancel,
  footer,
  width = 520,
  centered = false,
  maskClosable = true,
  closable = true,
  confirmLoading = false,
  okText = "确定",
  cancelText = "取消",
  okButtonProps,
  cancelButtonProps,
  destroyOnHidden = false,
  destroyOnClose = false,
  keyboard = true,
  zIndex = 1000,
  className,
  style,
  styles: styleMap,
  afterOpenChange,
  children,
}) => {
  const isOpen = open ?? visible ?? false;
  const [mounted, setMounted] = useState(isOpen);
  const prevOpen = useRef(isOpen);

  // 控制挂载/卸载
  useEffect(() => {
    if (isOpen) {
      setMounted(true);
      afterOpenChange?.(true);
    } else {
      if (destroyOnHidden || destroyOnClose) {
        setMounted(false);
      }
      afterOpenChange?.(false);
    }
    prevOpen.current = isOpen;
  }, [isOpen, destroyOnHidden, destroyOnClose, afterOpenChange]);

  // ESC 关闭
  useEffect(() => {
    if (!isOpen || !keyboard) return;
    const handler = (e: KeyboardEvent) => {
      if (e.key === "Escape") handleCancel();
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [isOpen, keyboard]);

  const handleCancel = useCallback(
    (e?: React.MouseEvent) => {
      onCancel?.(e as React.MouseEvent);
    },
    [onCancel]
  );

  const handleOk = useCallback(
    (e: React.MouseEvent) => {
      onOk?.(e);
    },
    [onOk]
  );

  if (!mounted) return null;

  const defaultFooter = (
    <div className={styles.modalFooter}>
      <Button onClick={handleCancel} {...cancelButtonProps}>
        {cancelText}
      </Button>
      <Button type="primary" loading={confirmLoading} onClick={handleOk} {...okButtonProps}>
        {okText}
      </Button>
    </div>
  );

  const footerNode = footer === undefined ? defaultFooter : footer;

  const content = (
    <div
      className={styles.modalMask}
      style={{ zIndex, ...styleMap?.mask }}
      onClick={(e: any) => {
        if (maskClosable && e.target === e.currentTarget) handleCancel(e);
      }}
    >
      <div
        className={[styles.modalWrap, centered ? styles.modalCentered : ""].filter(Boolean).join(" ")}
        onClick={(e: any) => e.stopPropagation()}
      >
        <div
          className={[styles.modal, className].filter(Boolean).join(" ")}
          style={{ width, ...style }}
          role="dialog"
          aria-modal="true"
        >
          {(title !== null || closable) && (
            <div className={styles.modalHeader}>
              {title !== null && <div className={styles.modalTitle}>{title}</div>}
              {closable && (
                <span className={styles.modalClose} onClick={handleCancel} role="button" aria-label="close">
                  ×
                </span>
              )}
            </div>
          )}
          <div className={styles.modalBody} style={styleMap?.body}>
            {children}
          </div>
          {footerNode !== null && footerNode}
        </div>
      </div>
    </div>
  );

  return ReactDOM.createPortal(content, document.body);
};

Modal.displayName = "YanzhitiModal";

/* ── 静态方法 ── */
export interface ModalStaticConfig {
  title?: React.ReactNode;
  content?: React.ReactNode;
  okText?: string;
  cancelText?: string;
  okType?: "danger" | "primary";
  okButtonProps?: ButtonProps;
  centered?: boolean;
  width?: number | string;
  onOk?: () => void | Promise<void>;
  onCancel?: () => void;
  afterClose?: () => void;
  icon?: React.ReactNode;
}

const renderStatic = (
  type: "confirm" | "error" | "warning" | "info",
  config: ModalStaticConfig
) => {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);

  const close = () => {
    root.unmount();
    container.remove();
  };

  const handleOk = async () => {
    if (config.onOk) {
      try {
        await config.onOk();
      } catch {
        return;
      }
    }
    close();
  };

  const handleCancel = () => {
    config.onCancel?.();
    close();
  };

  const danger = config.okType === "danger";
  const typeClass =
    type === "error"
      ? styles.modalStaticError
      : type === "warning"
      ? styles.modalStaticWarning
      : styles.modalStaticInfo;

  root.render(
    <div className={styles.modalMask} style={{ zIndex: 1100 }}>
      <div className={[styles.modalWrap, styles.modalCentered].join(" ")}>
        <div className={styles.modal} style={{ width: config.width ?? 416 }} role="dialog" aria-modal="true">
          <div className={styles.modalBody} style={{ padding: "24px" }}>
            <div className={[styles.modalStaticRow, typeClass].filter(Boolean).join(" ")}>
              <div className={styles.modalStaticContent}>
                {config.title && <div className={styles.modalStaticTitle}>{config.title}</div>}
                <div className={styles.modalStaticDesc}>{config.content}</div>
              </div>
            </div>
          </div>
          <div className={styles.modalFooter}>
            <Button onClick={handleCancel}>{config.cancelText ?? "取消"}</Button>
            <Button
              type="primary"
              danger={danger}
              onClick={handleOk}
              {...config.okButtonProps}
            >
              {config.okText ?? "确定"}
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
};

Modal.confirm = (config) => renderStatic("confirm", config);
Modal.error = (config) => renderStatic("error", config);
Modal.warning = (config) => renderStatic("warning", config);
Modal.info = (config) => renderStatic("info", config);

// ── 供 App.useApp() 使用的实例 ──
export interface ModalInstance {
  confirm: (config: ModalStaticConfig) => void;
  error: (config: ModalStaticConfig) => void;
  warning: (config: ModalStaticConfig) => void;
  info: (config: ModalStaticConfig) => void;
}

export const modal: ModalInstance = {
  confirm: (config) => Modal.confirm(config),
  error: (config) => Modal.error(config),
  warning: (config) => Modal.warning(config),
  info: (config) => Modal.info(config),
};
