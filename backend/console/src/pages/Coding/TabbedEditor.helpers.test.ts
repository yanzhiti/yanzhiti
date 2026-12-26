import { describe, it, expect } from "vitest";
import {
  getLanguage,
  stripTrailingNewlines,
  rangeFromLines,
  formatSelectionForChat,
  detectCopyMode,
  applyKeepHunk,
  applyUndoHunk,
  type Hunk,
} from "./TabbedEditor.helpers";

// ---------------------------------------------------------------------------
// Minimal Monaco ITextModel stub — only implements the methods touched by
// detectCopyMode. Lines are 1-indexed in Monaco's API.
// ---------------------------------------------------------------------------

interface Selection {
  startLineNumber: number;
  startColumn: number;
  endLineNumber: number;
  endColumn: number;
}

function makeModel(lines: string[]) {
  return {
    getValueInRange: (sel: Selection) => {
      const out: string[] = [];
      for (let l = sel.startLineNumber; l <= sel.endLineNumber; l += 1) {
        const line = lines[l - 1] ?? "";
        if (l === sel.startLineNumber && l === sel.endLineNumber) {
          out.push(line.slice(sel.startColumn - 1, sel.endColumn - 1));
        } else if (l === sel.startLineNumber) {
          out.push(line.slice(sel.startColumn - 1));
        } else if (l === sel.endLineNumber) {
          out.push(line.slice(0, sel.endColumn - 1));
        } else {
          out.push(line);
        }
      }
      return out.join("\n");
    },
    getValue: () => lines.join("\n"),
    getLineContent: (n: number) => lines[n - 1] ?? "",
  };
}

// ---------------------------------------------------------------------------
// getLanguage
// ---------------------------------------------------------------------------

describe("getLanguage", () => {
  it("maps common extensions to monaco language ids", () => {
    expect(getLanguage("foo.py")).toBe("python");
    expect(getLanguage("a.ts")).toBe("typescript");
    expect(getLanguage("b.tsx")).toBe("typescript");
    expect(getLanguage("c.js")).toBe("javascript");
    expect(getLanguage("d.jsx")).toBe("javascript");
    expect(getLanguage("e.json")).toBe("json");
    expect(getLanguage("f.yaml")).toBe("yaml");
    expect(getLanguage("g.yml")).toBe("yaml");
    expect(getLanguage("h.md")).toBe("markdown");
    expect(getLanguage("i.sh")).toBe("shell");
    expect(getLanguage("j.bash")).toBe("shell");
    expect(getLanguage("k.html")).toBe("html");
    expect(getLanguage("l.css")).toBe("css");
    expect(getLanguage("m.less")).toBe("less");
    expect(getLanguage("n.scss")).toBe("scss");
    expect(getLanguage("o.sql")).toBe("sql");
    expect(getLanguage("p.toml")).toBe("ini");
    expect(getLanguage("q.rs")).toBe("rust");
    expect(getLanguage("r.go")).toBe("go");
    expect(getLanguage("s.java")).toBe("java");
    expect(getLanguage("t.cpp")).toBe("cpp");
    expect(getLanguage("u.c")).toBe("c");
    expect(getLanguage("v.h")).toBe("c");
    expect(getLanguage("w.kt")).toBe("kotlin");
    expect(getLanguage("x.rb")).toBe("ruby");
  });

  it("is case-insensitive on the extension", () => {
    expect(getLanguage("A.PY")).toBe("python");
    expect(getLanguage("B.TSX")).toBe("typescript");
  });

  it("falls back to plaintext for unknown extensions", () => {
    expect(getLanguage("readme.xyz")).toBe("plaintext");
  });

  it("falls back to plaintext when there is no extension", () => {
    expect(getLanguage("Makefile")).toBe("plaintext");
  });

  it("uses only the last segment after the final dot", () => {
    expect(getLanguage("path/to/file.spec.ts")).toBe("typescript");
  });
});

// ---------------------------------------------------------------------------
// stripTrailingNewlines
// ---------------------------------------------------------------------------

describe("stripTrailingNewlines", () => {
  it("removes trailing \\n runs", () => {
    expect(stripTrailingNewlines("abc\n\n\n")).toBe("abc");
  });

  it("leaves embedded newlines untouched", () => {
    expect(stripTrailingNewlines("a\nb\n")).toBe("a\nb");
  });

  it("returns the string unchanged when there are no trailing newlines", () => {
    expect(stripTrailingNewlines("abc")).toBe("abc");
  });

  it("returns empty string for all-newlines input", () => {
    expect(stripTrailingNewlines("\n\n\n")).toBe("");
  });

  it("returns empty string for empty input", () => {
    expect(stripTrailingNewlines("")).toBe("");
  });
});

