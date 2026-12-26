import { describe, it, expect, vi, beforeEach } from "vitest";
import { skillApi, invalidateSkillCache } from "./skill";
import type { SkillSpec, PoolSkillSpec } from "../types";

// vi.mock factories are hoisted; use vi.hoisted so the mock fn is available.
const { mockRequest } = vi.hoisted(() => ({
  mockRequest: vi.fn(),
}));

vi.mock("../request", () => ({
  request: mockRequest,
  upload: vi.fn(),
  stream: vi.fn(),
}));

const skillSpecFixture: SkillSpec = {
  name: "demo",
  content: "# demo",
  source: "builtin",
  enabled: true,
};

const poolSkillFixture: PoolSkillSpec = {
  name: "pool-demo",
  content: "# pool",
  source: "builtin",
  protected: false,
};

describe("invalidateSkillCache", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    // Clear all cache between tests
    invalidateSkillCache();
  });

  it("clears agent-specific cache so next listSkills hits the network", async () => {
    mockRequest.mockResolvedValue([skillSpecFixture]);

    // First call populates the cache
    await skillApi.listSkills("agent-1");
    expect(mockRequest).toHaveBeenCalledTimes(1);

    // Second call should hit cache (no new request)
    await skillApi.listSkills("agent-1");
    expect(mockRequest).toHaveBeenCalledTimes(1);

    // Invalidate agent cache
    invalidateSkillCache({ agentId: "agent-1" });

    // Third call should hit network again
    await skillApi.listSkills("agent-1");
    expect(mockRequest).toHaveBeenCalledTimes(2);
  });

  it("clears all skill cache when called with no options", async () => {
    mockRequest.mockResolvedValue([skillSpecFixture]);

    await skillApi.listSkills("agent-x");
    expect(mockRequest).toHaveBeenCalledTimes(1);

    // Cache hit
    await skillApi.listSkills("agent-x");
    expect(mockRequest).toHaveBeenCalledTimes(1);

    // Clear all
    invalidateSkillCache();

    await skillApi.listSkills("agent-x");
    expect(mockRequest).toHaveBeenCalledTimes(2);
  });

  it("clears pool cache when called with { pool: true }", async () => {
    mockRequest.mockResolvedValue([poolSkillFixture]);

    await skillApi.listSkillPoolSkills();
    expect(mockRequest).toHaveBeenCalledTimes(1);

    // Cache hit
    await skillApi.listSkillPoolSkills();
    expect(mockRequest).toHaveBeenCalledTimes(1);

    invalidateSkillCache({ pool: true });

    await skillApi.listSkillPoolSkills();
    expect(mockRequest).toHaveBeenCalledTimes(2);
  });

  it("clears workspaces cache when called with { workspaces: true }", async () => {
    mockRequest.mockResolvedValue([]);

    await skillApi.listSkillWorkspaces();
    expect(mockRequest).toHaveBeenCalledTimes(1);

    await skillApi.listSkillWorkspaces();
    expect(mockRequest).toHaveBeenCalledTimes(1);

    invalidateSkillCache({ workspaces: true });

    await skillApi.listSkillWorkspaces();
    expect(mockRequest).toHaveBeenCalledTimes(2);
  });

  it("does not clear pool cache when called with only { agentId }", async () => {
    mockRequest.mockResolvedValue([poolSkillFixture]);

    await skillApi.listSkillPoolSkills();
    expect(mockRequest).toHaveBeenCalledTimes(1);

    // Invalidate agent cache only — pool cache should survive
    invalidateSkillCache({ agentId: "some-agent" });

    await skillApi.listSkillPoolSkills();
    expect(mockRequest).toHaveBeenCalledTimes(1); // still cached
  });

  it("does not clear agent cache when called with only { pool: true }", async () => {
    mockRequest.mockResolvedValue([skillSpecFixture]);

    await skillApi.listSkills("agent-y");
    expect(mockRequest).toHaveBeenCalledTimes(1);

    // Invalidate pool only — agent cache should survive
    invalidateSkillCache({ pool: true });

    await skillApi.listSkills("agent-y");
    expect(mockRequest).toHaveBeenCalledTimes(1); // still cached
  });
});
