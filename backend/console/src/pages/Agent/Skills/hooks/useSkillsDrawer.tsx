import type { ReactNode } from "react";
import { Modal } from "@/components/ui";
import type { FormInstance } from "@/components/ui";
import type { SkillSpec } from "../../../../api/types";
import type { SkillDrawerFormValues } from "../components";
import type { TFunction } from "i18next";
import { useAppMessage } from "../../../../hooks/useAppMessage";
import type { useSkills } from "../useSkills";
import type { useConflictRenameModal } from "../components";
import api from "../../../../api";
import { invalidateSkillCache } from "../../../../api/modules/skill";
import { parseErrorDetail } from "../../../../utils/error";
import {
  checkScanWarnings as checkScanWarningsShared,
} from "../../../../utils/scanError";

// ─── Types ──────────────────────────────────────────────────────────────────

type AppMessage = ReturnType<typeof useAppMessage>;
type SkillsReturn = ReturnType<typeof useSkills>;
type ConflictRenameModal = ReturnType<typeof useConflictRenameModal>;

export interface UseSkillsDrawerProps {
  selectedAgent: string;
  t: TFunction;
  message: AppMessage["message"];
  editingSkill: SkillSpec | null;
  setEditingSkill: (skill: SkillSpec | null) => void;
  setDrawerOpen: (open: boolean) => void;
  form: FormInstance<SkillDrawerFormValues>;
  refreshSkills: () => Promise<void>;
  createSkill: SkillsReturn["createSkill"];
  toggleEnabled: SkillsReturn["toggleEnabled"];
  deleteSkill: SkillsReturn["deleteSkill"];
  showConflictRenameModal: ConflictRenameModal["showConflictRenameModal"];
}

// ─── Hook ───────────────────────────────────────────────────────────────────

export function useSkillsDrawer({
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
}: UseSkillsDrawerProps) {
  const confirmOverwrite = (title: string, content: ReactNode) =>
    new Promise<boolean>((resolve) => {
      Modal.confirm({
        title,
        content,
        okText: t("common.confirm"),
        cancelText: t("common.cancel"),
        onOk: () => resolve(true),
        onCancel: () => resolve(false),
      });
    });

  const checkScanWarnings = async (skillName: string) => {
    await checkScanWarningsShared(
      skillName,
      api.getBlockedHistory,
      api.getSkillScanner,
      t,
    );
  };

  const handleCreate = () => {
    setEditingSkill(null);
    form.resetFields();
    form.setFieldsValue({ enabled: false, channels: ["all"], tags: [] });
    setDrawerOpen(true);
  };

  const handleEdit = (skill: SkillSpec) => {
    setEditingSkill(skill);
    form.setFieldsValue({
      name: skill.name,
      description: skill.description,
      content: skill.content,
      enabled: skill.enabled,
      channels: skill.channels,
    });
    setDrawerOpen(true);
  };

  const handleToggleEnabled = async (
    skill: SkillSpec,
    e: React.MouseEvent,
  ) => {
    e.stopPropagation();
    await toggleEnabled(skill);
    await refreshSkills();
  };

  const handleDelete = async (skill: SkillSpec, e?: React.MouseEvent) => {
    e?.stopPropagation();
    await deleteSkill(skill);
  };

  const handleDrawerClose = () => {
    setDrawerOpen(false);
    setEditingSkill(null);
  };

  const handleSubmit = async (values: SkillSpec) => {
    if (editingSkill) {
      const sourceName = editingSkill.name;
      const targetName = values.name;
      const saveEditedSkill = async (overwrite = false) => {
        const result = await api.saveSkill({
          name: targetName,
          content: values.content,
          source_name: sourceName !== targetName ? sourceName : undefined,
          config: values.config,
          overwrite,
        });
        const sideUpdates: Promise<unknown>[] = [];
        const newChannels = values.channels || ["all"];
        if (
          JSON.stringify(newChannels) !==
          JSON.stringify(editingSkill.channels || ["all"])
        ) {
          sideUpdates.push(api.updateSkillChannels(result.name, newChannels));
        }
        const newTags = values.tags || [];
        if (
          JSON.stringify(newTags) !== JSON.stringify(editingSkill.tags || [])
        ) {
          sideUpdates.push(api.updateSkillTags(result.name, newTags));
        }
        await Promise.all(sideUpdates);
        if (result.mode === "noop" && sideUpdates.length === 0) {
          setDrawerOpen(false);
          return;
        }
        if (result.mode !== "noop") {
          message.success(
            result.mode === "rename"
              ? `${t("common.save")}: ${result.name}`
              : t("common.save"),
          );
        }
        setDrawerOpen(false);
        invalidateSkillCache({ agentId: selectedAgent });
        await refreshSkills();
      };
      try {
        await saveEditedSkill();
      } catch (error) {
        const detail = parseErrorDetail(error);
        if (detail?.reason === "conflict") {
          const confirmed = await confirmOverwrite(
            t("skillPool.overwriteConfirm"),
            <div style={{ display: "grid", gap: 8 }}>
              <div>{t("skills.overwriteExistingList")}</div>
              <ul style={{ margin: 0, paddingLeft: 20 }}>
                <li>{targetName}</li>
              </ul>
            </div>,
          );
          if (!confirmed) return;
          try {
            await saveEditedSkill(true);
          } catch (retryError) {
            message.error(
              retryError instanceof Error
                ? retryError.message
                : t("common.save"),
            );
          }
        } else {
          message.error(
            error instanceof Error ? error.message : t("common.save"),
          );
        }
      }
    } else {
      const submitName = values.name;
      const result = await createSkill(
        submitName,
        values.content,
        values.config,
        true,
      );
      if (result.success) {
        const actualName = result.name || submitName;
        await Promise.all([
          api.updateSkillChannels(actualName, values.channels || ["all"]),
          ...(values.tags?.length
            ? [api.updateSkillTags(actualName, values.tags)]
            : []),
        ]);
        setDrawerOpen(false);
        invalidateSkillCache({ agentId: selectedAgent });
        await refreshSkills();
        return;
      }
      if (result.conflict?.suggested_name) {
        const renameMap = await showConflictRenameModal([
          {
            key: submitName,
            label: submitName,
            suggested_name: result.conflict!.suggested_name,
          },
        ]);
        if (renameMap) {
          const newName = Object.values(renameMap)[0];
          if (newName) await handleSubmit({ ...values, name: newName });
        }
      }
    }
  };

  return {
    handleCreate,
    handleEdit,
    handleToggleEnabled,
    handleDelete,
    handleDrawerClose,
    handleSubmit,
    confirmOverwrite,
    checkScanWarnings,
  };
}
