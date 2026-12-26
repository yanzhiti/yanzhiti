import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderWithProviders } from "@/test/common_setup";
import { ModelsSection } from "./ModelsSection";

// ---------------------------------------------------------------------------
// Mocks
// ---------------------------------------------------------------------------

const mockSetActiveLlm = vi.fn();
const mockGetActiveModels = vi.fn();

vi.mock("@/api", () => ({
  default: {
    setActiveLlm: (...args: any[]) => mockSetActiveLlm(...args),
    getActiveModels: (...args: any[]) => mockGetActiveModels(...args),
  },
}));

vi.mock("@/utils/freeModelSwitchWarning", () => ({
  confirmFreeModelSwitch: vi.fn(() => Promise.resolve(true)),
}));

vi.mock("@/hooks/useAppMessage", () => ({
  useAppMessage: () => ({ message: { success: vi.fn(), error: vi.fn() } }),
}));

vi.mock("@/contexts/ThemeContext", () => ({
  useTheme: () => ({ isDark: false }),
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}));

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

const provider = {
  id: "zhipu-cn-codingplan",
  name: "Zhipu",
  api_key: "sk-xxx",
  is_custom: false,
  require_api_key: true,
  models: [{ id: "glm-5.2", name: "GLM-5.2" }],
  extra_models: [],
};

const anotherProvider = {
  id: "openai",
  name: "OpenAI",
  api_key: "sk-yyy",
  is_custom: false,
  require_api_key: true,
  models: [{ id: "gpt-4", name: "GPT-4" }],
  extra_models: [],
};

function setupDefaultMocks() {
  mockSetActiveLlm.mockResolvedValue({});
  // Agent "default" already has an explicit override → the backend would NOT
  // sync a global-only change to it. Return some existing fusion experts so we
  // can assert they are preserved when propagating.
  mockGetActiveModels.mockResolvedValue({
    active_llm: { provider_id: "zhipu-cn-codingplan", model: "glm-5.2" },
    fusion_models: [
      { provider_id: "lmstudio", model: "lfm2.5-2.6b-mlx@4bit" },
    ],
  });
}

// ---------------------------------------------------------------------------
// Tests
// ---------------------------------------------------------------------------

describe("ModelsSection default LLM save", () => {
  beforeEach(() => {
    setupDefaultMocks();
  });

  afterEach(() => {
    vi.clearAllMocks();
  });

  it("propagates the chosen model to the default agent (agent scope) in addition to global", async () => {
    const user = userEvent.setup();
    const onSaved = vi.fn();
    renderWithProviders(
      <ModelsSection
        providers={[provider, anotherProvider]}
        activeModels={null}
        onSaved={onSaved}
      />,
    );

    // Select provider
    await user.click(await screen.findByText("models.selectProvider"));
    await user.click(await screen.findByText("Zhipu"));
    // Select model
    await user.click(await screen.findByText("models.selectModel"));
    await user.click(await screen.findByText("GLM-5.2 (glm-5.2)"));
    // Save
    await user.click(screen.getByText("models.save"));

    await waitFor(() => {
      expect(mockSetActiveLlm).toHaveBeenCalledTimes(2);
    });

    // 1) global default is updated
    expect(mockSetActiveLlm).toHaveBeenCalledWith(
      expect.objectContaining({
        provider_id: "zhipu-cn-codingplan",
        model: "glm-5.2",
        scope: "global",
      }),
    );

    // 2) the default agent is also updated so chat actually uses the model
    expect(mockSetActiveLlm).toHaveBeenCalledWith(
      expect.objectContaining({
        provider_id: "zhipu-cn-codingplan",
        model: "glm-5.2",
        scope: "agent",
        agent_id: "default",
      }),
    );

    // existing fusion experts on the agent are preserved
    const agentCall = mockSetActiveLlm.mock.calls.find(
      (c) => c[0]?.scope === "agent",
    );
    expect(agentCall?.[0]?.fusion_models).toEqual([
      { provider_id: "lmstudio", model: "lfm2.5-2.6b-mlx@4bit" },
    ]);
  });
});
