import { describe, it, expect, vi } from "vitest";
import { render, screen } from "@testing-library/react";
import { TabbedEditorContent } from "./TabbedEditorContent";

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}));

vi.mock("./FilePreview", () => ({
  default: ({ filePath }: { filePath: string }) => (
    <div data-testid="mock-file-preview">{filePath}</div>
  ),
  isPreviewable: (path: string) => path.endsWith(".md"),
}));

// Mock Monaco Editor components to avoid jsdom / import issues
vi.mock("@monaco-editor/react", () => ({
  default: ({ path }: { path: string }) => (
    <div data-testid="mock-editor">{path}</div>
  ),
  DiffEditor: ({ original, modified }: { original: string; modified: string }) => (
    <div data-testid="mock-diff-editor">
      <span data-testid="mock-original">{original}</span>
      <span data-testid="mock-modified">{modified}</span>
    </div>
  ),
}));

const noop = () => undefined;
const activeTab = { path: "/src/file.ts", content: "hello", dirty: false };

function makeProps(overrides: Record<string, unknown> = {}) {
  return {
    activeTab: null as typeof activeTab | null,
    activeTabPath: "",
    activeDiff: undefined as { original: string; modified: string } | undefined,
    activeInPreview: false,
    isDark: false,
    hunkOverlays: [] as Array<{ zoneId: string; change: never; top: number }>,
    onKeepHunk: noop,
    onUndoHunk: noop,
    onTabContentChange: noop,
    onTabDirtyChange: noop,
    handleBeforeMount: noop,
    handleMount: noop,
    handleDiffMount: noop,
    ...overrides,
  };
}

describe("TabbedEditorContent", () => {
  it("renders nothing when no active tab", () => {
    const { container } = render(<TabbedEditorContent {...makeProps()} />);
    expect(container.textContent).toBe("");
  });

  it("renders FilePreview when in preview mode", () => {
    render(
      <TabbedEditorContent
        {...makeProps({
          activeTab,
          activeTabPath: "/src/readme.md",
          activeInPreview: true,
        })}
      />,
    );
    expect(screen.getByTestId("mock-file-preview")).toBeTruthy();
  });

  it("renders DiffEditor when activeDiff is present", () => {
    render(
      <TabbedEditorContent
        {...makeProps({
          activeTab,
          activeTabPath: "/src/file.ts",
          activeDiff: { original: "a", modified: "b" },
        })}
      />,
    );
    expect(screen.getByTestId("mock-diff-editor")).toBeTruthy();
    expect(screen.getByTestId("mock-original").textContent).toBe("a");
    expect(screen.getByTestId("mock-modified").textContent).toBe("b");
  });

  it("renders hunk widgets inside diff mode", () => {
    const overlays = [
      { zoneId: "z1", change: { modifiedStartLineNumber: 2, modifiedEndLineNumber: 2, originalStartLineNumber: 2, originalEndLineNumber: 2 }, top: 50 },
    ];
    const { container } = render(
      <TabbedEditorContent
        {...makeProps({
          activeTab,
          activeTabPath: "/src/file.ts",
          activeDiff: { original: "a", modified: "b" },
          hunkOverlays: overlays,
        })}
      />,
    );
    expect(container.querySelector('[class*="hunkWidget"]')).toBeTruthy();
  });

  it("renders Editor (normal mode) when no preview and no diff", () => {
    render(
      <TabbedEditorContent
        {...makeProps({
          activeTab,
          activeTabPath: "/src/file.ts",
          activeDiff: undefined,
          activeInPreview: false,
        })}
      />,
    );
    expect(screen.getByTestId("mock-editor")).toBeTruthy();
  });

  it("passes correct path to Editor", () => {
    render(
      <TabbedEditorContent
        {...makeProps({
          activeTab: { path: "/src/app.ts", content: "hi", dirty: false },
          activeTabPath: "/src/app.ts",
          activeDiff: undefined,
          activeInPreview: false,
        })}
      />,
    );
    expect(screen.getByTestId("mock-editor").textContent).toBe("/src/app.ts");
  });
});