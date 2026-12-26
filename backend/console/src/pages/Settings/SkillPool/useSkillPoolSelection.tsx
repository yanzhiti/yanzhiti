import { useMemo, useState } from "react";
import { Modal } from "@/components/ui";
import type { TFunction } from "i18next";
import api from "../../../api";
import { invalidateSkillCache } from "../../../api/modules/skill";
import type { PoolSkillSpec } from "../../../api/types";
import { useSkillFilter } from "../../Agent/Skills/useSkillFilter";
import type { useAppMessage } from "../../../hooks/useAppMessage";

type MessageInstance = ReturnType<typeof useAppMessage>["message"];

export interface UseSkillPoolSelectionParams {
  skills: PoolSkillSpec[];
  t: TFunction;
  message: MessageInstance;
  loadData: (forceReload?: boolean) => Promise<void>;
}

export function useSkillPoolSelection({
  skills,
  t,
  message,
  loadData,
}: UseSkillPoolSelectionParams) {
  const [selectedPoolSkills, setSelectedPoolSkills] = useState<Set<string>>(
    new Set(),
  );
  const [batchModeEnabled, setBatchModeEnabled] = useState(false);
  const [viewMode, setViewMode] = useState<"card" | "list">("card");
  const [filterOpen, setFilterOpen] = useState(false);
  const {
    searchQuery,
    setSearchQuery,
    searchTags,
    setSearchTags,
    allTags,
    filteredSkills,
  } = useSkillFilter(skills);

  const sortedSkills = useMemo(
    () => filteredSkills.slice().sort((a: any, b: any) => a.name.localeCompare(b.name)),
    [filteredSkills],
  );

  const togglePoolSelect = (name: string) => {
    setSelectedPoolSkills((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  };

  const clearPoolSelection = () => {
    setSelectedPoolSkills(new Set());
    setBatchModeEnabled(false);
  };

  const toggleBatchMode = () => {
    if (batchModeEnabled) {
      clearPoolSelection();
    } else {
      setBatchModeEnabled(true);
    }
  };

  const selectAllPool = () =>
    setSelectedPoolSkills(new Set(filteredSkills.map((s) => s.name)));

  const handleDelete = async (skill: PoolSkillSpec) => {
    Modal.confirm({
      title: t("skillPool.deleteTitle", { name: skill.name }),
      content:
        skill.source === "builtin"
          ? t("skillPool.deleteBuiltinConfirm")
          : t("skillPool.deleteConfirm"),
      okText: t("common.delete"),
      okType: "danger",
      onOk: async () => {
        await api.deleteSkillPoolSkill(skill.name);
        message.success(t("skillPool.deletedFromPool"));
        invalidateSkillCache({ pool: true });
        await loadData(true);
      },
    });
  };

  const handleBatchDeletePool = async () => {
    const names = Array.from(selectedPoolSkills);
    if (names.length === 0) return;
    const confirmed = await new Promise<boolean>((resolve) => {
      Modal.confirm({
        title: t("skillPool.batchDeleteTitle", { count: names.length }),
        content: (
          <ul style={{ margin: "8px 0", paddingLeft: 20 }}>
            {names.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        ),
        okText: t("common.delete"),
        okType: "danger",
        cancelText: t("common.cancel"),
        onOk: () => resolve(true),
        onCancel: () => resolve(false),
      });
    });
    if (!confirmed) return;
    try {
      const { results } = await api.batchDeletePoolSkills(names);
      const failed = Object.entries(results).filter(([, r]) => !r.success);
      if (failed.length > 0) {
        message.warning(
          t("skillPool.batchDeletePartial", {
            deleted: names.length - failed.length,
            failed: failed.length,
          }),
        );
      } else {
        message.success(
          t("skillPool.batchDeleteSuccess", { count: names.length }),
        );
      }
      clearPoolSelection();
      invalidateSkillCache({ pool: true });
      await loadData(true);
    } catch (error) {
      message.error(
        error instanceof Error
          ? error.message
          : t("skillPool.batchDeleteFailed"),
      );
    }
  };

  return {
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
    filteredSkills,
    sortedSkills,
    togglePoolSelect,
    clearPoolSelection,
    toggleBatchMode,
    selectAllPool,
    handleDelete,
    handleBatchDeletePool,
  };
}
