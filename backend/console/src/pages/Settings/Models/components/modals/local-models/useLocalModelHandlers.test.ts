import { describe, it, expect, vi, beforeEach } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";
import { useLocalModelHandlers } from "./useLocalModelHandlers";
import type { LocalModelManageModalProps } from "./useLocalModelHandlers";

// ── mocks ────────────────────────────────────────────────────────────────
// vi.mock factories are hoisted above all variable declarations, so referencing
// a top-level const throws "Cannot access before initialization". vi.hoisted
// lifts the mock values into the hoisted phase so the factories can use them.
const { mockApi, messageMock } = vi.hoisted(() => ({
  mockApi: {
    getLocalModelConfig: vi.fn(),
    listRecommendedLocalModels: vi.fn(),
    getLocalServerStatus: vi.fn(),
    getLocalServerUpdateStatus: vi.fn(),
    getLlamacppDownloadProgress: vi.fn(),
    getLocalModelDownloadProgress: vi.fn(),
    configureLocalModelSettings: vi.fn(),
    startLlamacppDownload: vi.fn(),
    cancelLlamacppDownload: vi.fn(),
    startLocalModelDownload: vi.fn(),
    cancelLocalModelDownload: vi.fn(),
    startLocalServer: vi.fn(),
    stopLocalServer: vi.fn(),
    deleteLocalModel: vi.fn(),
  },
  messageMock: {
    success: vi.fn(),
    warning: vi.fn(),
    error: vi.fn(),
  },
}));

vi.mock("@/api", () => ({ default: mockApi }));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({ t: (k: string) => k }),
}));

vi.mock("@/hooks/useAppMessage", () => ({
  useAppMessage: () => ({ message: messageMock }),
}));

// ── fixtures ──────────────────────────────────────────────────────────────
const completedDownload = {
  status: "completed" as const,
  model_name: null,
  downloaded_bytes: 0,
  total_bytes: null,
  speed_bytes_per_sec: 0,
  source: null,
  error: null,
  local_path: null,
};

const installedServer = {
  available: false,
  installable: true,
  installed: true,
  port: null,
  model_name: null,
  message: null,
};

function makeProps(
  overrides: Partial<LocalModelManageModalProps> = {},
): LocalModelManageModalProps {
  return {
    provider: {
      key: "local",
      name: "Local",
      generate_kwargs: {},
    } as unknown as LocalModelManageModalProps["provider"],
    open: true,
    onClose: vi.fn(),
    onSaved: vi.fn(),
    ...overrides,
  };
}

