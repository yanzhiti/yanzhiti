import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { SkillEvolutionDrawer } from "./SkillEvolutionDrawer";

vi.mock("../../../../api/modules/skillEvolution", () => ({
  skillEvolutionApi: {
    history: vi.fn(),
    diff: vi.fn(),
    rollback: vi.fn(),
  },
}));

import { skillEvolutionApi } from "../../../../api/modules/skillEvolution";

const skills = [{ name: "demo", display_name: "Demo Skill" }];

describe("SkillEvolutionDrawer", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    (skillEvolutionApi.history as any).mockResolvedValue({ history: [] });
  });

  it("renders the drawer trigger when open", async () => {
    render(
      <SkillEvolutionDrawer open={true} onClose={() => {}} skills={skills} />,
    );
    expect(await screen.findByText("技能演化 (MindMemOS)")).toBeInTheDocument();
  });

  it("shows empty state when no evolution history", async () => {
    render(
      <SkillEvolutionDrawer open={true} onClose={() => {}} skills={skills} />,
    );
    // expand the first skill panel to reveal its history area
    const header = await screen.findByText("Demo Skill");
    fireEvent.click(header);
    expect(await screen.findByText("暂无演化历史")).toBeInTheDocument();
  });

  it("fetches history for each skill on open", async () => {
    render(
      <SkillEvolutionDrawer open={true} onClose={() => {}} skills={skills} />,
    );
    await waitFor(() => {
      expect(skillEvolutionApi.history).toHaveBeenCalledWith("demo");
    });
  });

  it("invokes onClose when drawer is dismissed", async () => {
    const onClose = vi.fn();
    render(
      <SkillEvolutionDrawer open={true} onClose={onClose} skills={skills} />,
    );
    // antd Drawer close button has role button with aria-label "Close"
    const closeBtn = await screen.findByRole("button", { name: /close/i });
    fireEvent.click(closeBtn);
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });
});
