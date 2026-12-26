import { useRef, useState } from "react";
import type { TFunction } from "i18next";
import { useAppMessage } from "../../../../hooks/useAppMessage";
import type { useSkills } from "../useSkills";
import type { useConflictRenameModal } from "../components";
import { useUploadLimitStore } from "../../../../stores/uploadLimitStore";

// ─── Types ──────────────────────────────────────────────────────────────────

type AppMessage = ReturnType<typeof useAppMessage>;
type SkillsReturn = ReturnType<typeof useSkills>;
type ConflictRenameModal = ReturnType<typeof useConflictRenameModal>;

export interface UseSkillsFileUploadProps {
  t: TFunction;
  message: AppMessage["message"];
  importing: boolean;
  uploadSkill: SkillsReturn["uploadSkill"];
  importFromHub: SkillsReturn["importFromHub"];
  showConflictRenameModal: ConflictRenameModal["showConflictRenameModal"];
}

// ─── Hook ───────────────────────────────────────────────────────────────────

export function useSkillsFileUpload({
  t,
  message,
  importing,
  uploadSkill,
  importFromHub,
  showConflictRenameModal,
}: UseSkillsFileUploadProps) {
  const [importModalOpen, setImportModalOpen] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const handleUploadClick = () => fileInputRef.current?.click();

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    e.target.value = "";
    if (!file.name.toLowerCase().endsWith(".zip")) {
      message.warning(t("skills.zipOnly"));
      return;
    }
    const sizeMB = file.size / (1024 * 1024);
    const uploadLimit = useUploadLimitStore.getState().uploadMaxSizeMb;
    if (uploadLimit !== null && sizeMB > uploadLimit) {
      message.warning(
        t("skills.fileSizeExceeded", {
          limit: uploadLimit,
          size: sizeMB.toFixed(1),
        }),
      );
      return;
    }
    let renameMap: Record<string, string> | undefined;
    while (true) {
      const result = await uploadSkill(file, undefined, renameMap);
      if (result.success || !result.conflict) break;
      const conflicts = Array.isArray(result.conflict.conflicts)
        ? result.conflict.conflicts
        : [];
      if (conflicts.length === 0) break;
      const newRenames = await showConflictRenameModal(
        conflicts.map((c: { skill_name: string; suggested_name: string }) => ({
          key: c.skill_name,
          label: c.skill_name,
          suggested_name: c.suggested_name,
        })),
      );
      if (!newRenames) break;
      renameMap = { ...renameMap, ...newRenames };
    }
  };

  const closeImportModal = () => {
    if (importing) return;
    setImportModalOpen(false);
  };

  const handleConfirmImport = async (url: string, targetName?: string) => {
    const result = await importFromHub(url, targetName);
    if (result.success) {
      closeImportModal();
    } else if (result.conflict) {
      const detail = result.conflict;
      const suggested =
        detail?.suggested_name || detail?.conflicts?.[0]?.suggested_name;
      if (suggested) {
        const skillName =
          detail?.skill_name || detail?.conflicts?.[0]?.skill_name || "";
        const renameMap = await showConflictRenameModal([
          {
            key: skillName,
            label: skillName,
            suggested_name: String(suggested),
          },
        ]);
        if (renameMap) {
          const newName = Object.values(renameMap)[0];
          if (newName) await handleConfirmImport(url, newName);
        }
      }
    }
  };

  return {
    fileInputRef,
    importModalOpen,
    setImportModalOpen,
    handleUploadClick,
    handleFileChange,
    closeImportModal,
    handleConfirmImport,
  };
}
