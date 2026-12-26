import { describe, it, expect, vi, beforeEach } from "vitest";
import { renderHook, act, waitFor } from "@testing-library/react";
import type { SkillSpec } from "../../../../../api/types";
import type { TFunction } from "i18next";
import { useSkillsBatch } from "../useSkillsBatch";

// ── mocks ────────────────────────────────────────────────────────────────
const { mockApi, messageMock, modalConfirmMock } = vi.hoisted(() => ({
  mockApi: {
    batchEnableSkills: vi.fn(),
    batchDisableSkills: vi.fn(),
    batchDeleteSkills: vi.fn(),
    getBlockedHistory: vi.fn(),
    getSkillScanner: vi.fn(),
  },
  messageMock: {
    success: vi.fn(),
    warning: vi.fn(),
    error: vi.fn(),
    info: vi.fn(),
    loading: vi.fn(),
    open: vi.fn(),
    destroy: vi.fn(),
  },
  modalConfirmMock: vi.fn(),
}));

vi.mock("@/api", () => ({ default: mockApi }));

vi.mock("@/api/modules/skill", () => ({
  invalidateSkillCache: vi.fn(),
}));

vi.mock("@/utils/scanError", () => ({
  showScanErrorModal: vi.fn(),
  checkScanWarnings: vi.fn(),
}));

vi.mock("@/components/ui", () => ({
  Modal: { confirm: modalConfirmMock },
}));

// ── fixtures ──────────────────────────────────────────────────────────────
const noopT = ((k: string) => k) as unknown as TFunction;

const sampleSkills: SkillSpec[] = [
  {
    name: "alpha",
    content: "",
    source: "user",
    enabled: true,
  },
  {
    name: "beta",
    content: "",
    source: "user",
    enabled: false,
  },
  {
    name: "gamma",
    content: "",
    source: "user",
    enabled: true,
  },
];

function makeBatchProps(overrides?: {
  filteredSkills?: SkillSpec[];
  checkScanWarnings?: (name: string) => Promise<void>;
}) {
  return {
    selectedAgent: "agent-1",
    t: noopT,
    message: messageMock,
    filteredSkills: overrides?.filteredSkills ?? sampleSkills,
    refreshSkills: vi.fn().mockResolvedValue(undefined),
    checkScanWarnings:
      overrides?.checkScanWarnings ?? vi.fn().mockResolvedValue(undefined),
  };
}

