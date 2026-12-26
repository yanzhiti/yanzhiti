import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { TabbedEditorToolbar } from "./TabbedEditorToolbar";

// Mock lucide icons
vi.mock("lucide-react", () => ({
  GitCompareArrows: () => <span data-testid="mock-git-compare" />,
  Check: () => <span data-testid="mock-check" />,
  RotateCcw: () => <span data-testid="mock-rotate" />,
  Code2: () => <span data-testid="mock-code" />,
  Eye: () => <span data-testid="mock-eye" />,
  MessageSquarePlus: () => <span data-testid="mock-message" />,
  Save: () => <span data-testid="mock-save" />,
}));

// Mock ui Tooltip to render children directly
vi.mock("@/components/ui", () => ({
  Tooltip: ({ children, title }: { children: React.ReactNode; title?: string }) => (
    <span data-testid="mock-tooltip" data-tooltip-title={title}>
      {children}
    </span>
  ),
}));

// Mock i18n
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}));

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

const activeTab = { path: "/src/file.ts", content: "hello", dirty: false };
const dirtyTab = { path: "/src/file.ts", content: "hello", dirty: true };
const activeDiff = { original: "old", modified: "new" };

function makeProps(overrides: Record<string, unknown> = {}) {
  return {
    activeTab: null as typeof activeTab | null,
    activeDiff: undefined as typeof activeDiff | undefined,
    activeIsPreviewable: false,
    activeInPreview: false,
    hasSelection: false,
    saving: false,
    onKeep: vi.fn(),
    onUndo: vi.fn(),
    onCopyToChat: vi.fn(),
    onSave: vi.fn(),
    onTogglePreview: vi.fn(),
    ...overrides,
  } as const;
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe("TabbedEditorToolbar", () => {
  describe("file path display", () => {
    it("shows the active tab path", () => {
      render(<TabbedEditorToolbar {...makeProps({ activeTab })} />);
      expect(screen.getByText("/src/file.ts")).toBeTruthy();
    });

    it("renders empty file name when no active tab", () => {
      const { container } = render(
        <TabbedEditorToolbar {...makeProps({ activeTab: null })} />,
      );
      // The fileName span should exist but contain no text
      const fileNameEl = container.querySelector('[class*="fileName"]');
      expect(fileNameEl).toBeTruthy();
      expect(fileNameEl?.textContent).toBe("");
    });
  });

  describe("diff mode", () => {
    it("shows diff actions when activeDiff is provided", () => {
      render(
        <TabbedEditorToolbar
          {...makeProps({ activeTab, activeDiff })}
        />,
      );
      expect(screen.getByText("coding.diff.keepAll")).toBeTruthy();
      expect(screen.getByText("coding.diff.undoAll")).toBeTruthy();
      expect(screen.getByText("coding.diff.agentChanged")).toBeTruthy();
    });

    it("calls onKeep when Keep All is clicked", () => {
      const onKeep = vi.fn();
      render(
        <TabbedEditorToolbar
          {...makeProps({ activeTab, activeDiff, onKeep })}
        />,
      );
      fireEvent.click(screen.getByText("coding.diff.keepAll"));
      expect(onKeep).toHaveBeenCalledOnce();
    });

    it("calls onUndo when Undo All is clicked", () => {
      const onUndo = vi.fn();
      render(
        <TabbedEditorToolbar
          {...makeProps({ activeTab, activeDiff, onUndo })}
        />,
      );
      fireEvent.click(screen.getByText("coding.diff.undoAll"));
      expect(onUndo).toHaveBeenCalledOnce();
    });

    it("does NOT show copy-to-chat or save buttons in diff mode", () => {
      render(
        <TabbedEditorToolbar
          {...makeProps({ activeTab, activeDiff })}
        />,
      );
      expect(screen.queryByTestId("mock-message")).toBeFalsy();
      expect(screen.queryByTestId("mock-save")).toBeFalsy();
    });
  });

  describe("normal mode", () => {
    it("shows copy-to-chat and save buttons", () => {
      render(<TabbedEditorToolbar {...makeProps({ activeTab })} />);
      expect(screen.getByTestId("mock-message")).toBeTruthy();
      expect(screen.getByTestId("mock-save")).toBeTruthy();
    });

    it("shows preview toggle when file is previewable and not in preview", () => {
      render(
        <TabbedEditorToolbar
          {...makeProps({ activeTab, activeIsPreviewable: true })}
        />,
      );
      expect(screen.getByTestId("mock-eye")).toBeTruthy();
    });

    it("shows code toggle when file is previewable and in preview", () => {
      render(
        <TabbedEditorToolbar
          {...makeProps({
            activeTab,
            activeIsPreviewable: true,
            activeInPreview: true,
          })}
        />,
      );
      expect(screen.getByTestId("mock-code")).toBeTruthy();
    });

    it("does NOT show preview toggle for non-previewable files", () => {
      render(
        <TabbedEditorToolbar
          {...makeProps({ activeTab, activeIsPreviewable: false })}
        />,
      );
      expect(screen.queryByTestId("mock-eye")).toBeFalsy();
      expect(screen.queryByTestId("mock-code")).toBeFalsy();
    });

    it("hides copy/save buttons when in preview mode", () => {
      render(
        <TabbedEditorToolbar
          {...makeProps({
            activeTab,
            activeIsPreviewable: true,
            activeInPreview: true,
          })}
        />,
      );
      expect(screen.queryByTestId("mock-message")).toBeFalsy();
      expect(screen.queryByTestId("mock-save")).toBeFalsy();
    });

    it("calls onCopyToChat when copy button is clicked", () => {
      const onCopyToChat = vi.fn();
      render(
        <TabbedEditorToolbar
          {...makeProps({ activeTab, onCopyToChat })}
        />,
      );
      fireEvent.click(screen.getByTestId("mock-message"));
      expect(onCopyToChat).toHaveBeenCalledOnce();
    });

    it("calls onSave when save button is clicked", () => {
      const onSave = vi.fn();
      render(
        <TabbedEditorToolbar
          {...makeProps({ activeTab: dirtyTab, onSave })}
        />,
      );
      fireEvent.click(screen.getByTestId("mock-save"));
      expect(onSave).toHaveBeenCalledOnce();
    });

    it("calls onTogglePreview when preview toggle is clicked", () => {
      const onTogglePreview = vi.fn();
      render(
        <TabbedEditorToolbar
          {...makeProps({
            activeTab,
            activeIsPreviewable: true,
            onTogglePreview,
          })}
        />,
      );
      fireEvent.click(screen.getByTestId("mock-eye"));
      expect(onTogglePreview).toHaveBeenCalledOnce();
    });

    it("disables save button when saving prop is true", () => {
      render(
        <TabbedEditorToolbar
          {...makeProps({ activeTab: dirtyTab, saving: true })}
        />,
      );
      const saveBtn = screen.getByTestId("mock-save").closest("button");
      expect(saveBtn?.disabled).toBe(true);
    });

    it("enables save button when saving is false and tab is dirty", () => {
      render(
        <TabbedEditorToolbar
          {...makeProps({ activeTab: dirtyTab, saving: false })}
        />,
      );
      const saveBtn = screen.getByTestId("mock-save").closest("button");
      expect(saveBtn?.disabled).toBe(false);
    });

    it("uses selection-aware tooltip text for copy button", () => {
      const props = makeProps({ activeTab, hasSelection: true });
      render(<TabbedEditorToolbar {...props} />);
      const tooltips = screen.getAllByTestId("mock-tooltip");
      const copyTooltip = tooltips.find(
        (t) => t.getAttribute("data-tooltip-title") === "coding.copySelectionToChat",
      );
      expect(copyTooltip).toBeTruthy();
    });

    it("uses file-level tooltip text when no selection", () => {
      const props = makeProps({ activeTab, hasSelection: false });
      render(<TabbedEditorToolbar {...props} />);
      const tooltips = screen.getAllByTestId("mock-tooltip");
      const copyTooltip = tooltips.find(
        (t) => t.getAttribute("data-tooltip-title") === "coding.copyFileToChat",
      );
      expect(copyTooltip).toBeTruthy();
    });
  });
});