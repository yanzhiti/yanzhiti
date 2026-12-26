import { describe, it, expect, vi, beforeEach } from "vitest";
import { renderHook, act } from "@testing-library/react";
import type { TFunction } from "i18next";
import { useSkillsFileUpload } from "../useSkillsFileUpload";

// ── mocks ────────────────────────────────────────────────────────────────
const { mockUploadSkill, mockImportFromHub, mockShowConflictRenameModal, messageMock, mockUploadLimitStore } =
  vi.hoisted(() => ({
    mockUploadSkill: vi.fn(),
    mockImportFromHub: vi.fn(),
    mockShowConflictRenameModal: vi.fn(),
    messageMock: {
      success: vi.fn(),
      warning: vi.fn(),
      error: vi.fn(),
      info: vi.fn(),
      loading: vi.fn(),
      open: vi.fn(),
      destroy: vi.fn(),
    },
    mockUploadLimitStore: {
      getState: vi.fn(() => ({ uploadMaxSizeMb: null as number | null })),
    },
  }));

vi.mock("@/stores/uploadLimitStore", () => ({
  useUploadLimitStore: mockUploadLimitStore,
}));

// ── fixtures ──────────────────────────────────────────────────────────────
const noopT = ((k: string) => k) as unknown as TFunction;

function makeFileUploadProps(overrides?: { importing?: boolean }) {
  return {
    t: noopT,
    message: messageMock,
    importing: overrides?.importing ?? false,
    uploadSkill: mockUploadSkill,
    importFromHub: mockImportFromHub,
    showConflictRenameModal: mockShowConflictRenameModal,
  };
}

function makeFile(name: string, sizeBytes: number): File {
  const blob = new Blob([new Array(sizeBytes).join("x")], {
    type: "application/zip",
  });
  return new File([blob], name, { type: "application/zip" });
}

