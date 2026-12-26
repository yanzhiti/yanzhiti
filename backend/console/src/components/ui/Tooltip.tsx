import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import styles from "./ui.module.less";

export type TooltipPlacement =
  | "top"
  | "bottom"
  | "left"
  | "right"
  | "topLeft"
  | "topRight"
  | "bottomLeft"
  | "bottomRight"
  | "leftTop"
  | "leftBottom"
  | "rightTop"
  | "rightBottom";

export interface TooltipProps {
  title: React.ReactNode;
  children: React.ReactNode;
  placement?: TooltipPlacement;
  /** 触发方式，默认 hover 显示 */
  trigger?: "hover" | "click" | "focus";
  /** 延迟显示/隐藏的毫秒数，默认 80ms */
  mouseEnterDelay?: number;
  mouseLeaveDelay?: number;
  /** 自定义 popover 容器，默认渲染到 body（脱离父级 overflow 裁剪与层级遮挡） */
  getPopupContainer?: (triggerNode: HTMLElement) => HTMLElement;
  overlayClassName?: string;
  overlayStyle?: React.CSSProperties;
  /**
   * 是否允许弹出层交互（如内嵌按钮/链接）。
   * - false（默认）：pointer-events: none，纯展示，不遮挡下方元素
   * - true：pointer-events: auto，鼠标可进入弹出层操作内容，离开后自动隐藏
   */
  interactive?: boolean;
}

/** 计算 popover 在视口中的 fixed 定位坐标，并自动收边避免溢出 */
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

  // 收边到视口内，避免被窗口边缘裁切
  const margin = 4;
  top = Math.max(margin, Math.min(top, window.innerHeight - popup.height - margin));
  left = Math.max(margin, Math.min(left, window.innerWidth - popup.width - margin));
  return { top, left };
}

export const Tooltip: React.FC<TooltipProps> = ({
  title,
  children,
  placement = "top",
  trigger = "hover",
  mouseEnterDelay = 80,
  mouseLeaveDelay = 80,
  getPopupContainer,
  overlayClassName,
  overlayStyle,
  interactive = false,
}) => {
  const [open, setOpen] = useState(false);
  const triggerRef = useRef<HTMLSpanElement>(null);
  const popupRef = useRef<HTMLDivElement>(null);
  const [pos, setPos] = useState<{ top: number; left: number }>({ top: -9999, left: -9999 });
  const enterTimer = useRef<ReturnType<typeof setTimeout>>();
  const leaveTimer = useRef<ReturnType<typeof setTimeout>>();

  const updatePos = () => {
    if (!triggerRef.current || !popupRef.current) return;
    const rect = triggerRef.current.getBoundingClientRect();
    const { width, height } = popupRef.current.getBoundingClientRect();
    setPos(computePosition(rect, placement, { width, height }));
  };

  // 显示后根据真实尺寸计算定位
  useLayoutEffect(() => {
    if (open) updatePos();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, placement]);

  // 滚动/缩放时跟随更新，避免 tooltip 与触发元素脱节
  useEffect(() => {
    if (!open) return;
    const onScrollResize = () => updatePos();
    window.addEventListener("scroll", onScrollResize, true);
    window.addEventListener("resize", onScrollResize);
    return () => {
      window.removeEventListener("scroll", onScrollResize, true);
      window.removeEventListener("resize", onScrollResize);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, placement]);

  const show = () => {
    if (leaveTimer.current) clearTimeout(leaveTimer.current);
    enterTimer.current = setTimeout(() => setOpen(true), mouseEnterDelay);
  };
  const hide = () => {
    if (enterTimer.current) clearTimeout(enterTimer.current);
    leaveTimer.current = setTimeout(() => setOpen(false), mouseLeaveDelay);
  };

  const placementClass =
    {
      top: styles.tooltipTop,
      bottom: styles.tooltipBottom,
      left: styles.tooltipLeft,
      right: styles.tooltipRight,
      topLeft: styles.tooltipTopLeft,
      topRight: styles.tooltipTopRight,
      bottomLeft: styles.tooltipBottomLeft,
      bottomRight: styles.tooltipBottomRight,
      leftTop: styles.tooltipLeftTop,
      leftBottom: styles.tooltipLeftBottom,
      rightTop: styles.tooltipRightTop,
      rightBottom: styles.tooltipRightBottom,
    }[placement] ?? styles.tooltipTop;

  const container =
    (triggerRef.current && getPopupContainer?.(triggerRef.current)) || document.body;

  const onFocus = trigger === "focus" ? () => setOpen(true) : undefined;
  const onBlur = trigger === "focus" ? () => setOpen(false) : undefined;

  return (
    <>
      <span
        ref={triggerRef}
        className={styles.tooltipWrap}
        onMouseEnter={trigger === "hover" ? show : undefined}
        onMouseLeave={trigger === "hover" ? hide : undefined}
        onFocus={onFocus}
        onBlur={onBlur}
        onClick={trigger === "click" ? () => setOpen((v) => !v) : undefined}
      >
        {children}
      </span>
      {open &&
        createPortal(
          <div
            ref={popupRef}
            className={[
              styles.tooltipPop,
              placementClass,
              interactive ? styles.tooltipPopInteractive : "",
              overlayClassName ?? "",
            ].join(" ")}
            style={{ position: "fixed", top: pos.top, left: pos.left, ...overlayStyle }}
            onMouseEnter={interactive && trigger === "hover" ? show : undefined}
            onMouseLeave={interactive && trigger === "hover" ? hide : undefined}
          >
            {title}
          </div>,
          container,
        )}
    </>
  );
};
