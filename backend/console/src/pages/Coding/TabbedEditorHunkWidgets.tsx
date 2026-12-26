import { useTranslation } from "react-i18next";
import { Check, RotateCcw } from "lucide-react";
import type { editor as MonacoEditor } from "monaco-editor";
import styles from "./TabbedEditor.module.less";
import type { Hunk } from "./TabbedEditor.helpers";

interface HunkOverlay {
  zoneId: string;
  change: MonacoEditor.ILineChange;
  top: number;
}

interface TabbedEditorHunkWidgetsProps {
  overlays: HunkOverlay[];
  onKeepHunk: (hunk: Hunk) => void;
  onUndoHunk: (hunk: Hunk) => void;
}

export function TabbedEditorHunkWidgets({
  overlays,
  onKeepHunk,
  onUndoHunk,
}: TabbedEditorHunkWidgetsProps) {
  const { t } = useTranslation();

  return (
    <>
      {overlays.map((ov) => (
        <div
          key={ov.zoneId}
          className={styles.hunkWidget}
          style={{ top: ov.top }}
        >
          <button
            type="button"
            className={`${styles.hunkBtn} ${styles.hunkKeepBtn}`}
            onClick={() => onKeepHunk(ov.change)}
          >
            <Check size={11} style={{ marginRight: 4 }} />
            {t("coding.diff.keepHunk")}
          </button>
          <button
            type="button"
            className={`${styles.hunkBtn} ${styles.hunkUndoBtn}`}
            onClick={() => void onUndoHunk(ov.change)}
          >
            <RotateCcw size={11} style={{ marginRight: 4 }} />
            {t("coding.diff.undoHunk")}
          </button>
        </div>
      ))}
    </>
  );
}