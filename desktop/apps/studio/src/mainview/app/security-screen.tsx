import { AlertTriangleIcon, FileCheckIcon } from "lucide-react";

import { useT } from "@stores/ui-lang";
import { SettingsSection } from "./main-layout/setting-ui";

/**
 * 设置 → 安全说明（spec 5.5）。
 *
 * 面向终端用户的通俗安全说明：为何杀软可能报警、如何核验官方来源、
 * 如何临时放行 Defender/360、如何反馈误报。文案来自 i18n security.* keys。
 */
export function SecurityScreen() {
  const t = useT();

  return (
    <div className="space-y-6">
      <SettingsSection title={t("security.title")}>
        {/* SettingsSection 不带内边距，正文必须自己裹 px-4 容器，否则文字贴死卡片边框。 */}
        <div className="space-y-4 px-4 py-4">
          <div className="rounded-lg border border-amber-200 bg-amber-50 p-4 dark:border-amber-900 dark:bg-amber-950">
            <div className="flex items-start gap-2">
              <AlertTriangleIcon className="size-5 shrink-0 text-amber-600" />
              <div>
                <h4 className="font-medium text-amber-900 dark:text-amber-200">
                  {t("security.notice.title")}
                </h4>
                <p className="mt-1 text-sm text-amber-800 dark:text-amber-300">
                  {t("security.notice.body")}
                </p>
              </div>
            </div>
          </div>

          <div className="rounded-lg border p-4">
            <div className="flex items-start gap-2">
              <FileCheckIcon className="size-5 shrink-0 text-primary" />
              <div>
                <h4 className="font-medium">{t("security.verify.title")}</h4>
                <p className="mt-1 text-sm text-muted-foreground">{t("security.verify.body")}</p>
              </div>
            </div>
          </div>

          <p className="text-xs text-muted-foreground">{t("security.publisher")}</p>
        </div>
      </SettingsSection>

      <SettingsSection title={t("security.blocked.defender.title")}>
        <p className="px-4 py-3 text-sm text-muted-foreground">
          {t("security.blocked.defender.body")}
        </p>
      </SettingsSection>

      <SettingsSection title={t("security.blocked.q360.title")}>
        <p className="px-4 py-3 text-sm text-muted-foreground">
          {t("security.blocked.q360.body")}
        </p>
      </SettingsSection>

      <SettingsSection title={t("security.feedback.title")}>
        <p className="px-4 py-3 text-sm text-muted-foreground">
          {t("security.feedback.body")}
        </p>
      </SettingsSection>
    </div>
  );
}