describe("useSkillsFileUpload", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockUploadLimitStore.getState.mockReturnValue({ uploadMaxSizeMb: null });
    mockUploadSkill.mockResolvedValue({ success: true });
  });

  // ── contract stability: return shape ───────────────────────────────────
  it("returns exactly the expected set of keys (contract stability)", () => {
    const { result } = renderHook(() =>
      useSkillsFileUpload(makeFileUploadProps()),
    );

    const expectedKeys = [
      "fileInputRef",
      "importModalOpen",
      "setImportModalOpen",
      "handleUploadClick",
      "handleFileChange",
      "closeImportModal",
      "handleConfirmImport",
    ].sort();

    expect(Object.keys(result.current).sort()).toEqual(expectedKeys);
  });

  // ── initial state ──────────────────────────────────────────────────────
  it("has initial default values for state", () => {
    const { result } = renderHook(() =>
      useSkillsFileUpload(makeFileUploadProps()),
    );

    expect(result.current.importModalOpen).toBe(false);
    expect(typeof result.current.setImportModalOpen).toBe("function");
    expect(result.current.fileInputRef).toBeInstanceOf(Object);
    expect("current" in result.current.fileInputRef).toBe(true);
  });

  // ── closeImportModal ───────────────────────────────────────────────────
  it("closeImportModal does NOT close when importing is true", () => {
    const { result } = renderHook(() =>
      useSkillsFileUpload(makeFileUploadProps({ importing: true })),
    );

    // Open the modal first
    act(() => {
      result.current.setImportModalOpen(true);
    });
    expect(result.current.importModalOpen).toBe(true);

    // Attempt to close while importing
    act(() => {
      result.current.closeImportModal();
    });

    expect(result.current.importModalOpen).toBe(true);
  });

  it("closeImportModal closes when importing is false", () => {
    const { result } = renderHook(() =>
      useSkillsFileUpload(makeFileUploadProps({ importing: false })),
    );

    act(() => {
      result.current.setImportModalOpen(true);
    });
    expect(result.current.importModalOpen).toBe(true);

    act(() => {
      result.current.closeImportModal();
    });

    expect(result.current.importModalOpen).toBe(false);
  });

  // ── handleFileChange: reject non-zip ───────────────────────────────────
  it("handleFileChange rejects non-.zip files with a warning", async () => {
    const { result } = renderHook(() =>
      useSkillsFileUpload(makeFileUploadProps()),
    );

    const file = makeFile("skills.txt", 100);
    const event = {
      target: { files: [file], value: "test.txt" },
    } as unknown as React.ChangeEvent<HTMLInputElement>;

    await act(async () => {
      await result.current.handleFileChange(event);
    });

    expect(messageMock.warning).toHaveBeenCalled();
    expect(mockUploadSkill).not.toHaveBeenCalled();
  });

  // ── handleFileChange: reject oversized ─────────────────────────────────
  it("handleFileChange rejects files exceeding the size limit", async () => {
    // Set a 1 MB limit
    mockUploadLimitStore.getState.mockReturnValue({ uploadMaxSizeMb: 1 });

    const { result } = renderHook(() =>
      useSkillsFileUpload(makeFileUploadProps()),
    );

    // Create a file slightly over 1 MB (1.5 MB)
    const file = makeFile("big.zip", 1.5 * 1024 * 1024);
    const event = {
      target: { files: [file], value: "big.zip" },
    } as unknown as React.ChangeEvent<HTMLInputElement>;

    await act(async () => {
      await result.current.handleFileChange(event);
    });

    expect(messageMock.warning).toHaveBeenCalled();
    expect(mockUploadSkill).not.toHaveBeenCalled();
  });

  // ── handleFileChange: accept valid zip ─────────────────────────────────
  it("handleFileChange accepts valid .zip files within size limit", async () => {
    const { result } = renderHook(() =>
      useSkillsFileUpload(makeFileUploadProps()),
    );

    const file = makeFile("valid.zip", 100);
    const event = {
      target: { files: [file], value: "valid.zip" },
    } as unknown as React.ChangeEvent<HTMLInputElement>;

    await act(async () => {
      await result.current.handleFileChange(event);
    });

    expect(mockUploadSkill).toHaveBeenCalledWith(file, undefined, undefined);
  });

  // ── handleFileChange: empty file selection ─────────────────────────────
  it("handleFileChange does nothing when no file is selected", async () => {
    const { result } = renderHook(() =>
      useSkillsFileUpload(makeFileUploadProps()),
    );

    const event = {
      target: { files: [], value: "" },
    } as unknown as React.ChangeEvent<HTMLInputElement>;

    await act(async () => {
      await result.current.handleFileChange(event);
    });

    expect(mockUploadSkill).not.toHaveBeenCalled();
    expect(messageMock.warning).not.toHaveBeenCalled();
  });

  // ── handleUploadClick ──────────────────────────────────────────────────
  it("handleUploadClick calls click on the fileInputRef current element", () => {
    const { result } = renderHook(() =>
      useSkillsFileUpload(makeFileUploadProps()),
    );

    const clickSpy = vi.fn();
    // The ref starts as null; assign a mock element
    (result.current.fileInputRef as { current: unknown }).current = {
      click: clickSpy,
    };

    act(() => {
      result.current.handleUploadClick();
    });

    expect(clickSpy).toHaveBeenCalled();
  });

  // ── handleConfirmImport: success closes modal ──────────────────────────
  it("handleConfirmImport closes the modal on successful import", async () => {
    mockImportFromHub.mockResolvedValue({ success: true });

    const { result } = renderHook(() =>
      useSkillsFileUpload(makeFileUploadProps()),
    );

    act(() => {
      result.current.setImportModalOpen(true);
    });
    expect(result.current.importModalOpen).toBe(true);

    await act(async () => {
      await result.current.handleConfirmImport("https://example.com/skill");
    });

    expect(mockImportFromHub).toHaveBeenCalledWith(
      "https://example.com/skill",
      undefined,
    );
    expect(result.current.importModalOpen).toBe(false);
  });
});