describe("useSkillsBatch", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockApi.batchEnableSkills.mockResolvedValue({ results: {} });
    mockApi.batchDisableSkills.mockResolvedValue({ results: {} });
    mockApi.batchDeleteSkills.mockResolvedValue({ results: {} });
  });

  // ── contract stability: return shape ───────────────────────────────────
  it("returns exactly the expected set of keys (contract stability)", () => {
    const { result } = renderHook(() => useSkillsBatch(makeBatchProps()));

    const expectedKeys = [
      "selectedSkills",
      "batchModeEnabled",
      "toggleSelect",
      "clearSelection",
      "selectAll",
      "toggleBatchMode",
      "handleBatchEnable",
      "handleBatchDisable",
      "handleBatchDelete",
    ].sort();

    expect(Object.keys(result.current).sort()).toEqual(expectedKeys);
  });

  // ── initial state ──────────────────────────────────────────────────────
  it("has initial default values for state", () => {
    const { result } = renderHook(() => useSkillsBatch(makeBatchProps()));

    expect(result.current.selectedSkills).toBeInstanceOf(Set);
    expect(result.current.selectedSkills.size).toBe(0);
    expect(result.current.batchModeEnabled).toBe(false);
  });

  // ── toggleSelect ───────────────────────────────────────────────────────
  it("toggleSelect adds a name to selectedSkills", () => {
    const { result } = renderHook(() => useSkillsBatch(makeBatchProps()));

    act(() => {
      result.current.toggleSelect("alpha");
    });

    expect(result.current.selectedSkills.has("alpha")).toBe(true);
    expect(result.current.selectedSkills.size).toBe(1);
  });

  it("toggleSelect removes a name if already selected", () => {
    const { result } = renderHook(() => useSkillsBatch(makeBatchProps()));

    act(() => {
      result.current.toggleSelect("alpha");
    });
    act(() => {
      result.current.toggleSelect("alpha");
    });

    expect(result.current.selectedSkills.has("alpha")).toBe(false);
    expect(result.current.selectedSkills.size).toBe(0);
  });

  it("toggleSelect toggles multiple names independently", () => {
    const { result } = renderHook(() => useSkillsBatch(makeBatchProps()));

    act(() => {
      result.current.toggleSelect("alpha");
      result.current.toggleSelect("beta");
    });
    expect(result.current.selectedSkills.size).toBe(2);

    act(() => {
      result.current.toggleSelect("alpha");
    });
    expect(result.current.selectedSkills.has("alpha")).toBe(false);
    expect(result.current.selectedSkills.has("beta")).toBe(true);
    expect(result.current.selectedSkills.size).toBe(1);
  });

  // ── clearSelection ─────────────────────────────────────────────────────
  it("clearSelection empties the selectedSkills set", () => {
    const { result } = renderHook(() => useSkillsBatch(makeBatchProps()));

    act(() => {
      result.current.toggleSelect("alpha");
      result.current.toggleSelect("beta");
    });
    expect(result.current.selectedSkills.size).toBe(2);

    act(() => {
      result.current.clearSelection();
    });
    expect(result.current.selectedSkills.size).toBe(0);
  });

  // ── selectAll ──────────────────────────────────────────────────────────
  it("selectAll adds all filteredSkills names to selectedSkills", () => {
    const { result } = renderHook(() => useSkillsBatch(makeBatchProps()));

    act(() => {
      result.current.selectAll();
    });

    expect(result.current.selectedSkills.size).toBe(3);
    expect(result.current.selectedSkills.has("alpha")).toBe(true);
    expect(result.current.selectedSkills.has("beta")).toBe(true);
    expect(result.current.selectedSkills.has("gamma")).toBe(true);
  });

  it("selectAll uses the current filteredSkills prop", () => {
    const { result } = renderHook(() =>
      useSkillsBatch(
        makeBatchProps({
          filteredSkills: [sampleSkills[0], sampleSkills[1]],
        }),
      ),
    );

    act(() => {
      result.current.selectAll();
    });

    expect(result.current.selectedSkills.size).toBe(2);
  });

  // ── toggleBatchMode ────────────────────────────────────────────────────
  it("toggleBatchMode enables batch mode when off", () => {
    const { result } = renderHook(() => useSkillsBatch(makeBatchProps()));

    expect(result.current.batchModeEnabled).toBe(false);

    act(() => {
      result.current.toggleBatchMode();
    });

    expect(result.current.batchModeEnabled).toBe(true);
  });

  it("toggleBatchMode disables batch mode and clears selection when on", () => {
    const { result } = renderHook(() => useSkillsBatch(makeBatchProps()));

    act(() => {
      result.current.toggleBatchMode();
    });
    act(() => {
      result.current.toggleSelect("alpha");
      result.current.toggleSelect("beta");
    });
    expect(result.current.selectedSkills.size).toBe(2);

    act(() => {
      result.current.toggleBatchMode();
    });

    expect(result.current.batchModeEnabled).toBe(false);
    expect(result.current.selectedSkills.size).toBe(0);
  });

  // ── handleBatchEnable early return ─────────────────────────────────────
  it("handleBatchEnable returns early when selectedSkills is empty", async () => {
    const { result } = renderHook(() => useSkillsBatch(makeBatchProps()));

    await act(async () => {
      await result.current.handleBatchEnable();
    });

    expect(mockApi.batchEnableSkills).not.toHaveBeenCalled();
  });

  // ── handleBatchDisable early return ────────────────────────────────────
  it("handleBatchDisable returns early when selectedSkills is empty", async () => {
    const { result } = renderHook(() => useSkillsBatch(makeBatchProps()));

    await act(async () => {
      await result.current.handleBatchDisable();
    });

    expect(mockApi.batchDisableSkills).not.toHaveBeenCalled();
  });

  // ── handleBatchDelete early return ─────────────────────────────────────
  it("handleBatchDelete returns early when selectedSkills is empty", async () => {
    const { result } = renderHook(() => useSkillsBatch(makeBatchProps()));

    await act(async () => {
      await result.current.handleBatchDelete();
    });

    expect(mockApi.batchDeleteSkills).not.toHaveBeenCalled();
    expect(modalConfirmMock).not.toHaveBeenCalled();
  });

  // ── handleBatchEnable success path ─────────────────────────────────────
  it("handleBatchEnable calls api and shows success message on full success", async () => {
    mockApi.batchEnableSkills.mockResolvedValue({
      results: {
        alpha: { success: true },
        beta: { success: true },
      },
    });

    const { result } = renderHook(() => useSkillsBatch(makeBatchProps()));

    act(() => {
      result.current.toggleSelect("alpha");
      result.current.toggleSelect("beta");
    });

    await act(async () => {
      await result.current.handleBatchEnable();
    });

    expect(mockApi.batchEnableSkills).toHaveBeenCalledWith(["alpha", "beta"]);
    await waitFor(() => {
      expect(messageMock.success).toHaveBeenCalled();
    });
  });

  // ── handleBatchDelete confirmation flow ────────────────────────────────
  it("handleBatchDelete shows confirm modal and aborts when not confirmed", async () => {
    modalConfirmMock.mockImplementation((opts: { onCancel: () => void }) => {
      opts.onCancel();
    });

    const { result } = renderHook(() => useSkillsBatch(makeBatchProps()));

    act(() => {
      result.current.toggleSelect("alpha");
    });

    await act(async () => {
      await result.current.handleBatchDelete();
    });

    expect(modalConfirmMock).toHaveBeenCalled();
    expect(mockApi.batchDeleteSkills).not.toHaveBeenCalled();
  });
});