// ---------------------------------------------------------------------------
// rangeFromLines
// ---------------------------------------------------------------------------

describe("rangeFromLines", () => {
  it("converts 1-indexed inclusive [start..end] to 0-indexed [start, end)", () => {
    expect(rangeFromLines(3, 5)).toEqual({ start: 2, end: 5 });
  });

  it("single line range collapses to a one-element slice", () => {
    expect(rangeFromLines(4, 4)).toEqual({ start: 3, end: 4 });
  });

  it("endLine 0 means pure insertion — slice is empty at the insertion point", () => {
    // insertion at line 3 (1-indexed) → [3, 3)
    expect(rangeFromLines(3, 0)).toEqual({ start: 3, end: 3 });
  });

  it("endLine below startLine is also treated as pure insertion", () => {
    expect(rangeFromLines(5, 2)).toEqual({ start: 5, end: 5 });
  });
});

// ---------------------------------------------------------------------------
// formatSelectionForChat
// ---------------------------------------------------------------------------

describe("formatSelectionForChat", () => {
  it("whole-file mode returns just the path", () => {
    expect(
      formatSelectionForChat("src/app.ts", "anything", 1, 10, "whole-file"),
    ).toBe("src/app.ts");
  });

  it("lines-only mode returns path:single-line for a one-line selection", () => {
    expect(
      formatSelectionForChat("src/app.ts", "x", 7, 7, "lines-only"),
    ).toBe("src/app.ts:7");
  });

  it("lines-only mode returns path:start-end for a multi-line selection", () => {
    expect(
      formatSelectionForChat("src/app.ts", "x\ny", 3, 4, "lines-only"),
    ).toBe("src/app.ts:3-4");
  });

  it("with-code mode wraps selection in a fenced code block with detected language", () => {
    const out = formatSelectionForChat(
      "src/app.py",
      "print(1)",
      2,
      2,
      "with-code",
    );
    expect(out).toBe("src/app.py:2\n```python\nprint(1)\n```");
  });

  it("with-code mode for a multi-line selection uses start-end range", () => {
    const out = formatSelectionForChat(
      "src/app.ts",
      "const a = 1;\nconst b = 2;",
      10,
      11,
      "with-code",
    );
    expect(out).toBe("src/app.ts:10-11\n```typescript\nconst a = 1;\nconst b = 2;\n```");
  });
});

// ---------------------------------------------------------------------------
// detectCopyMode
// ---------------------------------------------------------------------------

describe("detectCopyMode", () => {
  it("detects whole-file when selection covers the entire file content", () => {
    const model = makeModel(["line1", "line2", "line3"]);
    const sel: Selection = { startLineNumber: 1, startColumn: 1, endLineNumber: 3, endColumn: 6 };
    const r = detectCopyMode(sel, model as never);
    expect(r.mode).toBe("whole-file");
  });

  it("detects lines-only when selection spans complete lines", () => {
    const model = makeModel(["aaa", "bbb", "ccc", "ddd"]);
    // select lines 2-3 fully (column 1 → line length+1)
    const sel: Selection = { startLineNumber: 2, startColumn: 1, endLineNumber: 3, endColumn: 4 };
    const r = detectCopyMode(sel, model as never);
    expect(r.mode).toBe("lines-only");
    expect(r.startLine).toBe(2);
    expect(r.endLine).toBe(3);
    expect(r.code).toBe("bbb\nccc");
  });

  it("detects with-code when selection is a column-level partial", () => {
    const model = makeModel(["abcdef", "ghijkl"]);
    // partial selection inside line 1: columns 2-4 (Monaco endColumn is exclusive)
    const sel: Selection = { startLineNumber: 1, startColumn: 2, endLineNumber: 1, endColumn: 4 };
    const r = detectCopyMode(sel, model as never);
    expect(r.mode).toBe("with-code");
    expect(r.code).toBe("bc");
  });

  it("normalises a triple-click selection ending at column 1 of the next line back to the previous line", () => {
    const model = makeModel(["aaa", "bbb", "ccc"]);
    // triple-click on line 2 selects line 2 + the newline → endColumn 1 of line 3.
    // getValueInRange returns "bbb\n" (raw range); detectCopyMode normalises
    // endLine back to 2 but leaves code as the raw range value.
    const sel: Selection = { startLineNumber: 2, startColumn: 1, endLineNumber: 3, endColumn: 1 };
    const r = detectCopyMode(sel, model as never);
    expect(r.mode).toBe("lines-only");
    expect(r.endLine).toBe(2); // normalised back from 3
    expect(r.code).toBe("bbb\n");
  });

  it("whole-file takes precedence over lines-only even when both could match", () => {
    const model = makeModel(["only line"]);
    // "only line" is 9 chars; endColumn=10 (exclusive) covers the whole line.
    const sel: Selection = { startLineNumber: 1, startColumn: 1, endLineNumber: 1, endColumn: 10 };
    const r = detectCopyMode(sel, model as never);
    expect(r.mode).toBe("whole-file");
  });
});

