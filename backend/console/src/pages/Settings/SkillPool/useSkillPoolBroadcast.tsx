import { type ReactNode } from "react";
import type { TFunction } from "i18next";
import api from "../../../api";
import { invalidateSkillCache } from "../../../api/modules/skill";
import type { WorkspaceSkillSummary } from "../../../api/types";
import { parseErrorDetail } from "../../../utils/error";
import { handleScanError, checkScanWarnings } from "../../../utils/scanError";
import { getAgentDisplayName } from "../../../utils/agentDisplayName";
import type { useAppMessage } from "../../../hooks/useAppMessage";

type MessageInstance = ReturnType<typeof useAppMessage>["message"];
type ConfirmOverwrite = (title: string, content: ReactNode) => Promise<boolean>;

type BroadcastConflict =
  | {
      skill_name: string;
      workspace_id: string;
      workspace_name: string;
      reason: "conflict";
    }
  | {
      skill_name: string;
      workspace_id: string;
      workspace_name: string;
      reason: "builtin_upgrade";
      current_version_text: string;
      source_version_text: string;
    }
  | {
      skill_name: string;
      workspace_id: string;
      workspace_name: string;
      reason: "language_switch";
      source_language: string;
      current_language: string;
    };

export interface UseSkillPoolBroadcastParams {
  t: TFunction;
  message: MessageInstance;
  workspaces: WorkspaceSkillSummary[];
  loadData: (forceReload?: boolean) => Promise<void>;
  confirmOverwrite: ConfirmOverwrite;
  closeModal: () => void;
}

export function useSkillPoolBroadcast({
  t,
  message,
  workspaces,
  loadData,
  confirmOverwrite,
  closeModal,
}: UseSkillPoolBroadcastParams) {
  const handleBroadcast = async (
    broadcastSkillNames: string[],
    targetWorkspaceIds: string[],
  ) => {
    try {
      const conflicts: BroadcastConflict[] = [];
      for (const skillName of broadcastSkillNames) {
        try {
          await api.downloadSkillPoolSkill({
            skill_name: skillName,
            targets: targetWorkspaceIds.map((workspace_id) => ({
              workspace_id,
            })),
            preview_only: true,
          });
        } catch (error) {
          if (handleScanError(error, t)) return;
          const detail = parseErrorDetail(error);
          const returnedConflicts = Array.isArray(detail?.conflicts)
            ? detail.conflicts
            : [];
          if (!returnedConflicts.length) {
            throw error;
          }
          conflicts.push(
            ...returnedConflicts.map((conflict): BroadcastConflict => {
              const base = {
                skill_name: conflict.skill_name || skillName,
                workspace_id: conflict.workspace_id || "",
                workspace_name:
                  conflict.workspace_name ||
                  getAgentDisplayName(
                    {
                      id: conflict.workspace_id || "",
                      name:
                        workspaces.find(
                          (workspace) =>
                            workspace.agent_id === conflict.workspace_id,
                        )?.agent_name ?? "",
                    },
                    t,
                  ),
              };
              if (conflict.reason === "builtin_upgrade") {
                return {
                  ...base,
                  reason: "builtin_upgrade" as const,
                  current_version_text: conflict.current_version_text || "",
                  source_version_text: conflict.source_version_text || "",
                };
              }
              if (conflict.reason === "language_switch") {
                return {
                  ...base,
                  reason: "language_switch" as const,
                  source_language: conflict.source_language || "",
                  current_language: conflict.current_language || "",
                };
              }
              return { ...base, reason: "conflict" as const };
            }),
          );
        }
      }
      if (conflicts.length > 0) {
        const allBuiltinUpgrades = conflicts.every(
          (conflict) => conflict.reason === "builtin_upgrade",
        );
        const allLanguageSwitch = conflicts.every(
          (conflict) => conflict.reason === "language_switch",
        );
        const title = allBuiltinUpgrades
          ? t("skills.builtinUpgradeTitle")
          : allLanguageSwitch
          ? t("skills.languageSwitchTitle")
          : t("skillPool.overwriteConfirm");
        const subtitle = allBuiltinUpgrades
          ? t("skillPool.builtinOverwriteTargetsContent")
          : allLanguageSwitch
          ? t("skills.languageSwitchContent")
          : t("skillPool.overwriteTargetsContent");
        const confirmed = await confirmOverwrite(
          title,
          <div style={{ display: "grid", gap: 8 }}>
            <div>{subtitle}</div>
            {conflicts.map((conflict) => (
              <div
                key={`${conflict.skill_name}-${conflict.workspace_id || ""}`}
              >
                <strong>{conflict.skill_name}</strong>
                {"  "}
                <span>{conflict.workspace_name}</span>
                {conflict.reason === "builtin_upgrade" ? (
                  <>
                    {"  "}
                    {t("skillPool.currentVersion")}:{" "}
                    {conflict.current_version_text || "-"}
                    {"  ->  "}
                    {t("skillPool.sourceVersion")}:{" "}
                    {conflict.source_version_text || "-"}
                  </>
                ) : null}
                {conflict.reason === "language_switch" ? (
                  <>
                    {"  "}
                    {conflict.current_language === "zh"
                      ? t("skillPool.langZh")
                      : t("skillPool.langEn")}
                    {"  →  "}
                    {conflict.source_language === "zh"
                      ? t("skillPool.langZh")
                      : t("skillPool.langEn")}
                  </>
                ) : null}
              </div>
            ))}
          </div>,
        );
        if (!confirmed) return;
      }
      for (const skillName of broadcastSkillNames) {
        const overwriteTargetIds = new Set(
          conflicts
            .filter((conflict) => conflict.skill_name === skillName)
            .map((conflict) => conflict.workspace_id)
            .filter((workspaceId): workspaceId is string =>
              Boolean(workspaceId),
            ),
        );
        const cleanTargetIds = targetWorkspaceIds.filter(
          (workspaceId) => !overwriteTargetIds.has(workspaceId),
        );

        if (cleanTargetIds.length > 0) {
          await api.downloadSkillPoolSkill({
            skill_name: skillName,
            targets: cleanTargetIds.map((workspace_id) => ({
              workspace_id,
            })),
          });
        }

        if (overwriteTargetIds.size > 0) {
          await api.downloadSkillPoolSkill({
            skill_name: skillName,
            targets: Array.from(overwriteTargetIds).map((workspace_id) => ({
              workspace_id,
            })),
            overwrite: true,
          });
        }
      }
      message.success(t("skillPool.broadcastSuccess"));
      closeModal();
      invalidateSkillCache({ pool: true, workspaces: true });
      await loadData(true);
      for (const skillName of broadcastSkillNames) {
        await checkScanWarnings(
          skillName,
          api.getBlockedHistory,
          api.getSkillScanner,
          t,
        );
      }
    } catch (error) {
      if (!handleScanError(error, t)) {
        message.error(
          error instanceof Error
            ? error.message
            : t("skillPool.broadcastFailed"),
        );
      }
    }
  };

  return { handleBroadcast };
}
