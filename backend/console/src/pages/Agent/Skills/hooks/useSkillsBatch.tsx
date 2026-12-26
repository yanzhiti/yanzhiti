import { useState } from "react";
import { Modal } from "@/components/ui";
import type { SkillSpec } from "../../../../api/types";
import type { TFunction } from "i18next";
import { useAppMessage } from "../../../../hooks/useAppMessage";
import api from "../../../../api";
import { invalidateSkillCache } from "../../../../api/modules/skill";
import type { SecurityScanErrorResponse } from "../../../../api/modules/security";
import { showScanErrorModal } from "../../../../utils/scanError";

// ─── Types ──────────────────────────────────────────────────────────────────

type AppMessage = ReturnType<typeof useAppMessage>;

export interface UseSkillsBatchProps {
  selectedAgent: string;
  t: TFunction;
  message: AppMessage["message"];
  filteredSkills: SkillSpec[];
  refreshSkills: () => Promise<void>;
  checkScanWarnings: (skillName: string) => Promise<void>;
}

// ─── Hook ───────────────────────────────────────────────────────────────────

export function useSkillsBatch({
  selectedAgent,
  t,
  message,
  filteredSkills,
  refreshSkills,
  checkScanWarnings,
}: UseSkillsBatchProps) {
  const [selectedSkills, setSelectedSkills] = useState<Set<string>>(new Set());
  const [batchModeEnabled, setBatchModeEnabled] = useState(false);

  const toggleSelect = (name: string) => {
    setSelectedSkills((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  };

  const clearSelection = () => setSelectedSkills(new Set());

  const selectAll = () =>
    setSelectedSkills(new Set(filteredSkills.map((s) => s.name)));

  const toggleBatchMode = () => {
    if (batchModeEnabled) {
      clearSelection();
      setBatchModeEnabled(false);
    } else {
      setBatchModeEnabled(true);
    }
  };

  const handleBatchEnable = async () => {
    const names = Array.from(selectedSkills);
    if (names.length === 0) return;
    try {
      const { results } = await api.batchEnableSkills(names);
      const entries = Object.entries(results);
      const succeeded = entries
        .filter(([, r]) => r.success)
        .map(([name]) => name);
      const failed = entries.filter(([, r]) => r.success === false);
      for (const [, result] of failed) {
        const detail = result.detail;
        if (result.reason !== "security_scan_failed" || !detail) continue;
        showScanErrorModal(detail as SecurityScanErrorResponse, t);
      }
      if (failed.length > 0) {
        message.warning(
          t("skills.batchEnablePartial", {
            enabled: names.length - failed.length,
            failed: failed.length,
          }),
        );
      } else {
        message.success(
          t("skills.batchEnableSuccess", { count: names.length }),
        );
      }
      clearSelection();
      invalidateSkillCache({ agentId: selectedAgent });
      await refreshSkills();
      for (const name of succeeded) {
        await checkScanWarnings(name);
      }
    } catch (error) {
      message.error(
        error instanceof Error ? error.message : t("skills.batchEnableFailed"),
      );
    }
  };

  const handleBatchDisable = async () => {
    const names = Array.from(selectedSkills);
    if (names.length === 0) return;
    try {
      const { results } = await api.batchDisableSkills(names);
      const failed = Object.entries(results).filter(([, r]) => !r.success);
      if (failed.length > 0) {
        message.warning(
          t("skills.batchDisablePartial", {
            disabled: names.length - failed.length,
            failed: failed.length,
          }),
        );
      } else {
        message.success(
          t("skills.batchDisableSuccess", { count: names.length }),
        );
      }
      clearSelection();
      invalidateSkillCache({ agentId: selectedAgent });
      await refreshSkills();
    } catch (error) {
      message.error(
        error instanceof Error ? error.message : t("skills.batchDisableFailed"),
      );
    }
  };

  const handleBatchDelete = async () => {
    const names = Array.from(selectedSkills);
    if (names.length === 0) return;
    const confirmed = await new Promise<boolean>((resolve) => {
      Modal.confirm({
        title: t("skills.batchDeleteTitle", { count: names.length }),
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
      const { results } = await api.batchDeleteSkills(names);
      const failed = Object.entries(results).filter(([, r]) => !r.success);
      if (failed.length > 0) {
        message.warning(
          t("skills.batchDeletePartial", {
            deleted: names.length - failed.length,
            failed: failed.length,
          }),
        );
      } else {
        message.success(
          t("skills.batchDeleteSuccess", { count: names.length }),
        );
      }
      clearSelection();
      invalidateSkillCache({ agentId: selectedAgent });
      await refreshSkills();
    } catch (error) {
      message.error(
        error instanceof Error ? error.message : t("skills.batchDeleteFailed"),
      );
    }
  };

  return {
    selectedSkills,
    batchModeEnabled,
    toggleSelect,
    clearSelection,
    selectAll,
    toggleBatchMode,
    handleBatchEnable,
    handleBatchDisable,
    handleBatchDelete,
  };
}
