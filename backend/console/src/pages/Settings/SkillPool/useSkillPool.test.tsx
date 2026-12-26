import { describe, it, expect, vi, beforeEach } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";
import { useSkillPool } from "./useSkillPool";

// ── mocks ────────────────────────────────────────────────────────────────
const { mockApi, messageMock, mockForm } = vi.hoisted(() => ({
  mockApi: {
    listSkillPoolSkills: vi.fn(),
    listSkillWorkspaces: vi.fn(),
    getPoolBuiltinNotice: vi.fn(),
    refreshSkillPool: vi.fn(),
    listPoolBuiltinSources: vi.fn(),
    importSelectedPoolBuiltins: vi.fn(),
    updatePoolBuiltin: vi.fn(),
    saveSkillPoolSkill: vi.fn(),
    createSkillPoolSkill: vi.fn(),
    updatePoolSkillTags: vi.fn(),
    deleteSkillPoolSkill: vi.fn(),
    uploadSkillPoolZip: vi.fn(),
    importPoolSkillFromHub: vi.fn(),
    batchDeletePoolSkills: vi.fn(),
    downloadSkillPoolSkill: vi.fn(),
    getBlockedHistory: vi.fn(),
    getSkillScanner: vi.fn(),
  },
  messageMock: {
    success: vi.fn(),
    warning: vi.fn(),
    error: vi.fn(),
    info: vi.fn(),
  },
  mockForm: {
    resetFields: vi.fn(),
    setFieldsValue: vi.fn(),
    validateFields: vi.fn().mockResolvedValue({}),
  },
}));

vi.mock("@/api", () => ({ default: mockApi }));

vi.mock("@/api/modules/skill", () => ({
  invalidateSkillCache: vi.fn(),
}));

vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (k: string) => k,
    i18n: { language: "en" },
  }),
}));

vi.mock("@/hooks/useAppMessage", () => ({
  useAppMessage: () => ({ message: messageMock }),
}));

// Provide Modal + Form (Form.useForm is called during render) plus Input
// (used by useConflictRenameModal's JSX) so the real hook can mount.
vi.mock("@/components/ui", async (importOriginal) => {
  const actual = (await importOriginal()) as Record<string, unknown>;
  const React = (await import("react")).default;
  const passThrough = (props: Record<string, unknown>) =>
    React.createElement("div", props);
  return {
    ...actual,
    Modal: { confirm: vi.fn() },
    Form: { useForm: () => [mockForm] },
    Input: passThrough,
    Button: passThrough,
  };
});

// ── fixtures ──────────────────────────────────────────────────────────────
const emptyNotice = {
  fingerprint: "",
  has_updates: false,
  total_changes: 0,
  actionable_skill_names: [] as string[],
  added: [],
  missing: [],
  updated: [],
  removed: [],
};

