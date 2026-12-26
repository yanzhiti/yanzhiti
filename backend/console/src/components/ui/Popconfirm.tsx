import React, { useState, useRef, useEffect, cloneElement } from "react";
import { createPortal } from "react-dom";
import { Button } from "./Button";
import styles from "./ui.module.less";

export interface PopconfirmProps {
  title: React.ReactNode;
  description?: React.ReactNode;
  onConfirm?: (e?: any) => void | Promise<void>;
  onCancel?: (e?: any) => void;
  okText?: string;
  cancelText?: string;
  okButtonProps?: Record<string, any>;
  cancelButtonProps?: Record<string, any>;
  disabled?: boolean;
  okType?: "danger" | "primary";
  icon?: React.ReactNode;
  placement?: "top" | "bottom" | "left" | "right" | "topLeft" | "topRight" | "bottomLeft" | "bottomRight" | "topCenter" | "bottomCenter";
  open?: boolean;
  children: React.ReactElement;
  className?: string;
}

export const Popconfirm: React.FC<PopconfirmProps> = ({
  title,
  description,
  onConfirm,
  onCancel,
  okText = "确定",
  cancelText = "取消",
  okButtonProps: _okButtonProps,
  cancelButtonProps: _cancelButtonProps,
  disabled = false,
  okType = "primary",
  icon,
  placement = "top",
  open: controlledOpen,
  children,
  className,
}) => {
  const [innerOpen, setInnerOpen] = useState(false);
  const wrapRef = useRef<HTMLSpanElement>(null);
  const popRef = useRef<HTMLDivElement>(null);
  const [popPos, setPopPos] = useState<{ top: number; left: number }>({ top: 0, left: 0 });
  const isOpen = controlledOpen ?? innerOpen;

  /* 计算弹出层在body中的fixed定位坐标 — 使用popup真实尺寸 + 视口翻转 */
  const updatePopPos = () => {
    if (!wrapRef.current) return;
    const rect = wrapRef.current.getBoundingClientRect();
    const popW = popRef.current?.offsetWidth ?? 220;
    const popH = popRef.current?.offsetHeight ?? 100;
    const gap = 8;

    /* 视口空间检测 */
    const spaceBelow = window.innerHeight - rect.bottom - gap;
    const spaceAbove = rect.top - gap;
    const spaceLeft = rect.left - gap;
    const spaceRight = window.innerWidth - rect.right - gap;

    /* 确定有效placement：空间不足时自动翻转方向 */
    let effective = placement;
    if (placement.startsWith("top") && spaceAbove < popH && spaceBelow > spaceAbove) {
      effective = placement.replace(/^top/, "bottom") as typeof placement;
    } else if (placement.startsWith("bottom") && spaceBelow < popH && spaceAbove > spaceBelow) {
      effective = placement.replace(/^bottom/, "top") as typeof placement;
    } else if (placement === "left" && spaceLeft < popW && spaceRight > spaceLeft) {
      effective = "right";
    } else if (placement === "right" && spaceRight < popW && spaceLeft > spaceRight) {
      effective = "left";
    }

    /* 根据有效placement统一计算坐标 */
    let top: number, left: number;
    switch (effective) {
      case "top":
      case "topCenter":
        top = rect.top - popH - gap;
        left = rect.left + rect.width / 2 - popW / 2;
        break;
      case "topLeft":
        top = rect.top - popH - gap;
        left = rect.left;
        break;
      case "topRight":
        top = rect.top - popH - gap;
        left = rect.right - popW;
        break;
      case "bottom":
      case "bottomCenter":
        top = rect.bottom + gap;
        left = rect.left + rect.width / 2 - popW / 2;
        break;
      case "bottomLeft":
        top = rect.bottom + gap;
        left = rect.left;
        break;
      case "bottomRight":
        top = rect.bottom + gap;
        left = rect.right - popW;
        break;
      case "left":
        top = rect.top + rect.height / 2 - popH / 2;
        left = rect.left - popW - gap;
        break;
      case "right":
        top = rect.top + rect.height / 2 - popH / 2;
        left = rect.right + gap;
        break;
      default:
        top = rect.bottom + gap;
        left = rect.left;
        break;
    }
    setPopPos({ top, left });
  };

  useEffect(() => {
    if (isOpen) {
      updatePopPos();
      /* 首次渲染后 popup 才有真实尺寸，需二次校准 */
      const raf = requestAnimationFrame(updatePopPos);
      return () => cancelAnimationFrame(raf);
    }
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen) return;
    const onScroll = () => updatePopPos();
    const onResize = () => updatePopPos();
    window.addEventListener("scroll", onScroll, true);
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("scroll", onScroll, true);
      window.removeEventListener("resize", onResize);
    };
  }, [isOpen]);

  useEffect(() => {
    if (!isOpen) return;
    const handler = (e: MouseEvent) => {
      const inTrigger = wrapRef.current?.contains(e.target as Node);
      const inPopup = popRef.current?.contains(e.target as Node);
      if (!inTrigger && !inPopup) {
        /* 受控模式：仅通知父组件；非受控模式：直接关闭 */
        if (controlledOpen !== undefined) {
          onCancel?.();
        } else {
          setInnerOpen(false);
        }
      }
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [isOpen, controlledOpen, onCancel]);

  const handleConfirm = async () => {
    await onConfirm?.();
    setInnerOpen(false);
  };

  const child = cloneElement(children, {
    onClick: (e: React.MouseEvent) => {
      children.props.onClick?.(e);
      if (!disabled) setInnerOpen(true);
    },
    disabled: disabled || children.props.disabled,
  });

  const popClasses = [
    styles.popconfirmPop,
    className ?? "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <span className={styles.popconfirmWrap} ref={wrapRef}>
      {child}
      {isOpen && createPortal(
        <div
          ref={popRef}
          className={popClasses}
          role="dialog"
          style={{ position: "fixed", top: popPos.top, left: popPos.left, zIndex: 1060 }}
        >
          <div className={styles.popconfirmInner}>
            {icon && <span className={styles.popconfirmIcon}>{icon}</span>}
            <div className={styles.popconfirmBody}>
              <div className={styles.popconfirmTitle}>{title}</div>
              {description && (
                <div className={styles.popconfirmDesc}>{description}</div>
              )}
            </div>
          </div>
          <div className={styles.popconfirmFooter}>
            <Button size="small" onClick={() => { setInnerOpen(false); onCancel?.(); }}>
              {cancelText}
            </Button>
            <Button
              size="small"
              type="primary"
              danger={okType === "danger"}
              onClick={handleConfirm}
            >
              {okText}
            </Button>
          </div>
        </div>,
        document.body,
      )}
    </span>
  );
};

Popconfirm.displayName = "YanzhitiPopconfirm";
