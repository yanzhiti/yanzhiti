/**
 * BottomPanel – container for the bottom panel area with tabs for
 * Terminal and Preview.
 *
 * Features:
 *   • Tab bar: Terminal, Preview tabs
 *   • Each tab shows its corresponding component
 *   • Collapsible: click the tab bar toggle to collapse
 *   • Default height: 200px, resizable by dragging the top edge
 *   • Show/hide controlled by parent via `open` and `onToggle` props
 *   • activeTab state: "terminal" | "preview"
 *   • Drag handle at the top edge for resizing
 *   • Dark mode support
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { ChevronDown, ChevronUp, Terminal, Play } from "lucide-react";
import TerminalPanel from "./TerminalPanel";
import PreviewPanel from "./PreviewPanel";
import styles from "./BottomPanel.module.less";

type TabKey = "terminal" | "preview";

interface BottomPanelProps {
  open: boolean;
  activeTab?: TabKey;
  onActiveTabChange?: (tab: TabKey) => void;
  onToggle: () => void;
}

const DEFAULT_HEIGHT = 200;
const MIN_HEIGHT = 100;
const MAX_HEIGHT = 600;

export default function BottomPanel({
  open,
  activeTab: externalTab,
  onActiveTabChange,
  onToggle,
}: BottomPanelProps) {
  const [internalTab, setInternalTab] = useState<TabKey>("terminal");
  const activeTab = externalTab ?? internalTab;
  const setActiveTab = onActiveTabChange ?? setInternalTab;
  const [height, setHeight] = useState(DEFAULT_HEIGHT);
  const [dragging, setDragging] = useState(false);
  const dragStartY = useRef(0);
  const dragStartHeight = useRef(0);

  // ---- Drag to resize ------------------------------------------------------
  const handleDragStart = useCallback(
    (e: React.MouseEvent) => {
      e.preventDefault();
      setDragging(true);
      dragStartY.current = e.clientY;
      dragStartHeight.current = height;
    },
    [height],
  );

  useEffect(() => {
    if (!dragging) return;

    const handleMouseMove = (e: MouseEvent) => {
      const delta = dragStartY.current - e.clientY;
      const newHeight = Math.max(
        MIN_HEIGHT,
        Math.min(MAX_HEIGHT, dragStartHeight.current + delta),
      );
      setHeight(newHeight);
    };

    const handleMouseUp = () => {
      setDragging(false);
    };

    document.addEventListener("mousemove", handleMouseMove);
    document.addEventListener("mouseup", handleMouseUp);
    return () => {
      document.removeEventListener("mousemove", handleMouseMove);
      document.removeEventListener("mouseup", handleMouseUp);
    };
  }, [dragging]);

  // ---- Tab click handler ---------------------------------------------------
  const handleTabClick = useCallback(
    (tab: TabKey) => {
      if (!open) {
        onToggle();
      }
      setActiveTab(tab);
    },
    [open, onToggle],
  );

  // ---- Render --------------------------------------------------------------
  return (
    <div
      className={`${styles.bottomPanel} ${!open ? styles.collapsed : ""}`}
      style={{ height: open ? height : 28 }}
    >
      {/* Drag handle */}
      {open && (
        <div
          className={styles.dragHandle}
          onMouseDown={handleDragStart}
          data-active={dragging}
        />
      )}

      {/* Tab bar */}
      <div className={styles.tabBar}>
        <button
          type="button"
          className={`${styles.tabBtn} ${
            activeTab === "terminal" && open ? styles.tabBtnActive : ""
          }`}
          onClick={() => handleTabClick("terminal")}
        >
          <Terminal size={12} />
          Terminal
        </button>
        <button
          type="button"
          className={`${styles.tabBtn} ${
            activeTab === "preview" && open ? styles.tabBtnActive : ""
          }`}
          onClick={() => handleTabClick("preview")}
        >
          <Play size={12} />
          Preview
        </button>

        <div className={styles.tabSpacer} />

        <button
          type="button"
          className={styles.toggleBtn}
          onClick={onToggle}
          title={open ? "Collapse panel" : "Expand panel"}
        >
          {open ? <ChevronDown size={13} /> : <ChevronUp size={13} />}
        </button>
      </div>

      {/* Content */}
      {open && (
        <div className={styles.content}>
          {activeTab === "terminal" && <TerminalPanel />}
          {activeTab === "preview" && <PreviewPanel />}
        </div>
      )}
    </div>
  );
}
