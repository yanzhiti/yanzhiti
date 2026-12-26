import { useCallback, type ReactNode } from "react";
import { Modal } from "@/components/ui";
import { useAppMessage } from "../../../hooks/useAppMessage";
import { useTranslation } from "react-i18next";
import api from "../../../api";
import { invalidateSkillCache } from "../../../api/modules/skill";
import type { PoolSkillSpec } from "../../../api/types";
import { useConflictRenameModal } from "../../Agent/Skills/components";
import { useSkillPoolFetch } from "./useSkillPoolFetch";
import { useSkillPoolSelection } from "./useSkillPoolSelection";
import { useSkillPoolImportBuiltin } from "./useSkillPoolImportBuiltin";
import { useSkillPoolImportFile } from "./useSkillPoolImportFile";
import { useSkillPoolEdit } from "./useSkillPoolEdit";
import { useSkillPoolBroadcast } from "./useSkillPoolBroadcast";

export type PoolMode = "broadcast" | "create" | "edit";

export function useSkillPool() {
  const { t, i18n } = useTranslation();
  const { message } = useAppMessage();
  const { showConflictRenameModal, conflictRenameModal } =
    useConflictRenameModal();

  const builtinLanguage: "en" | "zh" = i18n.language?.startsWith("zh")
    ? "zh"
    : "en";

  const confirmOverwrite = useCallback(
    (title: string, content: ReactNode) =>
      new Promise<boolean>((resolve) => {
        Modal.confirm({
          title,
          content,
          okText: t("common.confirm"),
          cancelText: t("common.cancel"),
          onOk: () => resolve(true),
          onCancel: () => resolve(false),
        });
      }),
    [t],
  );

  const {
    skills,
    workspaces,
    builtinNotice,
    setBuiltinNotice,
    loading,
    loadData,
    handleRefresh,
    markBuiltinNoticeSeen,
    hasUnseenBuiltinNotice,
    builtinNoticeTotal,
  } = useSkillPoolFetch({ message });

  const {
    selectedPoolSkills,
    batchModeEnabled,
    viewMode,
    filterOpen,
    setViewMode,
    setFilterOpen,
    searchQuery,
    setSearchQuery,
    searchTags,
    setSearchTags,
    allTags,
    sortedSkills,
    togglePoolSelect,
    clearPoolSelection,
    toggleBatchMode,
    selectAllPool,
    handleDelete,
    handleBatchDeletePool,
  } = useSkillPoolSelection({ skills, t, message, loadData });

  const {
    importBuiltinModalOpen,
    builtinSources,
    importBuiltinLoading,
    openImportBuiltin,
    closeImportBuiltin,
    handleImportBuiltins,
  } = useSkillPoolImportBuiltin({
    t,
    message,
    setBuiltinNotice,
    markBuiltinNoticeSeen,
    loadData,
  });

  const {
    importModalOpen,
    importing,
    setImportModalOpen,
    zipInputRef,
    closeImportModal,
    handleZipImport,
    handleConfirmImport,
  } = useSkillPoolImportFile({
    t,
    message,
    loadData,
    showConflictRenameModal,
  });

  const {
    mode,
    activeSkill,
    broadcastInitialNames,
    configText,
    drawerContent,
    showMarkdown,
    form,
    setConfigText,
    setShowMarkdown,
    closeModal,
    openCreate,
    openBroadcast,
    openEdit,
    closeDrawer,
    handleDrawerContentChange,
    validateFrontmatter,
    handleSavePoolSkill,
  } = useSkillPoolEdit({
    t,
    message,
    loadData,
    confirmOverwrite,
    showConflictRenameModal,
  });

  const { handleBroadcast } = useSkillPoolBroadcast({
    t,
    message,
    workspaces,
    loadData,
    confirmOverwrite,
    closeModal,
  });

  const handleBuiltinLanguageSwitch = useCallback(
    async (skill: PoolSkillSpec, language: string) => {
      const normalized = language === "zh" ? "zh" : "en";
      if (skill.builtin_language === normalized) return;
      const confirmed = await confirmOverwrite(
        t("skillPool.builtinLanguageChangeTitle"),
        t("skillPool.builtinLanguageChangeContent", {
          name: skill.name,
          language:
            normalized === "zh" ? t("skillPool.langZh") : t("skillPool.langEn"),
        }),
      );
      if (!confirmed) return;
      try {
        await api.updatePoolBuiltin(skill.name, normalized);
        message.success(
          t("skillPool.builtinLanguageChangeSuccess", {
            name: skill.name,
            language:
              normalized === "zh"
                ? t("skillPool.langZh")
                : t("skillPool.langEn"),
          }),
        );
        closeDrawer();
        invalidateSkillCache({ pool: true });
        await loadData(true);
      } catch (error) {
        message.error(
          error instanceof Error
            ? error.message
            : t("skillPool.builtinLanguageChangeFailed"),
        );
      }
    },
    [closeDrawer, confirmOverwrite, loadData, message, t],
  );

  return {
    loading,
    skills,
    sortedSkills,
    workspaces,
    mode,
    activeSkill,
    broadcastInitialNames,
    configText,
    zipInputRef,
    importBuiltinModalOpen,
    builtinSources,
    builtinLanguage,
    builtinNotice,
    builtinNoticeTotal,
    hasUnseenBuiltinNotice,
    importBuiltinLoading,
    importModalOpen,
    importing,
    selectedPoolSkills,
    batchModeEnabled,
    viewMode,
    filterOpen,
    searchQuery,
    setSearchQuery,
    searchTags,
    setSearchTags,
    allTags,
    form,
    drawerContent,
    showMarkdown,
    conflictRenameModal,
    setImportModalOpen,
    setConfigText,
    setShowMarkdown,
    setFilterOpen,
    setViewMode,
    handleRefresh,
    closeModal,
    openCreate,
    openBroadcast,
    openImportBuiltin,
    closeImportBuiltin,
    closeImportModal,
    openEdit,
    closeDrawer,
    handleDrawerContentChange,
    validateFrontmatter,
    handleBroadcast,
    handleImportBuiltins,
    handleBuiltinLanguageSwitch,
    handleSavePoolSkill,
    handleDelete,
    handleZipImport,
    handleConfirmImport,
    handleBatchDeletePool,
    togglePoolSelect,
    toggleBatchMode,
    selectAllPool,
    clearPoolSelection,
  };
}
