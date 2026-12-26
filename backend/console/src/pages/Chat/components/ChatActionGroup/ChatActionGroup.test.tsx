import { describe, it, expect, vi } from "vitest";
import { renderWithProviders } from "@/test/common_setup";

vi.mock("../../ChatSessionDrawer", () => ({ default: () => null }));
vi.mock("../../ChatSearchPanel", () => ({ default: () => null }));

import ChatActionGroup from "./index";

describe("ChatActionGroup", () => {
  it("renders without crash", () => {
    expect(() => renderWithProviders(<ChatActionGroup />)).not.toThrow();
  });

  it("renders new chat icon button", () => {
    renderWithProviders(<ChatActionGroup />);
    // spark-icons render lucide <svg> (no data-icon attribute)
    expect(document.querySelector("svg")).toBeInTheDocument();
  });

  it("renders search icon button", () => {
    renderWithProviders(<ChatActionGroup />);
    expect(document.querySelectorAll("svg").length).toBeGreaterThanOrEqual(2);
  });

  it("renders history icon button", () => {
    renderWithProviders(<ChatActionGroup />);
    expect(
      document.querySelector('[aria-label="chat.chatHistoryTooltip"]'),
    ).toBeInTheDocument();
  });
});
