import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderWithProviders } from "@/test/common_setup";
import { ProviderConfigModal } from "./ProviderConfigModal";

// ---------------------------------------------------------------------------
// Mocks
// ---------------------------------------------------------------------------

const mockConfigureProvider = vi.fn();
const mockTestProviderConnection = vi.fn();

vi.mock("@/api", () => ({
  default: {
    configureProvider: (...args: any[]) => mockConfigureProvider(...args),
    testProviderConnection: (...args: any[]) =>
      mockTestProviderConnection(...args),
  },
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
// Fixture — a provider whose URL is frozen (disabled) and that supports a
// connection check, matching the "Zhipu Coding Plan" configuration dialog.
// ---------------------------------------------------------------------------

const provider = {
  id: "zhipu-coding-plan",
  name: "Zhipu Coding Plan (Z.AI)",
  api_key: "",
  api_key_prefix: undefined,
  base_url: "https://api.z.ai/api/coding/paas/v4",
  is_custom: false,
  freeze_url: true,
  chat_model: "ZhipuCodingModel",
  support_connection_check: true,
  generate_kwargs: {},
  custom_headers: {},
  auth_mode: "api_key" as const,
  meta: {},
};

function setupDefaultMocks() {
  mockConfigureProvider.mockResolvedValue({});
  mockTestProviderConnection.mockResolvedValue({ success: true });
}

describe("ProviderConfigModal save button", () => {
  beforeEach(() => {
    setupDefaultMocks();
  });

  afterEach(() => {
    vi.clearAllMocks();
  });

  it("enables the save button after the user enters an API key (no formDirty gate)", async () => {
    const user = userEvent.setup();
    const onSaved = vi.fn();

    renderWithProviders(
      <ProviderConfigModal
        provider={provider as any}
        activeModels={null}
        open
        onClose={vi.fn()}
        onSaved={onSaved}
      />,
    );

    // Save button must be present and NOT disabled before any input.
    const saveButton = await screen.findByText("models.save");
    const saveBtn = saveButton.closest("button")!;
    expect(saveBtn).not.toBeDisabled();

    // Type into the API key field.
    const apiKeyInput = await screen.findByPlaceholderText(
      "models.enterApiKeyOptional",
    );
    await user.type(apiKeyInput, "51cb6dc7150e46b7a0b297bb681d00f1.Wya6fqwFFHhyoDKw");

    // Save button stays enabled and clicking it stores the API key.
    expect(saveBtn).not.toBeDisabled();
    await user.click(saveBtn);

    await waitFor(() => {
      expect(mockConfigureProvider).toHaveBeenCalledTimes(1);
    });

    expect(mockConfigureProvider).toHaveBeenCalledWith("zhipu-coding-plan", {
      api_key: "51cb6dc7150e46b7a0b297bb681d00f1.Wya6fqwFFHhyoDKw",
      base_url: "https://api.z.ai/api/coding/paas/v4",
      chat_model: "ZhipuCodingModel",
      generate_kwargs: {},
      custom_headers: {},
      auth_mode: undefined,
    });
    expect(onSaved).toHaveBeenCalledTimes(1);
  });

  it("still saves when no connection check is configured", async () => {
    const user = userEvent.setup();
    const onSaved = vi.fn();

    renderWithProviders(
      <ProviderConfigModal
        provider={{ ...provider, support_connection_check: false } as any}
        activeModels={null}
        open
        onClose={vi.fn()}
        onSaved={onSaved}
      />,
    );

    const saveBtn = (await screen.findByText("models.save")).closest(
      "button",
    )!;
    expect(saveBtn).not.toBeDisabled();

    const apiKeyInput = await screen.findByPlaceholderText(
      "models.enterApiKeyOptional",
    );
    await user.type(apiKeyInput, "sk-test-key");

    await user.click(saveBtn);

    await waitFor(() => {
      expect(mockConfigureProvider).toHaveBeenCalledTimes(1);
    });
    expect(mockTestProviderConnection).not.toHaveBeenCalled();
    expect(onSaved).toHaveBeenCalledTimes(1);
  });
});
