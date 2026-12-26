import { useTranslation } from "react-i18next";
import { GitCompareArrows, X } from "lucide-react";
import type { EditorTab } from "../../stores/codingTabsStore";
import styles from "./TabbedEditor.module.less";

interface TabbedEditorTabBarProps {
  tabs: EditorTab[];
  activeTabPath: string;
  pendingDiffs: Record<string, unknown>;
  onTabSelect: (path: string) => void;
  onTabClose: (path: string) => void;
}

const shortPath = (p: string) => p.split("/").slice(-2).join("/");

export function TabbedEditorTabBar({
  tabs,
  activeTabPath,
  pendingDiffs,
  onTabSelect,
  onTabClose,
}: TabbedEditorTabBarProps) {
  const { t } = useTranslation();

  return (
    <div className={styles.tabBar}>
      {tabs.map((tab) => {
        const active = tab.path === activeTabPath;
        const hasDiff = Boolean(pendingDiffs[tab.path]);
        return (
          <div
            key={tab.path}
            className={`${styles.tab} ${active ? styles.tabActive : ""} ${
              hasDiff ? styles.tabDiff : ""
            }`}
            onClick={() => onTabSelect(tab.path)}
            role="tab"
            tabIndex={0}
            onKeyDown={(e: any) => e.key === "Enter" && onTabSelect(tab.path)}
            title={tab.path}
          >
            {hasDiff ? (
              <GitCompareArrows size={11} className={styles.diffDot} />
            ) : tab.dirty ? (
              <span className={styles.dirtyDot} />
            ) : null}
            <span className={styles.tabName}>{shortPath(tab.path)}</span>
            <button
              type="button"
              className={styles.closeBtn}
              onClick={(e: any) => {
                e.stopPropagation();
                onTabClose(tab.path);
              }}
              aria-label={t("coding.closeTab")}
            >
              <X size={11} />
            </button>
          </div>
        );
      })}
    </div>
  );
}