describe("useSkillPool", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockApi.listSkillPoolSkills.mockResolvedValue([]);
    mockApi.listSkillWorkspaces.mockResolvedValue([]);
    mockApi.getPoolBuiltinNotice.mockResolvedValue(emptyNotice);
  });

  it("returns exactly the expected set of keys (contract stability)", async () => {
    const { result } = renderHook(() => useSkillPool());
    await waitFor(() => {
      expect(mockApi.listSkillPoolSkills).toHaveBeenCalled();
    });

    const expectedKeys = [
      "loading",
      "skills",
      "sortedSkills",
      "workspaces",
      "mode",
      "activeSkill",
      "broadcastInitialNames",
      "configText",
      "zipInputRef",
      "importBuiltinModalOpen",
      "builtinSources",
      "builtinLanguage",
      "builtinNotice",
      "builtinNoticeTotal",
      "hasUnseenBuiltinNotice",
      "importBuiltinLoading",
      "importModalOpen",
      "importing",
      "selectedPoolSkills",
      "batchModeEnabled",
      "viewMode",
      "filterOpen",
      "searchQuery",
      "setSearchQuery",
      "searchTags",
      "setSearchTags",
      "allTags",
      "form",
      "drawerContent",
      "showMarkdown",
      "conflictRenameModal",
      "setImportModalOpen",
      "setConfigText",
      "setShowMarkdown",
      "setFilterOpen",
      "setViewMode",
      "handleRefresh",
      "closeModal",
      "openCreate",
      "openBroadcast",
      "openImportBuiltin",
      "closeImportBuiltin",
      "closeImportModal",
      "openEdit",
      "closeDrawer",
      "handleDrawerContentChange",
      "validateFrontmatter",
      "handleBroadcast",
      "handleImportBuiltins",
      "handleBuiltinLanguageSwitch",
      "handleSavePoolSkill",
      "handleDelete",
      "handleZipImport",
      "handleConfirmImport",
      "handleBatchDeletePool",
      "togglePoolSelect",
      "toggleBatchMode",
      "selectAllPool",
      "clearPoolSelection",
    ].sort();

    const actualKeys = Object.keys(result.current).sort();
    expect(actualKeys).toEqual(expectedKeys);
  });

  it("returns all expected state values with correct types", async () => {
    const { result } = renderHook(() => useSkillPool());
    await waitFor(() => {
      expect(mockApi.listSkillPoolSkills).toHaveBeenCalled();
    });

    const r = result.current;
    expect(typeof r.loading).toBe("boolean");
    expect(Array.isArray(r.skills)).toBe(true);
    expect(Array.isArray(r.sortedSkills)).toBe(true);
    expect(Array.isArray(r.workspaces)).toBe(true);
    expect(r.mode === null || typeof r.mode === "string").toBe(true);
    expect(r.activeSkill === null || typeof r.activeSkill === "object").toBe(
      true,
    );
    expect(Array.isArray(r.broadcastInitialNames)).toBe(true);
    expect(typeof r.configText).toBe("string");
    expect(typeof r.zipInputRef).toBe("object");
    expect(typeof r.importBuiltinModalOpen).toBe("boolean");
    expect(Array.isArray(r.builtinSources)).toBe(true);
    expect(typeof r.builtinLanguage).toBe("string");
    expect(r.builtinNotice === null || typeof r.builtinNotice === "object").toBe(
      true,
    );
    expect(typeof r.builtinNoticeTotal).toBe("number");
    expect(typeof r.hasUnseenBuiltinNotice).toBe("boolean");
    expect(typeof r.importBuiltinLoading).toBe("boolean");
    expect(typeof r.importModalOpen).toBe("boolean");
    expect(typeof r.importing).toBe("boolean");
    expect(r.selectedPoolSkills instanceof Set).toBe(true);
    expect(typeof r.batchModeEnabled).toBe("boolean");
    expect(typeof r.viewMode).toBe("string");
    expect(typeof r.filterOpen).toBe("boolean");
    expect(typeof r.searchQuery).toBe("string");
    expect(Array.isArray(r.searchTags)).toBe(true);
    expect(Array.isArray(r.allTags)).toBe(true);
    expect(typeof r.form).toBe("object");
    expect(typeof r.drawerContent).toBe("string");
    expect(typeof r.showMarkdown).toBe("boolean");
    expect(r.conflictRenameModal !== undefined).toBe(true);
  });

  it("returns all expected setters and handlers as functions", async () => {
    const { result } = renderHook(() => useSkillPool());
    await waitFor(() => {
      expect(mockApi.listSkillPoolSkills).toHaveBeenCalled();
    });

    const r = result.current;
    const fns = [
      r.setSearchQuery,
      r.setSearchTags,
      r.setImportModalOpen,
      r.setConfigText,
      r.setShowMarkdown,
      r.setFilterOpen,
      r.setViewMode,
      r.handleRefresh,
      r.closeModal,
      r.openCreate,
      r.openBroadcast,
      r.openImportBuiltin,
      r.closeImportBuiltin,
      r.closeImportModal,
      r.openEdit,
      r.closeDrawer,
      r.handleDrawerContentChange,
      r.validateFrontmatter,
      r.handleBroadcast,
      r.handleImportBuiltins,
      r.handleBuiltinLanguageSwitch,
      r.handleSavePoolSkill,
      r.handleDelete,
      r.handleZipImport,
      r.handleConfirmImport,
      r.handleBatchDeletePool,
      r.togglePoolSelect,
      r.toggleBatchMode,
      r.selectAllPool,
      r.clearPoolSelection,
    ];
    for (const fn of fns) {
      expect(typeof fn).toBe("function");
    }
  });

  it("has initial default values for state", async () => {
    const { result } = renderHook(() => useSkillPool());
    await waitFor(() => {
      expect(mockApi.listSkillPoolSkills).toHaveBeenCalled();
    });

    const r = result.current;
    expect(r.skills).toEqual([]);
    expect(r.sortedSkills).toEqual([]);
    expect(r.workspaces).toEqual([]);
    expect(r.mode).toBeNull();
    expect(r.activeSkill).toBeNull();
    expect(r.broadcastInitialNames).toEqual([]);
    expect(r.configText).toBe("{}");
    expect(r.importBuiltinModalOpen).toBe(false);
    expect(r.builtinSources).toEqual([]);
    expect(r.builtinLanguage).toBe("en");
    expect(r.importBuiltinLoading).toBe(false);
    expect(r.importModalOpen).toBe(false);
    expect(r.importing).toBe(false);
    expect(r.selectedPoolSkills.size).toBe(0);
    expect(r.batchModeEnabled).toBe(false);
    expect(r.viewMode).toBe("card");
    expect(r.filterOpen).toBe(false);
    expect(r.searchQuery).toBe("");
    expect(r.searchTags).toEqual([]);
    expect(r.allTags).toEqual([]);
    expect(r.drawerContent).toBe("");
    expect(r.showMarkdown).toBe(true);
    expect(r.builtinNoticeTotal).toBe(0);
    expect(r.hasUnseenBuiltinNotice).toBe(false);
  });

  it("populates skills and workspaces after initial load", async () => {
    mockApi.listSkillPoolSkills.mockResolvedValue([
      { name: "alpha", content: "", source: "user", protected: false },
    ]);
    mockApi.listSkillWorkspaces.mockResolvedValue([
      { agent_id: "ws1", agent_name: "WS1", workspace_dir: "/x", skills: [] },
    ]);

    const { result } = renderHook(() => useSkillPool());
    await waitFor(() => {
      expect(result.current.skills.length).toBe(1);
    });

    expect(result.current.skills[0].name).toBe("alpha");
    expect(result.current.workspaces.length).toBe(1);
    expect(result.current.workspaces[0].agent_id).toBe("ws1");
    // sortedSkills mirrors skills when no filter is active
    expect(result.current.sortedSkills.length).toBe(1);
  });
});
