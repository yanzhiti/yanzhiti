import { useCallback, useState } from "react";
import { Modal } from "@/components/ui";
import type { TFunction } from "i18next";
import api from "../../../api";
import { invalidateSkillCache } from "../../../api/modules/skill";
import type {
  BuiltinImportSpec,
  BuiltinUpdateNotice,
} from "../../../api/types";
import { parseErrorDetail } from "../../../utils/error";
import type { useAppMessage } from "../../../hooks/useAppMessage";

type MessageInstance = ReturnType<typeof useAppMessage>["message"];

type BuiltinSkillLanguage = "en" | "zh";
interface BuiltinImportSelection {
  skill_name: string;
  language: BuiltinSkillLanguage;
}

export interface UseSkillPoolImportBuiltinParams {
  t: TFunction;
  message: MessageInstance;
  setBuiltinNotice: (notice: BuiltinUpdateNotice | null) => void;
  markBuiltinNoticeSeen: (fingerprint?: string) => void;
  loadData: (forceReload?: boolean) => Promise<void>;
}

export function useSkillPoolImportBuiltin({
  t,
  message,
  setBuiltinNotice,
  markBuiltinNoticeSeen,
  loadData,
}: UseSkillPoolImportBuiltinParams) {
  const [importBuiltinModalOpen, setImportBuiltinModalOpen] = useState(false);
  const [builtinSources, setBuiltinSources] = useState<BuiltinImportSpec[]>([]);
  const [importBuiltinLoading, setImportBuiltinLoading] = useState(false);

  const getBuiltinImportStatusLabel = useCallback(
    (status?: string, language?: string) => {
      switch (status) {
        case "outdated":
          return t("skillPool.importStatusOutdated");
        case "language_switch":
          return t("skillPool.importStatusLanguageSwitchTo", {
            language:
              language === "zh" ? t("skillPool.langZh") : t("skillPool.langEn"),
          });
        case "conflict":
          return t("skillPool.importStatusConflict");
        default:
          return "";
      }
    },
    [t],
  );

  const openImportBuiltin = async () => {
    try {
      setImportBuiltinLoading(true);
      const [sources, notice] = await Promise.all([
        api.listPoolBuiltinSources(),
        api.getPoolBuiltinNotice(),
      ]);
      setBuiltinSources(sources);
      setBuiltinNotice(notice);
      setImportBuiltinModalOpen(true);
      if (notice.has_updates && notice.fingerprint) {
        markBuiltinNoticeSeen(notice.fingerprint);
      }
    } catch (error) {
      message.error(
        error instanceof Error
          ? error.message
          : t("skillPool.importBuiltinFailed"),
      );
    } finally {
      setImportBuiltinLoading(false);
    }
  };

  const closeImportBuiltin = () => {
    if (importBuiltinLoading) return;
    setImportBuiltinModalOpen(false);
  };

  const handleImportBuiltins = async (
    selections: BuiltinImportSelection[],
    overwriteConflicts: boolean = false,
  ) => {
    if (selections.length === 0) return;
    try {
      setImportBuiltinLoading(true);
      const result = await api.importSelectedPoolBuiltins({
        imports: selections,
        overwrite_conflicts: overwriteConflicts,
      });
      const imported = Array.isArray(result.imported) ? result.imported : [];
      const updated = Array.isArray(result.updated) ? result.updated : [];
      const unchanged = Array.isArray(result.unchanged) ? result.unchanged : [];

      if (!imported.length && !updated.length && unchanged.length) {
        message.info(t("skillPool.importBuiltinNoChanges"));
        closeImportBuiltin();
        return;
      }

      if (imported.length || updated.length) {
        message.success(
          t("skillPool.importBuiltinSuccess", {
            names: [...imported, ...updated].join(", "),
          }),
        );
      }
      closeImportBuiltin();
      invalidateSkillCache({ pool: true });
      await loadData(true);
    } catch (error) {
      const detail = parseErrorDetail(error);
      const conflicts = Array.isArray(detail?.conflicts)
        ? detail.conflicts
        : [];
      if (conflicts.length && !overwriteConflicts) {
        Modal.confirm({
          title: t("skillPool.importBuiltinConflictTitle"),
          content: (
            <div style={{ display: "grid", gap: 8 }}>
              <div>{t("skillPool.importBuiltinConflictContent")}</div>
              {conflicts.map((item: any) => (
                <div key={`${item.skill_name}-${item.language || "en"}`}>
                  <strong>{item.skill_name}</strong>
                  {"  "}
                  {getBuiltinImportStatusLabel(item.status, item.language)}
                  {item.status !== "language_switch" ? (
                    <>
                      {"  "}
                      {t("skillPool.currentVersion")}:{" "}
                      {item.current_version_text || "-"}
                      {"  ->  "}
                      {t("skillPool.sourceVersion")}:{" "}
                      {item.source_version_text || "-"}
                    </>
                  ) : null}
                </div>
              ))}
            </div>
          ),
          okText: t("common.confirm"),
          cancelText: t("common.cancel"),
          onOk: async () => {
            await handleImportBuiltins(selections, true);
          },
        });
        return;
      }
      message.error(
        error instanceof Error
          ? error.message
          : t("skillPool.importBuiltinFailed"),
      );
    } finally {
      setImportBuiltinLoading(false);
    }
  };

  return {
    importBuiltinModalOpen,
    builtinSources,
    importBuiltinLoading,
    openImportBuiltin,
    closeImportBuiltin,
    handleImportBuiltins,
  };
}
