import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent } from "@testing-library/react";
import { TabbedEditorHunkWidgets } from "./TabbedEditorHunkWidgets";
import type { Hunk } from "./TabbedEditor.helpers";

// Mock lucide icons
vi.mock("lucide-react", () => ({
  Check: () => <span data-testid="mock-check" />,
  RotateCcw: () => <span data-testid="mock-rotate" />,
}));

// Mock i18n
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}));

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

function makeOverlay(overrides: Record<string, unknown> = {}) {
  return {
    zoneId: "zone-0",
    change: {
      modifiedStartLineNumber: 2,
      modifiedEndLineNumber: 2,
      originalStartLineNumber: 2,
      originalEndLineNumber: 2,
      charChanges: undefined,
    },
    top: 42,
    ...overrides,
  };
}

const noop = () => undefined;

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe("TabbedEditorHunkWidgets", () => {
  it("renders a widget for each overlay", () => {
    const overlays = [makeOverlay(), makeOverlay({ zoneId: "zone-1", top: 100 })];
    render(
      <TabbedEditorHunkWidgets
        overlays={overlays}
        onKeepHunk={noop}
        onUndoHunk={noop}
      />,
    );
    expect(screen.getAllByText("coding.diff.keepHunk")).toHaveLength(2);
    expect(screen.getAllByText("coding.diff.undoHunk")).toHaveLength(2);
  });

  it("renders nothing when overlays is empty", () => {
    const { container } = render(
      <TabbedEditorHunkWidgets
        overlays={[]}
        onKeepHunk={noop}
        onUndoHunk={noop}
      />,
    );
    expect(container.querySelector('[class*="hunkWidget"]')).toBeFalsy();
  });

  it("positions each widget at the overlay top", () => {
    const overlays = [
      makeOverlay({ zoneId: "z1", top: 100 }),
      makeOverlay({ zoneId: "z2", top: 250 }),
    ];
    const { container } = render(
      <TabbedEditorHunkWidgets
        overlays={overlays}
        onKeepHunk={noop}
        onUndoHunk={noop}
      />,
    );
    const widgets = container.querySelectorAll('[class*="hunkWidget"]');
    expect(widgets[0].getAttribute("style")).toContain("top: 100px");
    expect(widgets[1].getAttribute("style")).toContain("top: 250px");
  });

  it("calls onKeepHunk with the hunk when Keep is clicked", () => {
    const onKeepHunk = vi.fn();
    const change = {
      modifiedStartLineNumber: 3,
      modifiedEndLineNumber: 3,
      originalStartLineNumber: 3,
      originalEndLineNumber: 3,
      charChanges: undefined,
    };
    const overlays = [makeOverlay({ zoneId: "z1", change, top: 50 })];
    render(
      <TabbedEditorHunkWidgets
        overlays={overlays}
        onKeepHunk={onKeepHunk}
        onUndoHunk={noop}
      />,
    );
    fireEvent.click(screen.getByText("coding.diff.keepHunk"));
    expect(onKeepHunk).toHaveBeenCalledOnce();
    const hunk: Hunk = onKeepHunk.mock.calls[0][0];
    expect(hunk.modifiedStartLineNumber).toBe(3);
    expect(hunk.originalStartLineNumber).toBe(3);
  });

  it("calls onUndoHunk with the hunk when Undo is clicked", () => {
    const onUndoHunk = vi.fn();
    const change = {
      modifiedStartLineNumber: 5,
      modifiedEndLineNumber: 0,
      originalStartLineNumber: 5,
      originalEndLineNumber: 5,
      charChanges: undefined,
    };
    const overlays = [makeOverlay({ zoneId: "z1", change, top: 50 })];
    render(
      <TabbedEditorHunkWidgets
        overlays={overlays}
        onKeepHunk={noop}
        onUndoHunk={onUndoHunk}
      />,
    );
    fireEvent.click(screen.getByText("coding.diff.undoHunk"));
    expect(onUndoHunk).toHaveBeenCalledOnce();
    const hunk: Hunk = onUndoHunk.mock.calls[0][0];
    expect(hunk.modifiedStartLineNumber).toBe(5);
  });
});