import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { screen, waitFor, act, fireEvent } from "@testing-library/react";
import { renderWithProviders } from "@/test/common_setup";
import PlanUsageBadge from "./PlanUsageBadge";

// --- Hoisted module-level mocks (stable references across re-renders) ---
const {
  mockGetTokenUsage,
  mockGetActiveModels,
  mockT,
} = vi.hoisted(() => ({
  mockGetTokenUsage: vi.fn(),
  mockGetActiveModels: vi.fn(),
  mockT: vi.fn((key: string, fallback?: string) => fallback ?? key),
}));

vi.mock("@/api/modules/tokenUsage", () => ({
  tokenUsageApi: {
    getTokenUsage: (...args: unknown[]) => mockGetTokenUsage(...args),
  },
}));

vi.mock("@/api/modules/provider", () => ({
  providerApi: {
    getActiveModels: (...args: unknown[]) => mockGetActiveModels(...args),
  },
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: mockT, i18n: { language: "zh" } }),
}));

function makeSummary(overrides: Record<string, unknown> = {}) {
  return {
    total_prompt_tokens: 100,
    total_completion_tokens: 50,
    total_calls: 3,
    plan_quota: 1000000,
    duration_used_min: 1109,
    duration_quota_min: 4000,
    duration_reset_at: "08-15 22:17",
    primary_model: "glm-5.2",
    level: "FREE",
    supported: true,
    models: [
      {
        model: "glm-5.2",
        period_label: "5小时",
        token_used: 50,
        token_quota: 100,
        token_percent: 50,
        reset_at: "08-03 12:25",
      },
    ],
    by_model: {},
    by_date: {},
    ...overrides,
  };
}

describe("PlanUsageBadge — model switching follows usage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockT.mockImplementation((key: string, fallback?: string) => fallback ?? key);
    // Default: backend active model is glm-5.2
    mockGetActiveModels.mockResolvedValue({
      active_llm: { provider_id: "dashscope", model: "glm-5.2" },
    });
    mockGetTokenUsage.mockResolvedValue(makeSummary());
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("fetches usage for the current active model on mount", async () => {
    renderWithProviders(<PlanUsageBadge />);
    await waitFor(() => expect(mockGetTokenUsage).toHaveBeenCalled());
    // First call resolves the active model, second (actual fetch) passes model.
    const calls = mockGetTokenUsage.mock.calls as Array<Array<unknown>>;
    const fetchCall = calls.find((c) => {
      const p = c[0] as { model?: string };
      return p && typeof p === "object" && "start_date" in p;
    });
    expect(fetchCall).toBeTruthy();
    expect((fetchCall![0] as { model?: string }).model).toBe("glm-5.2");
  });

  it("follows the model when a model-switched event carries a new model", async () => {
    renderWithProviders(<PlanUsageBadge />);
    await waitFor(() => expect(mockGetTokenUsage).toHaveBeenCalledTimes(1));
    mockGetTokenUsage.mockResolvedValue(
      makeSummary({
        primary_model: "gpt-4o",
        supported: true,
        models: [
          {
            model: "gpt-4o",
            period_label: "每日",
            token_used: 10,
            token_quota: 200,
            token_percent: 5,
            reset_at: "08-04 00:00",
          },
        ],
      }),
    );

    act(() => {
      window.dispatchEvent(
        new CustomEvent("model-switched", { detail: { model: "gpt-4o" } }),
      );
    });

    await waitFor(() => expect(mockGetTokenUsage).toHaveBeenCalledTimes(2));
    const fetchCall = (mockGetTokenUsage.mock.calls as Array<Array<unknown>>).find(
      (c) => {
        const p = c[0] as { model?: string };
        return p && typeof p === "object" && "start_date" in p && p.model === "gpt-4o";
      },
    );
    expect(fetchCall).toBeTruthy();
  });

  it("shows 'not supported' when the switched model has no token records", async () => {
    renderWithProviders(<PlanUsageBadge />);
    await waitFor(() => expect(mockGetTokenUsage).toHaveBeenCalledTimes(1));
    mockGetTokenUsage.mockResolvedValue(
      makeSummary({ primary_model: "local-model", supported: false, models: [] }),
    );

    act(() => {
      window.dispatchEvent(
        new CustomEvent("model-switched", { detail: { model: "local-model" } }),
      );
    });

    await waitFor(() => expect(mockGetTokenUsage).toHaveBeenCalledTimes(2));
    // Open the drawer to inspect the content.
    const badge = screen.getByText(/用量/);
    act(() => {
      fireEvent.click(badge);
    });
    await waitFor(() =>
      expect(screen.getByText(/不支持/)).toBeTruthy(),
    );
  });

  it("re-fetches when the refresh button is clicked", async () => {
    renderWithProviders(<PlanUsageBadge />);
    await waitFor(() => expect(mockGetTokenUsage).toHaveBeenCalledTimes(1));

    mockGetTokenUsage.mockResolvedValue(
      makeSummary({
        primary_model: "glm-5.2",
        duration_used_min: 2222, // distinct value proving a fresh pull
        models: [
          {
            model: "glm-5.2",
            period_label: "每周",
            token_used: 7,
            token_quota: 100,
            token_percent: 7,
            reset_at: "08-10 00:00",
          },
        ],
      }),
    );

    const refreshBtn = screen.getByLabelText(/刷新/);
    act(() => {
      fireEvent.click(refreshBtn);
    });

    await waitFor(() => expect(mockGetTokenUsage).toHaveBeenCalledTimes(2));
    // Open the drawer to confirm the refreshed value rendered.
    const badge = screen.getByText(/用量/);
    act(() => {
      fireEvent.click(badge);
    });
    await waitFor(() => expect(screen.getByText(/2,222/)).toBeTruthy());
  });
});
