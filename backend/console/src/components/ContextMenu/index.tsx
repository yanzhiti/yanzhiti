import React, { useCallback, useState } from "react";

export interface ContextMenuItem {
  key: string;
  label: string;
  onClick?: () => void;
  danger?: boolean;
  disabled?: boolean;
  divider?: boolean;
  icon?: React.ReactNode;
}

interface ContextMenuProps {
  visible: boolean;
  x: number;
  y: number;
  items: ContextMenuItem[];
  onClose: () => void;
}

export const ContextMenu: React.FC<ContextMenuProps> = ({
  visible,
  x,
  y,
  items,
  onClose,
}) => {
  if (!visible) return null;

  // Clamp to viewport
  const MENU_WIDTH = 180;
  const MENU_ITEM_HEIGHT = 32;
  const adjustedX = Math.max(8, Math.min(x, window.innerWidth - MENU_WIDTH - 8));
  const adjustedY = Math.max(8, Math.min(y, window.innerHeight - items.length * MENU_ITEM_HEIGHT - 8));

  return (
    <>
      <div
        onClick={onClose}
        onContextMenu={(e: any) => {
          e.preventDefault();
          onClose();
        }}
        style={{
          position: "fixed",
          inset: 0,
          zIndex: 9998,
        }}
      />
      <div
        role="menu"
        style={{
          position: "fixed",
          top: adjustedY,
          left: adjustedX,
          zIndex: 9999,
          background: "#fff",
          borderRadius: 6,
          boxShadow:
            "0 6px 16px 0 rgba(0, 0, 0, 0.08), 0 3px 6px -4px rgba(0, 0, 0, 0.12), 0 9px 28px 8px rgba(0, 0, 0, 0.05)",
          padding: "4px 0",
          minWidth: MENU_WIDTH,
        }}
      >
        {items.map((item: any) =>
          item.divider ? (
            <div
              key={item.key}
              style={{
                height: 1,
                background: "rgba(0, 0, 0, 0.06)",
                margin: "4px 0",
              }}
            />
          ) : (
            <div
              key={item.key}
              role="menuitem"
              onClick={() => {
                if (item.disabled) return;
                item.onClick?.();
                onClose();
              }}
              style={{
                padding: "6px 12px",
                fontSize: 14,
                cursor: item.disabled ? "not-allowed" : "pointer",
                color: item.danger ? "#ff4d4f" : "rgba(0, 0, 0, 0.88)",
                opacity: item.disabled ? 0.45 : 1,
                display: "flex",
                alignItems: "center",
                gap: 8,
                transition: "background 0.1s",
              }}
              onMouseEnter={(e: any) => {
                if (item.disabled) return;
                (e.currentTarget as HTMLDivElement).style.background =
                  "rgba(0, 0, 0, 0.04)";
              }}
              onMouseLeave={(e: any) => {
                (e.currentTarget as HTMLDivElement).style.background = "transparent";
              }}
            >
              {item.icon && <span>{item.icon}</span>}
              <span>{item.label}</span>
            </div>
          ),
        )}
      </div>
    </>
  );
};

export function useContextMenu() {
  const [state, setState] = useState<{
    visible: boolean;
    x: number;
    y: number;
  }>({ visible: false, x: 0, y: 0 });

  const show = useCallback((event: React.MouseEvent | MouseEvent) => {
    event.preventDefault();
    setState({
      visible: true,
      x: (event as any).clientX,
      y: (event as any).clientY,
    });
  }, []);

  const hide = useCallback(() => {
    setState((prev) => ({ ...prev, visible: false }));
  }, []);

  return { ...state, show, hide };
}

export default ContextMenu;