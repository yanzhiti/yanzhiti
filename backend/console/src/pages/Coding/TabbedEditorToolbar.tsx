import { useTranslation } from "react-i18next";
import {
  Check,
  Code2,
  Eye,
  GitCompareArrows,
  MessageSquarePlus,
  RotateCcw,
  Save,
} from "lucide-react";
import { Tooltip } from "@/components/ui";
import type { EditorTab } from "../../stores/codingTabsStore";
import styles from "./TabbedEditor.module.less";

interface TabbedEditorToolbarProps {
  activeTab: EditorTab | null;
  activeDiff?: { original: string; modified: string };
  activeIsPreviewable: boolean;
  activeInPreview: boolean;
  hasSelection: boolean;
  saving: boolean;
  onKeep: () => void;
  onUndo: () => void;
  onCopyToChat: () => void;
  onSave: () => void;
  onTogglePreview: () => void;
}

export function TabbedEditorToolbar({
  activeTab,
  activeDiff,
  activeIsPreviewable,
  activeInPreview,
  hasSelection,
  saving,
  onKeep,
  onUndo,
  onCopyToChat,
  onSave,
  onTogglePreview,
}: TabbedEditorToolbarProps) {
  const { t } = useTranslation();

  return (
    <div className={styles.toolbar}>
      <span className={styles.fileName}>
        {activeTab ? activeTab.path : ""}
      </span>

      {activeDiff ? (
        /* Diff mode: show global Keep all / Undo all */
        <div className={styles.diffActions}>
          <span className={styles.diffLabel}>
            <GitCompareArrows size={12} />
            {t("coding.diff.agentChanged")}
          </span>
          <Tooltip title={t("coding.diff.keepAllTooltip")}>
            <button
              type="button"
              className={`${styles.iconBtn} ${styles.keepBtn}`}
              onClick={onKeep}
            >
              <Check size={13} />
              {t("coding.diff.keepAll")}
            </button>
          </Tooltip>
          <Tooltip title={t("coding.diff.undoAllTooltip")}>
            <button
              type="button"
              className={`${styles.iconBtn} ${styles.undoBtn}`}
              onClick={() => void onUndo()}
            >
              <RotateCcw size={13} />
              {t("coding.diff.undoAll")}
            </button>
          </Tooltip>
        </div>
      ) : (
        /* Normal mode: Preview toggle + Copy-to-Chat + Save */
        <div className={styles.toolbarRight}>
          {activeIsPreviewable && (
            <Tooltip
              title={activeInPreview ? t("coding.preview.switchToCode") : t("coding.preview.openPreview")}
            >
              <button
                type="button"
                className={`${styles.iconBtn} ${
                  activeInPreview ? styles.previewActiveBtn : ""
                }`}
                onClick={onTogglePreview}
              >
                {activeInPreview ? <Code2 size={13} /> : <Eye size={13} />}
              </button>
            </Tooltip>
          )}
          {!activeInPreview && (
            <>
              <Tooltip
                title={
                  hasSelection
                    ? t("coding.copySelectionToChat")
                    : t("coding.copyFileToChat")
                }
              >
                <button
                  type="button"
                  className={styles.iconBtn}
                  onClick={onCopyToChat}
                  disabled={!activeTab}
                >
                  <MessageSquarePlus size={13} />
                </button>
              </Tooltip>
              <Tooltip title={t("coding.saveShortcut")}>
                <button
                  type="button"
                  className={styles.iconBtn}
                  onClick={onSave}
                  disabled={saving || !activeTab?.dirty}
                >
                  <Save size={13} />
                </button>
              </Tooltip>
            </>
          )}
        </div>
      )}
    </div>
  );
}