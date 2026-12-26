import { describe, it, expect, vi } from "vitest";
import { render, screen, fireEvent, within } from "@testing-library/react";
import { TabbedEditorTabBar } from "./TabbedEditorTabBar";

// Mock lucide icons (they use ESM exports that can be complex in jsdom)
vi.mock("lucide-react", () => ({
  GitCompareArrows: () => <span data-testid="mock-diff-icon" />,
  X: () => <span data-testid="mock-close-icon" />,
}));

// Mock i18n
vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}));

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

const baseTabs = [
  { path: "/src/a.ts", content: "", dirty: false },
  { path: "/src/b.ts", content: "", dirty: true },
  { path: "/src/c.ts", content: "", dirty: false },
];

const pendingDiffs: Record<string, unknown> = {
  "/src/c.ts": { original: "old", modified: "new" },
};

function makeProps(overrides: Record<string, unknown> = {}) {
  return {
    tabs: baseTabs,
    activeTabPath: "/src/a.ts",
    onTabSelect: vi.fn(),
    onTabClose: vi.fn(),
    pendingDiffs: {} as Record<string, unknown>,
    ...overrides,
  } as const;
}

function getTabElements() {
  return screen.getAllByRole("tab");
}

function getTabForPath(path: string): HTMLElement {
  return screen.getByTitle(path);
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe("TabbedEditorTabBar", () => {
  it("renders all tabs", () => {
    const props = makeProps();
    render(<TabbedEditorTabBar {...props} />);
    expect(getTabElements()).toHaveLength(3);
    expect(screen.getByText("src/a.ts")).toBeTruthy();
    expect(screen.getByText("src/b.ts")).toBeTruthy();
    expect(screen.getByText("src/c.ts")).toBeTruthy();
  });

  it("highlights the active tab", () => {
    const props = makeProps();
    render(<TabbedEditorTabBar {...props} />);
    const tabs = getTabElements();
    // Active tab is the first one (/src/a.ts)
    expect(tabs[0].className).toContain("Active");
    expect(tabs[1].className).not.toContain("Active");
    expect(tabs[2].className).not.toContain("Active");
  });

  it("shows dirty dot for dirty tabs", () => {
    const props = makeProps();
    render(<TabbedEditorTabBar {...props} />);
    const tabB = getTabForPath("/src/b.ts");
    // dirty tab renders a span with a 'dirtyDot' CSS class
    expect(tabB.querySelector('[class*="dirtyDot"]')).toBeTruthy();

    const tabA = getTabForPath("/src/a.ts");
    expect(tabA.querySelector('[class*="dirtyDot"]')).toBeFalsy();
  });

  it("shows diff icon for tabs with pending diffs", () => {
    const props = makeProps({ pendingDiffs });
    render(<TabbedEditorTabBar {...props} />);
    const tabC = getTabForPath("/src/c.ts");
    expect(
      within(tabC).queryByTestId("mock-diff-icon"),
    ).toBeTruthy();

    const tabA = getTabForPath("/src/a.ts");
    expect(
      within(tabA).queryByTestId("mock-diff-icon"),
    ).toBeFalsy();
  });

  it("prioritises diff icon over dirty dot", () => {
    const props = makeProps({ pendingDiffs });
    render(<TabbedEditorTabBar {...props} />);
    const tabC = getTabForPath("/src/c.ts");
    // Tab C has a pending diff → diff icon, not dirty dot
    expect(within(tabC).queryByTestId("mock-diff-icon")).toBeTruthy();
    expect(tabC.querySelector('[class*="dirtyDot"]')).toBeFalsy();
  });

  it("calls onTabSelect when a tab is clicked", () => {
    const onTabSelect = vi.fn();
    const props = makeProps({ onTabSelect });
    render(<TabbedEditorTabBar {...props} />);
    fireEvent.click(screen.getByText("src/b.ts"));
    expect(onTabSelect).toHaveBeenCalledWith("/src/b.ts");
  });

  it("calls onTabClose when the close button is clicked", () => {
    const onTabClose = vi.fn();
    const props = makeProps({ onTabClose });
    render(<TabbedEditorTabBar {...props} />);
    const closeBtns = screen.getAllByRole("button", { name: "coding.closeTab" });
    fireEvent.click(closeBtns[0]);
    expect(onTabClose).toHaveBeenCalledWith("/src/a.ts");
  });

  it("does not call onTabSelect when close button is clicked (stops propagation)", () => {
    const onTabSelect = vi.fn();
    const onTabClose = vi.fn();
    const props = makeProps({ onTabSelect, onTabClose });
    render(<TabbedEditorTabBar {...props} />);
    const closeBtns = screen.getAllByRole("button", { name: "coding.closeTab" });
    fireEvent.click(closeBtns[0]);
    expect(onTabSelect).not.toHaveBeenCalled();
    expect(onTabClose).toHaveBeenCalled();
  });

  it("supports keyboard navigation (Enter triggers onTabSelect)", () => {
    const onTabSelect = vi.fn();
    const props = makeProps({ onTabSelect });
    render(<TabbedEditorTabBar {...props} />);
    const tabEl = screen.getByText("src/b.ts").closest('[role="tab"]')!;
    fireEvent.keyDown(tabEl, { key: "Enter" });
    expect(onTabSelect).toHaveBeenCalledWith("/src/b.ts");
  });

  it("does not call onTabSelect for non-Enter keys", () => {
    const onTabSelect = vi.fn();
    const props = makeProps({ onTabSelect });
    render(<TabbedEditorTabBar {...props} />);
    const tabEl = screen.getByText("src/b.ts").closest('[role="tab"]')!;
    fireEvent.keyDown(tabEl, { key: " " });
    expect(onTabSelect).not.toHaveBeenCalled();
  });
});