// ---------------------------------------------------------------------------
// applyKeepHunk / applyUndoHunk
// ---------------------------------------------------------------------------

function makeHunk(
  originalStart: number,
  originalEnd: number,
  modifiedStart: number,
  modifiedEnd: number,
): Hunk {
  return {
    originalStartLineNumber: originalStart,
    originalEndLineNumber: originalEnd,
    modifiedStartLineNumber: modifiedStart,
    modifiedEndLineNumber: modifiedEnd,
  };
}

describe("applyKeepHunk", () => {
  it("bakes the modified block into the original baseline at the hunk's source range", () => {
    const original = "a\nb\nc";
    const modified = "a\nB\nc";
    // modified line 2 replaced original line 2
    const hunk = makeHunk(2, 2, 2, 2);
    const out = applyKeepHunk(original, modified, hunk);
    expect(out).toBe("a\nB\nc");
  });

  it("returns a string equal to modified when the kept hunk is the only change", () => {
    const original = "x\ny";
    const modified = "x\nY";
    const hunk = makeHunk(2, 2, 2, 2);
    expect(applyKeepHunk(original, modified, hunk)).toBe(modified);
  });

  it("leaves other hunks intact: only the kept block is folded into original", () => {
    const original = "1\n2\n3\n4";
    const modified = "1\nTWO\n3\nFOUR";
    // keep only line 2 change
    const hunk = makeHunk(2, 2, 2, 2);
    const out = applyKeepHunk(original, modified, hunk);
    expect(out).toBe("1\nTWO\n3\n4");
  });

  it("handles pure insertion (originalEndLineNumber === 0) by inserting modified block at the anchor", () => {
    const original = "a\nb";
    const modified = "a\nINSERTED\nb";
    // pure insertion before modified line 2 → original range collapses
    const hunk = makeHunk(1, 0, 2, 2);
    const out = applyKeepHunk(original, modified, hunk);
    expect(out).toBe("a\nINSERTED\nb");
  });

  it("handles pure deletion by removing the original block", () => {
    const original = "a\nb\nc";
    const modified = "a\nc";
    // Monaco reports a pure deletion with modifiedStartLineNumber pointing at
    // the line *before* the deletion gap (modified line 1 = "a") and
    // modifiedEndLineNumber = 0 (empty modified range).
    const hunk = makeHunk(2, 2, 1, 0);
    const out = applyKeepHunk(original, modified, hunk);
    // The modified block is empty (deletion), so original line 2 is removed.
    expect(out).toBe("a\nc");
  });
});

describe("applyUndoHunk", () => {
  it("reverts the modified block back to the original at the modified range", () => {
    const original = "a\nb\nc";
    const modified = "a\nB\nc";
    const hunk = makeHunk(2, 2, 2, 2);
    const out = applyUndoHunk(original, modified, hunk);
    expect(out).toBe("a\nb\nc");
  });

  it("returns the original when the undone hunk is the only change", () => {
    const original = "x\ny";
    const modified = "x\nY";
    const hunk = makeHunk(2, 2, 2, 2);
    expect(applyUndoHunk(original, modified, hunk)).toBe(original);
  });

  it("leaves other hunks intact: only the undone block reverts", () => {
    const original = "1\n2\n3\n4";
    const modified = "1\nTWO\n3\nFOUR";
    // undo only line 4 change
    const hunk = makeHunk(4, 4, 4, 4);
    const out = applyUndoHunk(original, modified, hunk);
    expect(out).toBe("1\nTWO\n3\n4");
  });

  it("handles pure insertion undo by removing the inserted modified block", () => {
    const original = "a\nb";
    const modified = "a\nINSERTED\nb";
    // pure insertion: original range collapsed at line 1
    const hunk = makeHunk(1, 0, 2, 2);
    const out = applyUndoHunk(original, modified, hunk);
    expect(out).toBe("a\nb");
  });

  it("handles pure deletion undo by re-inserting the original block into modified", () => {
    const original = "a\nb\nc";
    const modified = "a\nc";
    // modifiedStartLineNumber points at the line *before* the deletion gap
    // (modified line 1 = "a"); modifiedEndLineNumber = 0 (empty range).
    // Re-inserting "b" lands between "a" and "c".
    const hunk = makeHunk(2, 2, 1, 0);
    const out = applyUndoHunk(original, modified, hunk);
    expect(out).toBe("a\nb\nc");
  });
});
