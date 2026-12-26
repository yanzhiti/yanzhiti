/**
 * TabbedEditor helpers — pure functions extracted from TabbedEditor.tsx so
 * they can be unit-tested in isolation and reused by sub-components.
 *
 * Everything in this module is side-effect free (no React, no Monaco
 * editor instances, no DOM mutation) with the single exception of
 * `appendToChat`, which writes into the Chat composer textarea.
 */

import type { editor as MonacoEditor } from "monaco-editor";
import { setTextareaValue } from "../Chat/utils";

// ---------------------------------------------------------------------------
// Language detection
// ---------------------------------------------------------------------------

/** Map a file path to a Monaco language id based on its extension. */
export function getLanguage(path: string): string {
  const ext = path.split(".").pop()?.toLowerCase() ?? "";
  const map: Record<string, string> = {
    py: "python",
    ts: "typescript",
    tsx: "typescript",
    js: "javascript",
    jsx: "javascript",
    json: "json",
    yaml: "yaml",
    yml: "yaml",
    md: "markdown",
    sh: "shell",
    bash: "shell",
    html: "html",
    css: "css",
    less: "less",
    scss: "scss",
    sql: "sql",
    toml: "ini",
    rs: "rust",
    go: "go",
    java: "java",
    cpp: "cpp",
    c: "c",
    h: "c",
    kt: "kotlin",
    rb: "ruby",
  };
  return map[ext] ?? "plaintext";
}

// ---------------------------------------------------------------------------
// Chat composer injection
// ---------------------------------------------------------------------------

/** Append text to the Chat composer textarea (used by "Copy to Chat"). */
export function appendToChat(text: string): void {
  const senderEl = document.querySelector('[class*="sender"]');
  const textarea = senderEl?.querySelector(
    "textarea",
  ) as HTMLTextAreaElement | null;
  if (!textarea) return;
  const prev = textarea.value;
  setTextareaValue(textarea, prev ? `${prev}\n${text}` : text);
  textarea.focus();
}

// ---------------------------------------------------------------------------
// Copy-mode classification
// ---------------------------------------------------------------------------

export type CopyMode = "whole-file" | "lines-only" | "with-code";

/** Strip trailing newlines from a string. */
export const stripTrailingNewlines = (s: string) => s.replace(/\n+$/, "");

/**
 * Classify a Monaco selection into one of three copy modes:
 *   • whole-file  → output just the path (file contents fully covered)
 *   • lines-only  → output `path:x-y` (selection spans complete lines)
 *   • with-code   → output `path:x-y` + fenced code block (column-level partial)
 *
 * Geometric quirk handled: a triple-click style selection ending at column 1
 * of the next line is normalised so the displayed end line is the previous one.
 */
export function detectCopyMode(
  selection: {
    startLineNumber: number;
    startColumn: number;
    endLineNumber: number;
    endColumn: number;
  },
  model: MonacoEditor.ITextModel,
): {
  mode: CopyMode;
  code: string;
  startLine: number;
  endLine: number;
} {
  const code = model.getValueInRange(selection);
  const startLine = selection.startLineNumber;
  let endLine = selection.endLineNumber;
  if (endLine > startLine && selection.endColumn === 1) {
    endLine -= 1;
  }

  if (stripTrailingNewlines(code) === stripTrailingNewlines(model.getValue())) {
    return { mode: "whole-file", code, startLine, endLine };
  }

  const lines: string[] = [];
  for (let l = startLine; l <= endLine; l += 1) {
    lines.push(model.getLineContent(l));
  }
  if (stripTrailingNewlines(code) === lines.join("\n")) {
    return { mode: "lines-only", code, startLine, endLine };
  }

  return { mode: "with-code", code, startLine, endLine };
}

/** Format a selection for injection into the Chat composer. */
export function formatSelectionForChat(
  filePath: string,
  code: string,
  startLine: number,
  endLine: number,
  mode: CopyMode,
): string {
  if (mode === "whole-file") {
    return filePath;
  }
  const lineRange =
    startLine === endLine ? `${startLine}` : `${startLine}-${endLine}`;
  if (mode === "lines-only") {
    return `${filePath}:${lineRange}`;
  }
  const lang = getLanguage(filePath);
  return `${filePath}:${lineRange}\n\`\`\`${lang}\n${code}\n\`\`\``;
}

// ---------------------------------------------------------------------------
// Hunk-level Keep / Undo helpers
// ---------------------------------------------------------------------------

export interface Hunk {
  originalStartLineNumber: number;
  originalEndLineNumber: number;
  modifiedStartLineNumber: number;
  modifiedEndLineNumber: number;
}

/**
 * Convert Monaco's 1-indexed inclusive [startLine..endLine] range to a
 * 0-indexed [start, end) slice range. When endLine === 0 (or below
 * startLine) the change is a pure insert with no source-side lines, so
 * the range collapses to an empty slice at the insertion point.
 */
export function rangeFromLines(
  startLine: number,
  endLine: number,
): { start: number; end: number } {
  if (endLine === 0 || endLine < startLine) {
    return { start: startLine, end: startLine };
  }
  return { start: startLine - 1, end: endLine };
}

/**
 * Bake a hunk's modified content into the original baseline. The returned
 * string is the new `original` for the pending diff; the kept block
 * becomes equal on both sides and stops being a hunk, while other hunks
 * remain visible.
 */
export function applyKeepHunk(
  original: string,
  modified: string,
  hunk: Hunk,
): string {
  const origLines = original.split("\n");
  const modLines = modified.split("\n");
  const o = rangeFromLines(
    hunk.originalStartLineNumber,
    hunk.originalEndLineNumber,
  );
  const m = rangeFromLines(
    hunk.modifiedStartLineNumber,
    hunk.modifiedEndLineNumber,
  );
  const replacement = modLines.slice(m.start, m.end);
  return [
    ...origLines.slice(0, o.start),
    ...replacement,
    ...origLines.slice(o.end),
  ].join("\n");
}

/**
 * Revert a hunk's modified content back to the original. The returned
 * string is the new `modified` (which the caller should also write back
 * to disk so the on-disk file matches the visible state).
 */
export function applyUndoHunk(
  original: string,
  modified: string,
  hunk: Hunk,
): string {
  const origLines = original.split("\n");
  const modLines = modified.split("\n");
  const o = rangeFromLines(
    hunk.originalStartLineNumber,
    hunk.originalEndLineNumber,
  );
  const m = rangeFromLines(
    hunk.modifiedStartLineNumber,
    hunk.modifiedEndLineNumber,
  );
  const replacement = origLines.slice(o.start, o.end);
  return [
    ...modLines.slice(0, m.start),
    ...replacement,
    ...modLines.slice(m.end),
  ].join("\n");
}
