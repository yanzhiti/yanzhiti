/**
 * TabbedEditor – multi-file Monaco editor with:
 *   • File tabs (close, dirty indicator, pending-diff indicator)
 *   • Monaco model-per-path (undo history & cursor persist on tab switch)
 *   • Inline Diff view when Agent modifies the open file:
 *       - Switches to DiffEditor (renderSideBySide: false → VS Code inline style)
 *       - Per-hunk "Keep"/"Undo" widgets + global "Keep all"/"Undo all"
 *   • Preview mode for images, Markdown, PDF, CSV (toggle per tab)
 *   • Toolbar "Copy to Chat" button injects `path:line[-line]` context
 *     into the Chat composer (raw Cmd/Ctrl+C still copies plain text)
 *   • Cmd/Ctrl+S to save
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  type Monaco,
  type DiffOnMount,
} from "@monaco-editor/react";
import type { editor as MonacoEditor } from "monaco-editor";
import {
  FileCode,
} from "lucide-react";
import { isPreviewable } from "./FilePreview";
import { workspaceApi } from "../../api/modules/workspace";
import { useWorkspaceWatch } from "../../hooks/useWorkspaceWatch";
import { useTheme } from "../../contexts/ThemeContext";
import { clearLastEditorCopy, setLastEditorCopy } from "./lastEditorCopy";
import {
  appendToChat,
  detectCopyMode,
  formatSelectionForChat,
  applyKeepHunk,
  applyUndoHunk,
  type Hunk,
} from "./TabbedEditor.helpers";
import {
  useCurrentDiffs,
  useCodingTabsStore,
  type EditorTab,
} from "../../stores/codingTabsStore";
import { useAgentStore } from "../../stores/agentStore";
import { TabbedEditorTabBar } from "./TabbedEditorTabBar";
import { TabbedEditorToolbar } from "./TabbedEditorToolbar";
import { TabbedEditorContent } from "./TabbedEditorContent";
import styles from "./TabbedEditor.module.less";

// ---------------------------------------------------------------------------
// Types
// ---------------------------------------------------------------------------

export type { EditorTab };

interface TabbedEditorProps {
  tabs: EditorTab[];
  activeTabPath: string;
  onTabSelect: (path: string) => void;
  onTabClose: (path: string) => void;
  onTabDirtyChange: (path: string, dirty: boolean) => void;
  onTabContentChange: (path: string, content: string) => void;
  onFileSaved?: (path: string) => void;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export default function TabbedEditor({
  tabs,
  activeTabPath,
  onTabSelect,
  onTabClose,
  onTabDirtyChange,
  onTabContentChange,
  onFileSaved,
}: TabbedEditorProps) {
  const { isDark } = useTheme();
  const { t } = useTranslation();
  const editorRef = useRef<MonacoEditor.IStandaloneCodeEditor | null>(null);
  const activeTabPathRef = useRef(activeTabPath);
  activeTabPathRef.current = activeTabPath;

  const [saving, setSaving] = useState(false);
  const [hasSelection, setHasSelection] = useState(false);

  /**
   * Paths whose tabs are currently in "Preview" mode instead of code editor.
   * Only applies to previewable files (images, md, pdf, csv).
   */
  const [previewPaths, setPreviewPaths] = useState<Set<string>>(new Set());

  const togglePreview = useCallback((path: string) => {
    setPreviewPaths((prev) => {
      const next = new Set(prev);
      if (next.has(path)) {
        next.delete(path);
      } else {
        next.add(path);
      }
      return next;
    });
  }, []);

  // Default is Code mode; user manually toggles to Preview via the Eye button.

  /**
   * Paths currently being reverted via Undo — suppress watcher-triggered diffs
   * for these paths so the revert write doesn't immediately create a new diff.
   */
  const undoInProgressRef = useRef<Set<string>>(new Set());

  /**
   * Pending diffs keyed by file path, persisted per-agent. When the agent
   * modifies a file while it is open, we capture the original baseline and
   * the new (modified) content so the user can review. After a reload, the
   * `modified` side is null until the hydrate effect re-fetches it.
   */
  const { selectedAgent } = useAgentStore();
  const pendingDiffs = useCurrentDiffs();
  const { setDiff, removeDiff, updateDiffModified, updateDiffOriginal } =
    useCodingTabsStore();

  /**
   * Per-hunk Keep / Undo widgets are rendered as React JSX in an
   * absolutely-positioned overlay layered on top of the DiffEditor,
   * NOT inside Monaco's DOM. Earlier attempts using Monaco view zones
   * or content widgets to host the buttons hit a wall: Monaco's mouse
   * handler intercepts mousedown on its own children and prevents the
   * click from firing. Rendering buttons outside Monaco entirely makes
   * clicks fire normally.
   *
   * The empty view zones added below exist only to push code lines
   * apart so the overlay has a 22px-tall gap to sit in (no source-text
   * overlap). Monaco reports the pixel-top of each zone via
   * `onDomNodeTop`, which is what drives the overlay positions.
   */
  const diffEditorRef = useRef<MonacoEditor.IStandaloneDiffEditor | null>(null);
  const hunkZoneIdsRef = useRef<string[]>([]);

  // Each overlay: the line-change it represents, plus the pixel-top of
  // its view zone (kept in sync via onDomNodeTop and editor scroll).
  interface HunkOverlay {
    zoneId: string;
    change: MonacoEditor.ILineChange;
    top: number;
  }
  const [hunkOverlays, setHunkOverlays] = useState<HunkOverlay[]>([]);

  const activeTab = tabs.find((t) => t.path === activeTabPath) ?? null;
  const activeDiffRaw = activeTabPath ? pendingDiffs[activeTabPath] : undefined;
  // Only render the diff editor once the modified side has been hydrated.
  const activeDiff =
    activeDiffRaw && activeDiffRaw.modified !== null
      ? { original: activeDiffRaw.original, modified: activeDiffRaw.modified }
      : undefined;

  // Hydrate the `modified` side of any persisted diff by re-reading the
  // current disk content. Drop diffs whose file no longer exists.
  useEffect(() => {
    let cancelled = false;
    const toHydrate = Object.entries(pendingDiffs).filter(
      ([, d]) => d.modified === null,
    );
    if (toHydrate.length === 0) return undefined;

    void Promise.all(
      toHydrate.map(async ([path]) => {
        try {
          const result = await workspaceApi.loadCodeFile(path);
          return { path, modified: result.content ?? "", ok: true };
        } catch {
          return { path, modified: "", ok: false };
        }
      }),
    ).then((results) => {
      if (cancelled) return;
      for (const r of results) {
        if (r.ok) {
          updateDiffModified(selectedAgent, r.path, r.modified);
        } else {
          removeDiff(selectedAgent, r.path);
        }
      }
    });

    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedAgent]);

  // ---- Monaco setup -------------------------------------------------------

  const handleBeforeMount = useCallback((monaco: Monaco) => {
    monaco.languages.typescript.typescriptDefaults.setCompilerOptions({
      target: monaco.languages.typescript.ScriptTarget.ESNext,
      moduleResolution: monaco.languages.typescript.ModuleResolutionKind.NodeJs,
      allowSyntheticDefaultImports: true,
      jsx: monaco.languages.typescript.JsxEmit.ReactJSX,
    });
    monaco.languages.typescript.typescriptDefaults.setDiagnosticsOptions({
      noSemanticValidation: false,
      noSyntaxValidation: false,
    });
  }, []);

  const handleMount = useCallback(
    (editor: MonacoEditor.IStandaloneCodeEditor) => {
      editorRef.current = editor;

      editor.onDidChangeCursorSelection((e: any) => {
        const sel = e.selection;
        setHasSelection(
          !sel.isEmpty() ||
            sel.startLineNumber !== sel.endLineNumber ||
            sel.startColumn !== sel.endColumn,
        );
      });
    },
    [],
  );

  /**
   * Cmd/Ctrl+C in any of our editors (normal or diff-modified): let
   * Monaco run its native copy (plain text → system clipboard), then
   * snapshot the selection so the Chat composer's paste handler can
   * swap in `path:line[-line]` format when the same text lands in the
   * chat textarea.
   *
   * Registered at document level (capture) so it fires regardless of
   * which Monaco instance owns the copy (regular vs diff editor) and
   * regardless of bubbling quirks.
   */
  useEffect(() => {
    const onCopy = () => {
      // Any copy event that does NOT originate from our editor
      // invalidates the cache — otherwise a same-text copy elsewhere
      // (e.g. a markdown preview in the same page) would still trigger
      // the formatted swap on the next chat paste.
      const path = activeTabPathRef.current;
      const editor: MonacoEditor.IStandaloneCodeEditor | null =
        diffEditorRef.current?.getModifiedEditor() ?? editorRef.current;
      if (!path || !editor || !editor.hasTextFocus()) {
        clearLastEditorCopy();
        return;
      }
      const sel = editor.getSelection();
      const model = editor.getModel();
      if (!sel || !model || sel.isEmpty()) {
        clearLastEditorCopy();
        return;
      }
      const { mode, code, startLine, endLine } = detectCopyMode(sel, model);
      const formatted = formatSelectionForChat(
        path,
        code,
        startLine,
        endLine,
        mode,
      );
      if (formatted !== code) {
        setLastEditorCopy({ text: code, formatted, ts: Date.now() });
      } else {
        clearLastEditorCopy();
      }
    };
    document.addEventListener("copy", onCopy, true);
    return () => document.removeEventListener("copy", onCopy, true);
  }, []);

  /**
   * Re-create per-hunk spacer view zones to match the diff editor's
   * current line changes, and seed the React overlay state for those
   * zones. Called on mount and on every onDidUpdateDiff so spacers /
   * overlays stay aligned with the diff state.
   *
   * The zones themselves are empty 22px placeholders — they exist only
   * to push code lines apart so the floating overlay (rendered in JSX
   * outside Monaco) has a gap to sit in without covering source text.
   */
  const refreshHunkWidgets = useCallback(() => {
    const diffEditor = diffEditorRef.current;
    if (!diffEditor) return;
    const modifiedEditor = diffEditor.getModifiedEditor();

    // Tear down previous spacer zones before adding fresh ones.
    if (hunkZoneIdsRef.current.length > 0) {
      modifiedEditor.changeViewZones((accessor) => {
        for (const zoneId of hunkZoneIdsRef.current) {
          accessor.removeZone(zoneId);
        }
      });
      hunkZoneIdsRef.current = [];
    }

    const lineChanges = diffEditor.getLineChanges();
    if (!lineChanges || lineChanges.length === 0) {
      setHunkOverlays([]);
      return;
    }

    // Build the next overlay list in a single React state update.
    // Each zone is empty (just creates 22px of vertical space). Monaco
    // calls onDomNodeTop with the zone's pixel-top whenever it changes
    // (initial layout, scroll, content edits) — we use that to drive
    // the React overlay's `top: …px` style.
    const next: HunkOverlay[] = [];
    modifiedEditor.changeViewZones((accessor) => {
      for (const change of lineChanges) {
        // afterLineNumber: 0 means "before line 1". For modification or
        // pure addition, anchor the zone right above modifiedStart. For
        // pure deletion (modifiedEndLineNumber === 0) Monaco reports
        // the line *after* which the deletion appears, so we anchor
        // there directly — the zone shows at the deletion gap.
        const afterLine =
          change.modifiedEndLineNumber === 0
            ? change.modifiedStartLineNumber
            : change.modifiedStartLineNumber - 1;

        const spacer = document.createElement("div");
        const zoneId = accessor.addZone({
          afterLineNumber: Math.max(0, afterLine),
          heightInPx: 22,
          domNode: spacer,
          onDomNodeTop: (top) => {
            setHunkOverlays((prev) =>
              prev.map((o) => (o.zoneId === zoneId ? { ...o, top } : o)),
            );
          },
        });
        hunkZoneIdsRef.current.push(zoneId);
        next.push({ zoneId, change, top: 0 });
      }
    });
    setHunkOverlays(next);
  }, []);

  /**
   * Wire up per-hunk spacer view zones on the modified (right) pane of
   * the DiffEditor. Monaco's `onDomNodeTop` callback (set per zone in
   * refreshHunkWidgets) fires whenever a zone's on-screen top changes
   * — including on scroll — so we don't need a separate scroll
   * listener; the React overlay tops stay in sync automatically.
   */
  const handleDiffMount: DiffOnMount = useCallback(
    (diffEditor) => {
      diffEditorRef.current = diffEditor;
      diffEditor.onDidUpdateDiff(() => refreshHunkWidgets());
      // Initial pass — Monaco may have already finished diffing by the
      // time we mount (small files), so run once eagerly.
      refreshHunkWidgets();
    },
    [refreshHunkWidgets],
  );

  // ---- Save ---------------------------------------------------------------

  const handleSave = useCallback(async () => {
    if (!activeTabPath || saving) return;
    setSaving(true);
    try {
      const content = editorRef.current?.getValue() ?? activeTab?.content ?? "";
      await workspaceApi.saveCodeFile(activeTabPath, content);
      onTabDirtyChange(activeTabPath, false);
      onFileSaved?.(activeTabPath);
    } catch {
      // ignore
    } finally {
      setSaving(false);
    }
  }, [activeTabPath, saving, activeTab, onTabDirtyChange, onFileSaved]);

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key === "s") {
        e.preventDefault();
        void handleSave();
      }
    },
    [handleSave],
  );

  // ---- Copy to Chat -------------------------------------------------------

  const handleCopyToChat = useCallback(() => {
    const editor = editorRef.current;
    if (!editor || !activeTabPath) return;
    const selection = editor.getSelection();
    if (!selection) return;
    const model = editor.getModel();
    if (!model) return;
    // Empty selection ≡ whole-file copy via button.
    if (selection.isEmpty()) {
      appendToChat(
        formatSelectionForChat(activeTabPath, "", 1, 1, "whole-file"),
      );
      return;
    }
    const { mode, code, startLine, endLine } = detectCopyMode(selection, model);
    appendToChat(
      formatSelectionForChat(activeTabPath, code, startLine, endLine, mode),
    );
  }, [activeTabPath]);

  // ---- Diff actions -------------------------------------------------------

  /**
   * Keep: dismiss the diff and accept the new (modified) content.
   * The file on disk is already updated; we just clear the diff state.
   */
  const handleKeep = useCallback(() => {
    const diff = pendingDiffs[activeTabPath];
    if (!diff || diff.modified === null) return;
    removeDiff(selectedAgent, activeTabPath);
    onTabContentChange(activeTabPath, diff.modified);
    onTabDirtyChange(activeTabPath, false);
  }, [
    activeTabPath,
    pendingDiffs,
    selectedAgent,
    removeDiff,
    onTabContentChange,
    onTabDirtyChange,
  ]);

  /**
   * Undo: dismiss the diff and revert to the original content.
   * Writes the original content back to disk.
   */
  const handleUndo = useCallback(async () => {
    const diff = pendingDiffs[activeTabPath];
    if (!diff) return;
    removeDiff(selectedAgent, activeTabPath);
    // Suppress the watcher so the revert write doesn't spawn a new diff
    undoInProgressRef.current.add(activeTabPath);
    try {
      await workspaceApi.saveCodeFile(activeTabPath, diff.original);
    } catch {
      // ignore – UI is already restored
    } finally {
      // Give the SSE watcher a moment to fire (and be suppressed) before re-enabling
      setTimeout(() => undoInProgressRef.current.delete(activeTabPath), 1500);
    }
    onTabContentChange(activeTabPath, diff.original);
    onTabDirtyChange(activeTabPath, false);
  }, [
    activeTabPath,
    pendingDiffs,
    selectedAgent,
    removeDiff,
    onTabContentChange,
    onTabDirtyChange,
  ]);

  /**
   * Keep a single hunk: bake its modified content into the original
   * baseline. The kept block stops being a diff; remaining hunks stay.
   * If this collapses the whole diff, drop it entirely.
   */
  const handleKeepHunk = useCallback(
    (hunk: Hunk) => {
      const diff = pendingDiffs[activeTabPath];
      if (!diff || diff.modified === null) return;
      const newOriginal = applyKeepHunk(diff.original, diff.modified, hunk);
      if (newOriginal === diff.modified) {
        removeDiff(selectedAgent, activeTabPath);
        onTabContentChange(activeTabPath, diff.modified);
        onTabDirtyChange(activeTabPath, false);
      } else {
        updateDiffOriginal(selectedAgent, activeTabPath, newOriginal);
      }
    },
    [
      activeTabPath,
      pendingDiffs,
      selectedAgent,
      removeDiff,
      updateDiffOriginal,
      onTabContentChange,
      onTabDirtyChange,
    ],
  );

  /**
   * Undo a single hunk: revert its modified content to the original and
   * persist that to disk. Other hunks remain. If the file ends up equal
   * to the original baseline, drop the diff entirely.
   */
  const handleUndoHunk = useCallback(
    async (hunk: Hunk) => {
      const diff = pendingDiffs[activeTabPath];
      if (!diff || diff.modified === null) return;
      const newModified = applyUndoHunk(diff.original, diff.modified, hunk);

      undoInProgressRef.current.add(activeTabPath);
      try {
        await workspaceApi.saveCodeFile(activeTabPath, newModified);
      } catch {
        // ignore — UI state is updated below regardless
      } finally {
        setTimeout(() => undoInProgressRef.current.delete(activeTabPath), 1500);
      }

      if (newModified === diff.original) {
        removeDiff(selectedAgent, activeTabPath);
      } else {
        updateDiffModified(selectedAgent, activeTabPath, newModified);
      }
      onTabContentChange(activeTabPath, newModified);
      onTabDirtyChange(activeTabPath, false);
    },
    [
      activeTabPath,
      pendingDiffs,
      selectedAgent,
      removeDiff,
      updateDiffModified,
      onTabContentChange,
      onTabDirtyChange,
    ],
  );

  // When the diff goes away (Keep all, Undo all, or final hunk
  // resolved), Monaco unmounts the DiffEditor — drop our local
  // bookkeeping. Monaco disposes its own view zones on unmount.
  const hasActiveDiff = activeDiff != null;
  useEffect(() => {
    if (hasActiveDiff) return;
    hunkZoneIdsRef.current = [];
    diffEditorRef.current = null;
    setHunkOverlays([]);
  }, [hasActiveDiff]);

  // ---- File-watch: show inline diff instead of silent reload ---------------

  useWorkspaceWatch((events) => {
    const path = activeTabPathRef.current;
    if (!path) return;

    const tab = tabs.find((t) => t.path === path);
    // If the user has unsaved edits, don't overwrite them
    if (tab?.dirty) return;
    // If an undo revert write is in flight, don't create a diff
    if (undoInProgressRef.current.has(path)) return;

    // Treat `added` the same as `modified` for an already-open tab: atomic
    // saves (e.g. macOS `sed -i ''`, vim, VSCode) replace the file via
    // rename, which FSEvents reports as a creation rather than a content
    // change. From the editor's POV, the path's contents just differ.
    const affected = events.some(
      (e: any) =>
        (e.change === "modified" || e.change === "added") &&
        e.path.replace(/\\/g, "/") === path.replace(/\\/g, "/"),
    );
    if (!affected) return;

    const existingDiff = pendingDiffs[path];

    workspaceApi
      .loadCodeFile(path)
      .then((res: any) => {
        const newModified = res.content ?? "";

        if (existingDiff) {
          // There is already a pending diff — update only the modified side so
          // the user sees the cumulative change (original → latest agent edit).
          if (newModified === existingDiff.modified) return;
          updateDiffModified(selectedAgent, path, newModified);
        } else {
          // First edit — capture current editor content as baseline original.
          const originalContent =
            editorRef.current?.getValue() ?? tab?.content ?? "";
          if (newModified === originalContent) return;
          setDiff(selectedAgent, path, {
            original: originalContent,
            modified: newModified,
          });
        }
      })
      .catch(() => undefined);
  });

  // ---- Empty state --------------------------------------------------------

  if (tabs.length === 0) {
    return (
      <div className={styles.empty}>
        <FileCode size={36} className={styles.emptyIcon} />
        <p className={styles.emptyText}>{t("coding.emptyState")}</p>
      </div>
    );
  }

  const activeIsPreviewable = activeTabPath
    ? isPreviewable(activeTabPath)
    : false;
  const activeInPreview = activeTabPath
    ? previewPaths.has(activeTabPath)
    : false;

  return (
    <div className={styles.wrap} onKeyDown={handleKeyDown}>
      {/* ── Tab bar ────────────────────────────────────────────────────── */}
      <TabbedEditorTabBar
        tabs={tabs}
        activeTabPath={activeTabPath}
        pendingDiffs={pendingDiffs}
        onTabSelect={onTabSelect}
        onTabClose={onTabClose}
      />

      {/* ── Toolbar ────────────────────────────────────────────────────── */}
      <TabbedEditorToolbar
        activeTab={activeTab}
        activeDiff={activeDiff}
        activeIsPreviewable={activeIsPreviewable}
        activeInPreview={activeInPreview}
        hasSelection={hasSelection}
        saving={saving}
        onKeep={handleKeep}
        onUndo={handleUndo}
        onCopyToChat={handleCopyToChat}
        onSave={handleSave}
        onTogglePreview={() => togglePreview(activeTabPath)}
      />

      {/* ── Editor area ────────────────────────────────────────────────── */}
      <TabbedEditorContent
        activeTab={activeTab}
        activeTabPath={activeTabPath}
        activeDiff={activeDiff}
        activeInPreview={activeInPreview}
        isDark={isDark}
        hunkOverlays={hunkOverlays}
        onKeepHunk={handleKeepHunk}
        onUndoHunk={handleUndoHunk}
        onTabContentChange={onTabContentChange}
        onTabDirtyChange={onTabDirtyChange}
        handleBeforeMount={handleBeforeMount}
        handleMount={handleMount}
        handleDiffMount={handleDiffMount}
      />
    </div>
  );
}
