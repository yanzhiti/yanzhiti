import Editor, { DiffEditor, type Monaco, type DiffOnMount } from "@monaco-editor/react";
import type { editor as MonacoEditor } from "monaco-editor";
import type { Hunk } from "./TabbedEditor.helpers";
import { getLanguage } from "./TabbedEditor.helpers";
import FilePreview from "./FilePreview";
import { TabbedEditorHunkWidgets } from "./TabbedEditorHunkWidgets";
import type { EditorTab } from "../../stores/codingTabsStore";
import styles from "./TabbedEditor.module.less";

interface HunkOverlay {
  zoneId: string;
  change: MonacoEditor.ILineChange;
  top: number;
}

interface TabbedEditorContentProps {
  activeTab: EditorTab | null;
  activeTabPath: string;
  activeDiff?: { original: string; modified: string };
  activeInPreview: boolean;
  isDark: boolean;
  hunkOverlays: HunkOverlay[];
  onKeepHunk: (hunk: Hunk) => void;
  onUndoHunk: (hunk: Hunk) => void;
  onTabContentChange: (path: string, content: string) => void;
  onTabDirtyChange: (path: string, dirty: boolean) => void;
  handleBeforeMount: (monaco: Monaco) => void;
  handleMount: (editor: MonacoEditor.IStandaloneCodeEditor) => void;
  handleDiffMount: DiffOnMount;
}

export function TabbedEditorContent({
  activeTab,
  activeTabPath,
  activeDiff,
  activeInPreview,
  isDark,
  hunkOverlays,
  onKeepHunk,
  onUndoHunk,
  onTabContentChange,
  onTabDirtyChange,
  handleBeforeMount,
  handleMount,
  handleDiffMount,
}: TabbedEditorContentProps) {
  return (
    <div className={styles.editor}>
      {activeTab && activeInPreview ? (
        /* ── Preview mode (image / markdown / pdf / csv) ─────────────── */
        <FilePreview filePath={activeTab.path} content={activeTab.content} />
      ) : (
        activeTab &&
        (activeDiff ? (
          /* ── Inline diff view (VS Code "Copilot Edits" style) ─────── */
          <div className={styles.diffWrap}>
            <DiffEditor
              height="100%"
              original={activeDiff.original}
              modified={activeDiff.modified}
              language={getLanguage(activeTab.path)}
              theme={isDark ? "vs-dark" : "light"}
              beforeMount={handleBeforeMount}
              onMount={handleDiffMount}
              options={{
                renderSideBySide: false,
                readOnly: false,
                originalEditable: false,
                minimap: { enabled: false },
                fontSize: 13,
                lineNumbers: "on",
                scrollBeyondLastLine: false,
                wordWrap: "off",
                renderOverviewRuler: false,
              }}
            />
            <TabbedEditorHunkWidgets
              overlays={hunkOverlays}
              onKeepHunk={onKeepHunk}
              onUndoHunk={onUndoHunk}
            />
          </div>
        ) : (
          /* ── Normal editor ──────────────────────────────────────────── */
          <Editor
            height="100%"
            path={activeTab.path}
            defaultValue={activeTab.content}
            language={getLanguage(activeTab.path)}
            theme={isDark ? "vs-dark" : "light"}
            beforeMount={handleBeforeMount}
            onMount={handleMount}
            onChange={(v) => {
              onTabContentChange(activeTabPath, v ?? "");
              onTabDirtyChange(activeTabPath, true);
            }}
            options={{
              minimap: { enabled: false },
              fontSize: 13,
              lineNumbers: "on",
              scrollBeyondLastLine: false,
              wordWrap: "off",
              tabSize: 2,
              renderLineHighlight: "line",
              suggestOnTriggerCharacters: true,
              acceptSuggestionOnCommitCharacter: true,
              quickSuggestions: true,
              parameterHints: { enabled: true },
              hover: { enabled: "on" },
              gotoLocation: { multiple: "goto" },
            }}
          />
        ))
      )}
    </div>
  );
}