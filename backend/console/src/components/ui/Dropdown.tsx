import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Button as AntdButton } from "./Button";
import { MenuDataItem } from "./Menu";
import styles from "./ui.module.less";

export interface MenuInfo {
  key: string;
  keyPath: string[];
  item: React.ReactNode;
}

export interface DropdownProps {
  menu?: {
    items?: MenuDataItem[];
    onClick?: (info: MenuInfo) => void;
    selectedKeys?: string[];
  };
  overlay?: React.ReactNode;
  trigger?: Array<"click" | "hover" | "contextMenu">;
  placement?:
    | "bottomLeft"
    | "bottomRight"
    | "topLeft"
    | "topRight"
    | "bottomCenter"
    | "topCenter";
  disabled?: boolean;
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  classNames?: { root?: string };
  popupRender?: (menu: React.ReactNode) => React.ReactNode;
  getPopupContainer?: (triggerNode: HTMLElement) => HTMLElement;
  overlayClassName?: string;
  overlayStyle?: React.CSSProperties;
  className?: string;
  children?: React.ReactNode;
}

function computePosition(
  rect: DOMRect,
  placement: string,
  popup: { width: number; height: number },
): { top: number; left: number } {
  const gap = 6;
  let top = rect.bottom + gap;
  let left = rect.left;

  switch (placement) {
    case "bottomLeft":
      top = rect.bottom + gap;
      left = rect.left;
      break;
    case "bottomRight":
      top = rect.bottom + gap;
      left = rect.right - popup.width;
      break;
    case "bottomCenter":
      top = rect.bottom + gap;
      left = rect.left + rect.width / 2 - popup.width / 2;
      break;
    case "topLeft":
      top = rect.top - popup.height - gap;
      left = rect.left;
      break;
    case "topRight":
      top = rect.top - popup.height - gap;
      left = rect.right - popup.width;
      break;
    case "topCenter":
      top = rect.top - popup.height - gap;
      left = rect.left + rect.width / 2 - popup.width / 2;
      break;
    default:
      top = rect.bottom + gap;
      left = rect.left;
  }

  const margin = 4;
  top = Math.max(margin, Math.min(top, window.innerHeight - popup.height - margin));
  left = Math.max(margin, Math.min(left, window.innerWidth - popup.width - margin));
  return { top, left };
}

export const Dropdown: React.FC<DropdownProps> & {
  Button: typeof AntdButton;
} = ({
  menu,
  overlay,
  trigger = ["hover"],
  placement = "bottomLeft",
  disabled,
  open: openProp,
  onOpenChange,
  className,
  popupRender,
  getPopupContainer,
  overlayClassName,
  overlayStyle,
  children,
}: DropdownProps) => {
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
  }, [open, placement, menu, overlay]);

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
  }, [open, onOpenChange, placement, menu, overlay]);

  const triggerOpen = trigger.includes("click");
  const triggerHover = trigger.includes("hover");

  const handleClick = () => {
    if (disabled || !triggerOpen) return;
    const next = !open;
    setOpen(next);
    onOpenChange?.(next);
  };

  const handleItemClick = (item: any) => {
    setOpen(false);
    onOpenChange?.(false);
    item.onClick?.({ key: item.key, keyPath: [item.key], item: item.label });
    menu?.onClick?.({ key: item.key, keyPath: [item.key], item: item.label });
  };

  const menuEl = menu ? (
    <div className={styles.dropdownMenu}>
      {menu.items?.map((it) => (
        <div
          key={it.key}
          className={[
            styles.dropdownMenuItem,
            it.disabled ? styles.dropdownMenuItemDisabled : "",
            it.danger ? styles.dropdownMenuItemDanger : "",
          ].join(" ")}
          onClick={() => !it.disabled && handleItemClick(it)}
        >
          {it.icon}
          <span>{it.label}</span>
        </div>
      ))}
    </div>
  ) : (
    overlay
  );

  const content = popupRender ? popupRender(menuEl) : menuEl;
  const container =
    (triggerRef.current && getPopupContainer?.(triggerRef.current)) || document.body;

  return (
    <>
      <span
        ref={triggerRef}
        className={[styles.dropdownWrap, className ?? ""].join(" ")}
        onClick={handleClick}
        onMouseEnter={triggerHover && !disabled ? () => { setOpen(true); onOpenChange?.(true); } : undefined}
        onMouseLeave={triggerHover && !disabled ? () => { setOpen(false); onOpenChange?.(false); } : undefined}
      >
        {children}
      </span>
      {open &&
        createPortal(
          <div
            ref={popupRef}
            className={[styles.dropdownMenu, overlayClassName ?? ""].join(" ")}
            style={{ position: "fixed", top: pos.top, left: pos.left, ...overlayStyle }}
          >
            {content}
          </div>,
          container,
        )}
    </>
  );
};

Dropdown.Button = AntdButton;
