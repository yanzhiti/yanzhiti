import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import styles from "./ui.module.less";

export interface PopoverProps {
  content?: React.ReactNode;
  title?: React.ReactNode;
  trigger?: "click" | "hover" | "focus";
  placement?: "top" | "bottom" | "left" | "right" | "topLeft" | "topRight" | "bottomLeft" | "bottomRight" | "rightTop" | "rightBottom";
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  visible?: boolean;
  overlayClassName?: string;
  overlayStyle?: React.CSSProperties;
  getPopupContainer?: (triggerNode: HTMLElement) => HTMLElement;
  classNames?: { root?: string };
  children?: React.ReactNode;
  className?: string;
}

function computePosition(
  rect: DOMRect,
  placement: string,
  popup: { width: number; height: number },
): { top: number; left: number } {
  const gap = 8;
  let top = rect.top;
  let left = rect.left;
  const horizCenter = rect.left + rect.width / 2 - popup.width / 2;
  const vertMiddle = rect.top + rect.height / 2 - popup.height / 2;

  switch (placement) {
    case "top":
      top = rect.top - popup.height - gap;
      left = horizCenter;
      break;
    case "topLeft":
      top = rect.top - popup.height - gap;
      left = rect.left;
      break;
    case "topRight":
      top = rect.top - popup.height - gap;
      left = rect.right - popup.width;
      break;
    case "bottom":
      top = rect.bottom + gap;
      left = horizCenter;
      break;
    case "bottomLeft":
      top = rect.bottom + gap;
      left = rect.left;
      break;
    case "bottomRight":
      top = rect.bottom + gap;
      left = rect.right - popup.width;
      break;
    case "left":
      top = vertMiddle;
      left = rect.left - popup.width - gap;
      break;
    case "leftTop":
      top = rect.top;
      left = rect.left - popup.width - gap;
      break;
    case "leftBottom":
      top = rect.bottom - popup.height;
      left = rect.left - popup.width - gap;
      break;
    case "right":
      top = vertMiddle;
      left = rect.right + gap;
      break;
    case "rightTop":
      top = rect.top;
      left = rect.right + gap;
      break;
    case "rightBottom":
      top = rect.bottom - popup.height;
      left = rect.right + gap;
      break;
    default:
      top = rect.bottom + gap;
      left = rect.left;
  }

  // Clamp into viewport
  const margin = 4;
  top = Math.max(margin, Math.min(top, window.innerHeight - popup.height - margin));
  left = Math.max(margin, Math.min(left, window.innerWidth - popup.width - margin));
  return { top, left };
}

export const Popover: React.FC<PopoverProps> = ({
  content,
  title,
  trigger = "click",
  placement = "top",
  open: openProp,
  onOpenChange,
  overlayStyle,
  overlayClassName,
  getPopupContainer,
  children,
  className,
}) => {
  const [open, setOpen] = useState(openProp ?? false);
  const triggerRef = useRef<HTMLSpanElement>(null);
  const popupRef = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ top: number; left: number }>({ top: -9999, left: -9999 });

  useEffect(() => {
    if (openProp !== undefined) setOpen(openProp);
  }, [openProp]);

  useLayoutEffect(() => {
    if (!open || !triggerRef.current || !popupRef.current) return;
    const rect = triggerRef.current.getBoundingClientRect();
    const { width, height } = popupRef.current.getBoundingClientRect();
    setPos(computePosition(rect, placement, { width, height }));
  }, [open, placement, content]);

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (
        triggerRef.current &&
        !triggerRef.current.contains(e.target as Node) &&
        popupRef.current &&
        !popupRef.current.contains(e.target as Node)
      ) {
        setOpen(false);
        onOpenChange?.(false);
      }
    };
    const onScrollResize = () => {
      if (triggerRef.current && popupRef.current) {
        const rect = triggerRef.current.getBoundingClientRect();
        const { width, height } = popupRef.current.getBoundingClientRect();
        setPos(computePosition(rect, placement, { width, height }));
      }
    };
    document.addEventListener("mousedown", onDoc);
    window.addEventListener("scroll", onScrollResize, true);
    window.addEventListener("resize", onScrollResize);
    return () => {
      document.removeEventListener("mousedown", onDoc);
      window.removeEventListener("scroll", onScrollResize, true);
      window.removeEventListener("resize", onScrollResize);
    };
  }, [open, onOpenChange, placement, content]);

  const triggerOpen = trigger === "click";
  const triggerHover = trigger === "hover";

  const toggle = () => {
    const next = !open;
    setOpen(next);
    onOpenChange?.(next);
  };

  const container =
    (triggerRef.current && getPopupContainer?.(triggerRef.current)) || document.body;

  return (
    <>
      <span
        ref={triggerRef}
        className={[styles.popoverWrap, className ?? ""].join(" ")}
        onClick={triggerOpen ? toggle : undefined}
        onMouseEnter={triggerHover ? () => { setOpen(true); onOpenChange?.(true); } : undefined}
        onMouseLeave={triggerHover ? () => { setOpen(false); onOpenChange?.(false); } : undefined}
      >
        {children}
      </span>
      {open &&
        createPortal(
          <div
            ref={popupRef}
            className={[styles.popover, overlayClassName ?? ""].join(" ")}
            style={{ position: "fixed", top: pos.top, left: pos.left, ...overlayStyle }}
          >
            {title && <div className={styles.popoverTitle}>{title}</div>}
            <div className={styles.popoverContent}>{content}</div>
          </div>,
          container,
        )}
    </>
  );
};
