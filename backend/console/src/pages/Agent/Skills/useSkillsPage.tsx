import { useMemo, useState } from "react";
import { Form } from "@/components/ui";
import type { SkillSpec } from "../../../api/types";
import { useConflictRenameModal } from "./components";
import { useProgressiveRender } from "../../../hooks/useProgressiveRender";
import { useTranslation } from "react-i18next";
import { useAgentStore } from "../../../stores/agentStore";
import { useAppMessage } from "../../../hooks/useAppMessage";
import { invalidateSkillCache } from "../../../api/modules/skill";
import { useSkills } from "./useSkills";
import { useSkillFilter } from "./useSkillFilter";
import { useSkillsPoolTransfer } from "./hooks/useSkillsPoolTransfer";
import { useSkillsBatch } from "./hooks/useSkillsBatch";
import { useSkillsDrawer } from "./hooks/useSkillsDrawer";
import { useSkillsFileUpload } from "./hooks/useSkillsFileUpload";

// Re-export types that were previously defined in this module
export type { DownloadConflict } from "./hooks/useSkillsPoolTransfer";

// ─── Hook ───────────────────────────────────────────────────────────────────

export function useSkillsPage() {
  const { t } = useTranslation();
  const { message } = useAppMessage();
  const { selectedAgent } = useAgentStore();

  const {
    skills,
    loading,
    uploading,
    importing,
    createSkill,
    uploadSkill,
    importFromHub,
    cancelImport,
    toggleEnabled,
    deleteSkill,
    refreshSkills,
    hardRefresh,
  } = useSkills();

  const {
    searchQuery,
    setSearchQuery,
    searchTags,
    setSearchTags,
    allTags,
    filteredSkills,
  } = useSkillFilter(skills);

  const { showConflictRenameModal, conflictRenameModal } =
    useConflictRenameModal();

  // ── Local state ─────────────────────────────────────────────────────────

  const [drawerOpen, setDrawerOpen] = useState(false);
  const [editingSkill, setEditingSkill] = useState<SkillSpec | null>(null);
  const [form] = Form.useForm();
  const [poolModal, setPoolModal] = useState<"upload" | "download" | null>(
    null,
  );
  const [recorderOpen, setRecorderOpen] = useState(false);

  /**
   * Hand a recorded SKILL.md to the normal create flow.
   *
   * The recorder deliberately produces nothing but a SKILL.md, so the
   * existing drawer handles editing, validation and saving unchanged.
   */
  const handleRecordedSkill = (skillName: string, markdown: string) => {
    setEditingSkill(null);
    form.resetFields();
    form.setFieldsValue({
      name: skillName,
      content: markdown,
      enabled: false,
      channels: ["all"],
      tags: [],
    });
    setDrawerOpen(true);
  };
  const [viewMode, setViewMode] = useState<"card" | "list">("card");
  const [filterOpen, setFilterOpen] = useState(false);

  // ── Derived ─────────────────────────────────────────────────────────────

  const sortedSkills = useMemo(
    () =>
      filteredSkills.slice().sort((a: any, b: any) => {
        if (a.enabled && !b.enabled) return -1;
        if (!a.enabled && b.enabled) return 1;
        return a.name.localeCompare(b.name);
      }),
    [filteredSkills],
  );

  const {
    visibleItems: visibleSkills,
    hasMore,
    sentinelRef,
  } = useProgressiveRender(sortedSkills);

  // ── Helpers ─────────────────────────────────────────────────────────────

  const closePoolModal = () => setPoolModal(null);

  // ── Sub-hooks ───────────────────────────────────────────────────────────

  const drawer = useSkillsDrawer({
    selectedAgent,
    t,
    message,
    editingSkill,
    setEditingSkill,
    setDrawerOpen,
    form,
    refreshSkills,
    createSkill,
    toggleEnabled,
    deleteSkill,
    showConflictRenameModal,
  });

  const fileUpload = useSkillsFileUpload({
    t,
    message,
    importing,
    uploadSkill,
    importFromHub,
    showConflictRenameModal,
  });

  const poolTransfer = useSkillsPoolTransfer({
    selectedAgent,
    t,
    message,
    poolModal,
    refreshSkills,
    closePoolModal,
    invalidateSkillCache,
  });

  const batch = useSkillsBatch({
    selectedAgent,
    t,
    message,
    filteredSkills,
    refreshSkills,
    checkScanWarnings: drawer.checkScanWarnings,
  });

  return {
    skills,
    sortedSkills,
    visibleSkills,
    hasMore,
    sentinelRef,
    poolSkills: poolTransfer.poolSkills,
    allTags,
    filteredSkills,
    conflictRenameModal,
    loading,
    uploading,
    importing,
    drawerOpen,
    importModalOpen: fileUpload.importModalOpen,
    setImportModalOpen: fileUpload.setImportModalOpen,
    editingSkill,
    form,
    fileInputRef: fileUpload.fileInputRef,
    poolModal,
    setPoolModal,
    selectedSkills: batch.selectedSkills,
    batchModeEnabled: batch.batchModeEnabled,
    viewMode,
    setViewMode,
    filterOpen,
    setFilterOpen,
    searchQuery,
    setSearchQuery,
    searchTags,
    setSearchTags,
    handleCreate: drawer.handleCreate,
    handleEdit: drawer.handleEdit,
    handleToggleEnabled: drawer.handleToggleEnabled,
    handleDelete: drawer.handleDelete,
    handleDrawerClose: drawer.handleDrawerClose,
    handleSubmit: drawer.handleSubmit,
    handleUploadToPool: poolTransfer.handleUploadToPool,
    handleDownloadFromPool: poolTransfer.handleDownloadFromPool,
    recorderOpen,
    setRecorderOpen,
    handleRecordedSkill,
    handleBatchEnable: batch.handleBatchEnable,
    handleBatchDisable: batch.handleBatchDisable,
    handleBatchDelete: batch.handleBatchDelete,
    handleUploadClick: fileUpload.handleUploadClick,
    handleFileChange: fileUpload.handleFileChange,
    handleConfirmImport: fileUpload.handleConfirmImport,
    closeImportModal: fileUpload.closeImportModal,
    closePoolModal,
    toggleSelect: batch.toggleSelect,
    clearSelection: batch.clearSelection,
    selectAll: batch.selectAll,
    toggleBatchMode: batch.toggleBatchMode,
    toggleEnabled,
    refreshSkills,
    hardRefresh,
    cancelImport,
  };
}