describe("useLocalModelHandlers", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockApi.getLocalModelConfig.mockResolvedValue({
      max_context_length: 65536,
      port: 8080,
    });
    mockApi.listRecommendedLocalModels.mockResolvedValue([]);
    mockApi.getLocalServerStatus.mockResolvedValue(installedServer);
    mockApi.getLocalServerUpdateStatus.mockResolvedValue({ has_update: false });
    mockApi.getLlamacppDownloadProgress.mockResolvedValue(completedDownload);
    mockApi.getLocalModelDownloadProgress.mockResolvedValue(completedDownload);
  });

  it("returns all expected state values", async () => {
    // Use open:false so initial-data-fetch effects don't fire and mutate state
    // before we read result.current. This test verifies the initial shape of
    // the return value; "fires initial data fetch effects when open" covers
    // the open=true behavior.
    const { result } = renderHook(() =>
      useLocalModelHandlers(makeProps({ open: false })),
    );

    const r = result.current;
    expect(r.localModels).toEqual([]);
    expect(r.customModelRepoId).toBe("");
    expect(r.customModelSource).toBe("huggingface");
    expect(r.loadingLocal).toBe(false);
    expect(r.loadingStatus).toBe(false);
    expect(r.loadingLocalConfig).toBe(false);
    expect(r.serverStatus).toBeNull();
    expect(r.serverUpdateStatus).toBeNull();
    expect(r.llamacppDownload).toBeNull();
    expect(r.modelDownload).toBeNull();
    expect(r.startingModelName).toBeNull();
    expect(r.deletingModelName).toBeNull();
    expect(r.stoppingServer).toBe(false);
    expect(r.advancedOpen).toBe(false);
    expect(r.advancedSaving).toBe(false);
    expect(r.maxContextLength).toBe(65536);
    expect(r.savedMaxContextLength).toBe(65536);
    expect(r.serverPort).toBeNull();
    expect(r.savedServerPort).toBeNull();
    expect(r.generateKwargsText).toBe("");
    expect(r.savedGenerateKwargsText).toBe("");
    expect(r.generateKwargsError).toBeNull();
    expect(typeof r.t).toBe("function");
  });

  it("returns all expected setters", async () => {
    const { result } = renderHook(() => useLocalModelHandlers(makeProps()));

    const r = result.current;
    expect(typeof r.setCustomModelRepoId).toBe("function");
    expect(typeof r.setCustomModelSource).toBe("function");
    expect(typeof r.setAdvancedOpen).toBe("function");
    expect(typeof r.setMaxContextLength).toBe("function");
    expect(typeof r.setServerPort).toBe("function");
    expect(typeof r.setGenerateKwargsText).toBe("function");
  });

  it("returns all expected handlers", async () => {
    const { result } = renderHook(() => useLocalModelHandlers(makeProps()));

    const r = result.current;
    expect(typeof r.handleClose).toBe("function");
    expect(typeof r.handleStartLlamacppDownload).toBe("function");
    expect(typeof r.handleCancelLlamacppDownload).toBe("function");
    expect(typeof r.handleStopServer).toBe("function");
    expect(typeof r.handleStartModelDownload).toBe("function");
    expect(typeof r.handleStartServer).toBe("function");
    expect(typeof r.handleDeleteModel).toBe("function");
    expect(typeof r.handleStartCustomModelDownload).toBe("function");
    expect(typeof r.handleCancelModelDownload).toBe("function");
    expect(typeof r.handleSaveMaxContextLength).toBe("function");
    expect(typeof r.handleSaveServerPort).toBe("function");
    expect(typeof r.handleSaveGenerateKwargs).toBe("function");
  });

  it("returns all expected derived values", async () => {
    const { result } = renderHook(() => useLocalModelHandlers(makeProps()));

    const r = result.current;
    expect(typeof r.isModelDownloading).toBe("boolean");
    expect(typeof r.isServerBusy).toBe("boolean");
    expect(typeof r.isRuntimeInstallable).toBe("boolean");
    expect(typeof r.isRuntimeInstalled).toBe("boolean");
    expect(typeof r.runtimeLockedMessage).toBe("string");
    expect(typeof r.isCustomDownloadDisabled).toBe("boolean");
    expect(typeof r.downloadedModelCount).toBe("number");
    expect(r.currentRunningModelName).toBeNull();
    expect(r.currentModelDownloadPercent).toBeNull();
    // currentModelDownloadName always a string
    expect(typeof r.currentModelDownloadName).toBe("string");
  });

  it("fires initial data fetch effects when open", async () => {
    renderHook(() => useLocalModelHandlers(makeProps({ open: true })));

    await waitFor(() =>
      expect(mockApi.getLocalServerStatus).toHaveBeenCalled(),
    );
    expect(mockApi.getLocalModelConfig).toHaveBeenCalled();
    expect(mockApi.listRecommendedLocalModels).toHaveBeenCalled();
    expect(mockApi.getLlamacppDownloadProgress).toHaveBeenCalled();
    expect(mockApi.getLocalModelDownloadProgress).toHaveBeenCalled();
  });

  it("does not fire initial fetch effects when closed", async () => {
    renderHook(() => useLocalModelHandlers(makeProps({ open: false })));

    // give any potential effect a chance to run
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(mockApi.getLocalModelConfig).not.toHaveBeenCalled();
    expect(mockApi.listRecommendedLocalModels).not.toHaveBeenCalled();
    expect(mockApi.getLocalServerStatus).not.toHaveBeenCalled();
  });
});
