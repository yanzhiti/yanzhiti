import { readFileSync } from "node:fs";
import path from "node:path";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, waitFor } from "@testing-library/react";
import { MermaidCodeBlock } from "./MermaidCodeBlock";

const { initialize, renderMock } = vi.hoisted(() => ({
  initialize: vi.fn(),
  renderMock: vi.fn(async () => ({
    svg: '<svg data-testid="diagram"><text>diagram</text></svg>',
  })),
}));

vi.mock("mermaid", () => ({
  default: { initialize, render: renderMock },
}));

describe("MermaidCodeBlock", () => {
  beforeEach(() => {
    initialize.mockClear();
    renderMock.mockClear();
  });

  it("按需加载 mermaid 并渲染出图形", async () => {
    const { container } = render(<MermaidCodeBlock chart="graph TD; A-->B;" />);
    await waitFor(() => expect(renderMock).toHaveBeenCalled());
    expect(initialize).toHaveBeenCalled();
    await waitFor(() =>
      expect(container.querySelector('[data-testid="diagram"]')).toBeTruthy(),
    );
  });

  it("不得改回静态 import（否则约 3.6MB 回到首屏）", () => {
    const src = readFileSync(
      path.resolve(__dirname, "MermaidCodeBlock.tsx"),
      "utf-8",
    );
    expect(src).not.toMatch(/^import mermaid from ["']mermaid["']/m);
    expect(src).toContain('import("mermaid")');
  });
});
