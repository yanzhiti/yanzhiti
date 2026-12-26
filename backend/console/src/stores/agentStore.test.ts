import { describe, it, expect, beforeEach } from "vitest";
import { useAgentStore } from "./agentStore";
import type { AgentSummary } from "@/api/types/agents";

const mockAgent = (id: string): AgentSummary =>
  ({ id, name: `Agent ${id}` }) as AgentSummary;

describe("agentStore", () => {
  beforeEach(() => {
    // Reset to initial state before each test
    useAgentStore.setState({
      selectedAgent: "default",
      agents: [],
    });
  });

  // ---------------------------------------------------------------------------
  // Initial state
  // ---------------------------------------------------------------------------

  it('initial selectedAgent is "default"', () => {
    expect(useAgentStore.getState().selectedAgent).toBe("default");
  });

  it("initial agents is an empty array", () => {
    expect(useAgentStore.getState().agents).toEqual([]);
  });

  // ---------------------------------------------------------------------------
  // setSelectedAgent
  // ---------------------------------------------------------------------------

  it("setSelectedAgent updates selectedAgent", () => {
    useAgentStore.getState().setSelectedAgent("agent-123");
    expect(useAgentStore.getState().selectedAgent).toBe("agent-123");
  });

  // ---------------------------------------------------------------------------
  // setAgents
  // ---------------------------------------------------------------------------

  it("setAgents replaces the entire agents list", () => {
    const agents = [mockAgent("1"), mockAgent("2")];
    useAgentStore.getState().setAgents(agents);
    expect(useAgentStore.getState().agents).toEqual(agents);
  });

  it("setAgents with empty array clears the list", () => {
    useAgentStore.getState().setAgents([mockAgent("1")]);
    useAgentStore.getState().setAgents([]);
    expect(useAgentStore.getState().agents).toEqual([]);
  });

  // ---------------------------------------------------------------------------
  // addAgent
  // ---------------------------------------------------------------------------

  it("addAgent appends to the end of the list", () => {
    useAgentStore.getState().setAgents([mockAgent("1")]);
    useAgentStore.getState().addAgent(mockAgent("2"));
    expect(useAgentStore.getState().agents).toHaveLength(2);
    expect(useAgentStore.getState().agents[1].id).toBe("2");
  });

  it("addAgent on empty list results in length 1", () => {
    useAgentStore.getState().addAgent(mockAgent("1"));
    expect(useAgentStore.getState().agents).toHaveLength(1);
  });

  // ---------------------------------------------------------------------------
  // removeAgent
  // ---------------------------------------------------------------------------

  it("removeAgent removes the agent with matching id", () => {
    useAgentStore
      .getState()
      .setAgents([mockAgent("1"), mockAgent("2"), mockAgent("3")]);
    useAgentStore.getState().removeAgent("2");
    const ids = useAgentStore.getState().agents.map((a) => a.id);
    expect(ids).toEqual(["1", "3"]);
  });

  it("removeAgent with non-existent id does not throw and list is unchanged", () => {
    useAgentStore.getState().setAgents([mockAgent("1")]);
    useAgentStore.getState().removeAgent("999");
    expect(useAgentStore.getState().agents).toHaveLength(1);
  });

  // ---------------------------------------------------------------------------
  // updateAgent
  // ---------------------------------------------------------------------------

  it("updateAgent modifies fields of the matching agent", () => {
    useAgentStore.getState().setAgents([mockAgent("1"), mockAgent("2")]);
    useAgentStore.getState().updateAgent("1", { name: "Updated Name" });
    const agent = useAgentStore.getState().agents.find((a) => a.id === "1");
    expect(agent?.name).toBe("Updated Name");
  });

  it("updateAgent only modifies the target, leaving others unchanged", () => {
    useAgentStore.getState().setAgents([mockAgent("1"), mockAgent("2")]);
    useAgentStore.getState().updateAgent("1", { name: "New Name" });
    const agent2 = useAgentStore.getState().agents.find((a) => a.id === "2");
    expect(agent2?.name).toBe("Agent 2");
  });

  it("updateAgent with non-existent id does not throw and list is unchanged", () => {
    useAgentStore.getState().setAgents([mockAgent("1")]);
    expect(() =>
      useAgentStore.getState().updateAgent("999", { name: "Ghost" }),
    ).not.toThrow();
    expect(useAgentStore.getState().agents).toHaveLength(1);
  });

  // ---------------------------------------------------------------------------
  // setAgents — auto-reset stale selectedAgent (regression: yanzhiti-spark bug)
  // ---------------------------------------------------------------------------

  it("setAgents auto-resets selectedAgent when current id is not in the new list", () => {
    // Simulate the production bug: a previous session persisted a stale
    // agent id (e.g. "yanzhiti-spark") that no longer exists on the server.
    useAgentStore.setState({ selectedAgent: "yanzhiti-spark" });

    // The server's known agents list does NOT include the stale id.
    useAgentStore
      .getState()
      .setAgents([mockAgent("default"), mockAgent("bot")]);

    expect(useAgentStore.getState().selectedAgent).toBe("default");
  });

  it("setAgents keeps the current selectedAgent when it is in the new list", () => {
    useAgentStore.setState({ selectedAgent: "bot" });
    useAgentStore
      .getState()
      .setAgents([mockAgent("default"), mockAgent("bot")]);

    expect(useAgentStore.getState().selectedAgent).toBe("bot");
  });

  it("setAgents with empty list preserves selectedAgent (loading state)", () => {
    useAgentStore.setState({ selectedAgent: "yanzhiti-spark" });
    useAgentStore.getState().setAgents([]);

    // Empty list means "haven't loaded yet" — must not reset, otherwise
    // a transient network error would silently bounce the user off their
    // last-known agent.
    expect(useAgentStore.getState().selectedAgent).toBe("yanzhiti-spark");
  });

  it("setAgents auto-reset also rewrites yanzhiti-last-used-agent in localStorage", () => {
    localStorage.setItem("yanzhiti-last-used-agent", "yanzhiti-spark");
    useAgentStore.setState({ selectedAgent: "yanzhiti-spark" });

    useAgentStore.getState().setAgents([mockAgent("default")]);

    // The persist middleware should pick up the new selectedAgent on the
    // next flush; the dedicated last-used key must mirror it so newly
    // opened tabs don't re-introduce the stale id.
    expect(localStorage.getItem("yanzhiti-last-used-agent")).toBe("default");
  });
});
