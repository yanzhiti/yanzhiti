import { describe, it, expect, vi, beforeEach } from "vitest";
import { renderHook, act, waitFor } from "@testing-library/react";
import type { PoolSkillSpec } from "../../../../../api/types";
import type { TFunction } from "i18next";
import { useSkillsPoolTransfer } from "../useSkillsPoolTransfer";

// ── mocks ────────────────────────────────────────────────────────────────
const { mockApi, messageMock, mockShowConflictRenameModal } = vi.hoisted(() => ({
  mockApi: {
    listSkillPoolSkills: vi.fn(),
    uploadWorkspaceSkillToPool: vi.fn(),
    downloadSkillPoolSkill: vi.fn(),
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
  mockShowConflictRenameModal: vi.fn(),
}));

vi.mock("@/api", () => ({ default: mockApi }));

vi.mock("@/api/modules/skill", () => ({
  invalidateSkillCache: vi.fn(),
}));

vi.mock("@/utils/error", () => ({
  parseErrorDetail: vi.fn(() => null),
}));

// ── fixtures ──────────────────────────────────────────────────────────────
const noopT = ((k: string) => k) as unknown as TFunction;

const poolSkillFixtures: PoolSkillSpec[] = [
  { name: "pool-a", content: "", source: "user", protected: false },
  { name: "pool-b", content: "", source: "user", protected: false },
];

function makePoolTransferProps(overrides?: {
  poolModal?: "upload" | "download" | null;
  closePoolModal?: () => void;
  refreshSkills?: () => Promise<void>;
}) {
  return {
    selectedAgent: "agent-1",
    t: noopT,
    message: messageMock,
    poolModal: overrides?.poolModal ?? null,
    refreshSkills: overrides?.refreshSkills ?? vi.fn().mockResolvedValue(undefined),
    closePoolModal: overrides?.closePoolModal ?? vi.fn(),
    showConflictRenameModal: mockShowConflictRenameModal,
    invalidateSkillCache: vi.fn(),
  };
}

describe("useSkillsPoolTransfer", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockApi.listSkillPoolSkills.mockResolvedValue([]);
    mockApi.uploadWorkspaceSkillToPool.mockResolvedValue({
      success: true,
      name: "test",
    });
    mockApi.downloadSkillPoolSkill.mockResolvedValue({
      downloaded: [],
    });
  });

  // ── contract stability: return shape ───────────────────────────────────
  it("returns exactly the expected set of keys (contract stability)", () => {
    const { result } = renderHook(() =>
      useSkillsPoolTransfer(makePoolTransferProps()),
    );

    const expectedKeys = [
      "poolSkills",
      "setPoolSkills",
      "handleUploadToPool",
      "handleDownloadFromPool",
    ].sort();

    expect(Object.keys(result.current).sort()).toEqual(expectedKeys);
  });

  // ── initial state ──────────────────────────────────────────────────────
  it("has initial empty poolSkills array", () => {
    const { result } = renderHook(() =>
      useSkillsPoolTransfer(makePoolTransferProps()),
    );

    expect(Array.isArray(result.current.poolSkills)).toBe(true);
    expect(result.current.poolSkills).toEqual([]);
  });

  // ── poolModal = null: no fetch ─────────────────────────────────────────
  it("does NOT fetch poolSkills when poolModal is null", () => {
    renderHook(() =>
      useSkillsPoolTransfer(makePoolTransferProps({ poolModal: null })),
    );

    expect(mockApi.listSkillPoolSkills).not.toHaveBeenCalled();
  });

  // ── poolModal = "upload": fetch poolSkills ─────────────────────────────
  it("fetches poolSkills when poolModal is 'upload'", async () => {
    mockApi.listSkillPoolSkills.mockResolvedValue(poolSkillFixtures);

    const { result } = renderHook(() =>
      useSkillsPoolTransfer(makePoolTransferProps({ poolModal: "upload" })),
    );

    await waitFor(() => {
      expect(mockApi.listSkillPoolSkills).toHaveBeenCalled();
    });

    await waitFor(() => {
      expect(result.current.poolSkills).toEqual(poolSkillFixtures);
    });
  });

  // ── poolModal = "download": fetch poolSkills ───────────────────────────
  it("fetches poolSkills when poolModal is 'download'", async () => {
    mockApi.listSkillPoolSkills.mockResolvedValue(poolSkillFixtures);

    const { result } = renderHook(() =>
      useSkillsPoolTransfer(makePoolTransferProps({ poolModal: "download" })),
    );

    await waitFor(() => {
      expect(mockApi.listSkillPoolSkills).toHaveBeenCalled();
    });

    await waitFor(() => {
      expect(result.current.poolSkills.length).toBe(2);
    });
  });

  // ── handleUploadToPool: empty array early return ───────────────────────
  it("handleUploadToPool returns early when array is empty", async () => {
    const closePoolModal = vi.fn();
    const { result } = renderHook(() =>
      useSkillsPoolTransfer(
        makePoolTransferProps({ closePoolModal }),
      ),
    );

    await act(async () => {
      await result.current.handleUploadToPool([]);
    });

    expect(mockApi.uploadWorkspaceSkillToPool).not.toHaveBeenCalled();
    expect(closePoolModal).not.toHaveBeenCalled();
    expect(messageMock.success).not.toHaveBeenCalled();
  });

  // ── handleDownloadFromPool: empty array early return ───────────────────
  it("handleDownloadFromPool returns early when array is empty", async () => {
    const closePoolModal = vi.fn();
    const { result } = renderHook(() =>
      useSkillsPoolTransfer(
        makePoolTransferProps({ closePoolModal }),
      ),
    );

    await act(async () => {
      await result.current.handleDownloadFromPool([]);
    });

    expect(mockApi.downloadSkillPoolSkill).not.toHaveBeenCalled();
    expect(closePoolModal).not.toHaveBeenCalled();
    expect(messageMock.success).not.toHaveBeenCalled();
  });

  // ── handleUploadToPool: success path ───────────────────────────────────
  it("handleUploadToPool uploads skills, shows success, and closes modal", async () => {
    const closePoolModal = vi.fn();
    const refreshSkills = vi.fn().mockResolvedValue(undefined);
    mockApi.listSkillPoolSkills.mockResolvedValue(poolSkillFixtures);

    const { result } = renderHook(() =>
      useSkillsPoolTransfer(
        makePoolTransferProps({ closePoolModal, refreshSkills }),
      ),
    );

    await act(async () => {
      await result.current.handleUploadToPool(["skill-1"]);
    });

    // preview_only call first, then actual upload
    expect(mockApi.uploadWorkspaceSkillToPool).toHaveBeenCalledTimes(2);
    expect(mockApi.uploadWorkspaceSkillToPool).toHaveBeenNthCalledWith(1, {
      workspace_id: "agent-1",
      skill_name: "skill-1",
      preview_only: true,
    });
    expect(mockApi.uploadWorkspaceSkillToPool).toHaveBeenNthCalledWith(2, {
      workspace_id: "agent-1",
      skill_name: "skill-1",
      overwrite: false,
    });
    expect(messageMock.success).toHaveBeenCalled();
    expect(closePoolModal).toHaveBeenCalled();
    expect(refreshSkills).toHaveBeenCalled();
  });

  // ── handleDownloadFromPool: success path ───────────────────────────────
  it("handleDownloadFromPool downloads skills, shows success, and closes modal", async () => {
    const closePoolModal = vi.fn();
    const refreshSkills = vi.fn().mockResolvedValue(undefined);

    const { result } = renderHook(() =>
      useSkillsPoolTransfer(
        makePoolTransferProps({ closePoolModal, refreshSkills }),
      ),
    );

    await act(async () => {
      await result.current.handleDownloadFromPool(["pool-a"]);
    });

    // preview_only call first, then actual download
    expect(mockApi.downloadSkillPoolSkill).toHaveBeenCalledTimes(2);
    expect(mockApi.downloadSkillPoolSkill).toHaveBeenNthCalledWith(1, {
      skill_name: "pool-a",
      targets: [{ workspace_id: "agent-1" }],
      preview_only: true,
    });
    expect(mockApi.downloadSkillPoolSkill).toHaveBeenNthCalledWith(2, {
      skill_name: "pool-a",
      targets: [{ workspace_id: "agent-1" }],
      overwrite: false,
    });
    expect(messageMock.success).toHaveBeenCalled();
    expect(closePoolModal).toHaveBeenCalled();
    expect(refreshSkills).toHaveBeenCalled();
  });
});
