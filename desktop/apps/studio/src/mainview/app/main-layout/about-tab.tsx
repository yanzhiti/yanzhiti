import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { ArrowLeftIcon, ChevronRightIcon, SparklesIcon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { useUpdateStore } from "@lib/update-store";
import { ReleaseNotesDialog } from "@components/release-notes-dialog";
import { Badge } from "@ui/badge";
import { Button } from "@ui/button";
import { ScrollArea } from "@ui/scroll-area";
import { Spinner } from "@ui/spinner";
import { useT, useUILang } from "@stores/ui-lang";
import { APP_DISPLAY_NAME } from "../../../shared/brand";
import { PageHeader, SettingsSection } from "./setting-ui";
import { PRIVACY_POLICY, USER_AGREEMENT } from "./about-legal";

type AboutView = "main" | "agreement" | "privacy";

/**
 * 设置 → 关于：版本信息 + 检查更新 + 用户协议 / 隐私条款。
 * 协议详情在本组件内原地切换（与 ModelDetailScreen 同模式），不走全局路由。
 */
export function AboutTab() {
  const t = useT();
  const lang = useUILang((s) => s.lang);
  const [view, setView] = useState<AboutView>("main");
  /**
   * 更新内容弹窗。通知中心那条「已更新到 vX」只在升级后第一次启动出现一次
   * （通知本身就是一次运行内的），所以这里必须有常驻入口 —— 用户任何时候
   * 想知道「现在这个版本改了什么」都能点开看。
   */
  const [notesOpen, setNotesOpen] = useState(false);

  const { data: about } = useQuery({
    queryKey: ["about-info"],
    queryFn: () => rpcClient.getAboutInfo(),
  });

  // 上次检查时间（主进程侧 10 分钟缓存；从未检查过为 null）。
  const { data: lastCheck } = useQuery({
    queryKey: ["release-check"],
    queryFn: () => rpcClient.getReleaseCheck(),
  });

  // 检查结果反馈：检查完至少在按钮上停留 5 秒，避免一闪而过看起来"没反应"。
  const [checkFlash, setCheckFlash] = useState<string | null>(null);
  const flashTimer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(flashTimer.current), []);

  const checkMutation = useMutation({
    mutationFn: () => rpcClient.checkReleaseUpdate({ force: true }),
    onSuccess: (result) => {
      if (result.upToDate && result.latest) {
        setCheckFlash(t("settings.aboutTab.upToDate"));
        window.clearTimeout(flashTimer.current);
        flashTimer.current = window.setTimeout(() => setCheckFlash(null), 5000);
      }
    },
  });
  const downloadMutation = useMutation({
    mutationFn: () => rpcClient.startAutoUpdate(),
  });
  const applyMutation = useMutation({
    mutationFn: () => rpcClient.applyUpdate(),
  });

  // 检查 / 下载 / 应用的状态由主进程 updateStatus 推送写入该 store。
  const update = useUpdateStore((s) => s.updateState);

  if (view !== "main") {
    const doc = view === "agreement" ? USER_AGREEMENT : PRIVACY_POLICY;
    const localized = lang === "zh" ? doc.zh : doc.en;
    return (
      <div className="flex min-h-0 flex-col">
        <div className="mb-3">
          <Button variant="ghost" size="sm" className="gap-1.5" onClick={() => setView("main")}>
            <ArrowLeftIcon className="size-4" />
            {t("settings.back")}
          </Button>
        </div>
        <ScrollArea className="h-[70vh]">
          <div className="pr-3">
            <h2 className="text-base font-semibold">{localized.title}</h2>
            <p className="mt-0.5 text-xs text-muted-foreground">{localized.updatedAt}</p>
            {localized.sections.map((section, si) => (
              <div key={si}>
                <h3 className="mt-6 text-sm font-medium">{section.heading}</h3>
                {section.body.map((paragraph, pi) => (
                  <p key={pi} className="mt-2 text-sm leading-relaxed text-muted-foreground">
                    {paragraph}
                  </p>
                ))}
              </div>
            ))}
          </div>
        </ScrollArea>
      </div>
    );
  }

  const check = checkMutation.data;
  let updateStatusLine;
  if (update.status === "downloading") {
    updateStatusLine = (
      <span>
        {t("settings.aboutTab.downloading")}
        {typeof update.progress === "number" ? ` (${Math.round(update.progress)}%)` : ""}
      </span>
    );
  } else if (update.status === "update-ready") {
    updateStatusLine = (
      <Button size="sm" onClick={() => applyMutation.mutate()} disabled={applyMutation.isPending}>
        {t("settings.aboutTab.restartInstall")}
      </Button>
    );
  } else if (update.status === "error") {
    updateStatusLine = (
      <span>
        {t("settings.aboutTab.checkFailed")}
        {update.error ? `：${update.error}` : ""}
      </span>
    );
  } else if (update.status === "no-update") {
    updateStatusLine = <span>{t("settings.aboutTab.upToDate")}</span>;
  } else if (checkMutation.isPending) {
    updateStatusLine = <span>{t("settings.aboutTab.checking")}</span>;
  } else if (checkMutation.isSuccess && check) {
    if (check.latest && !check.upToDate) {
      updateStatusLine = (
        <div className="flex items-center gap-2">
          <span>
            {t("settings.aboutTab.updateAvailable")} v{check.latest.version}
          </span>
          <Button
            size="sm"
            onClick={() => downloadMutation.mutate()}
            disabled={downloadMutation.isPending}
          >
            {t("settings.aboutTab.downloadUpdate")}
          </Button>
        </div>
      );
    } else if (!check.latest) {
      updateStatusLine = <span>{t("settings.aboutTab.noReleases")}</span>;
    } else {
      updateStatusLine = (
        <span>
          {t("settings.aboutTab.upToDate")}
          {lastCheck
            ? ` · ${t("settings.aboutTab.lastChecked")}: ${new Date(lastCheck.checkedAt).toLocaleString()}`
            : ""}
        </span>
      );
    }
  } else {
    updateStatusLine = (
      <span>
        {lastCheck
          ? `${t("settings.aboutTab.lastChecked")}: ${new Date(lastCheck.checkedAt).toLocaleString()}`
          : t("settings.aboutTab.idle")}
      </span>
    );
  }

  const legalEntries: { key: AboutView; labelKey: string }[] = [
    { key: "agreement", labelKey: "settings.aboutTab.userAgreement" },
    { key: "privacy", labelKey: "settings.aboutTab.privacyPolicy" },
  ];

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        title={t("settings.aboutTab.title")}
        description={t("settings.aboutTab.tagline")}
      />

      <SettingsSection>
        <div className="flex items-center justify-between gap-4 px-4 py-3">
          <div className="min-w-0">
            <div className="text-sm font-medium">{APP_DISPLAY_NAME}</div>
            <p className="mt-0.5 text-xs text-muted-foreground">
              {t("settings.aboutTab.version")}: {about?.version ?? "—"}
              {about?.buildDate
                ? ` · ${t("settings.aboutTab.installDate")}: ${new Date(about.buildDate).toLocaleDateString()}`
                : ""}
            </p>
          </div>
          <Button
            size="sm"
            onClick={() => checkMutation.mutate()}
            disabled={checkMutation.isPending || !!checkFlash}
          >
            {checkMutation.isPending && <Spinner data-icon="inline-start" />}
            {checkMutation.isPending
              ? t("settings.aboutTab.checking")
              : (checkFlash ?? t("settings.aboutTab.checkUpdate"))}
          </Button>
        </div>
        <div className="flex items-center border-t px-4 py-2.5 text-xs text-muted-foreground">
          {updateStatusLine}
        </div>
      </SettingsSection>

      <SettingsSection>
        <div className="px-4 py-3">
          <div className="flex items-start gap-3">
            <span className="flex size-8 shrink-0 items-center justify-center rounded-lg bg-primary/10 text-primary">
              <SparklesIcon className="size-4" />
            </span>
            <div className="min-w-0">
              <div className="flex items-center gap-2">
                <span className="text-sm font-medium">{t("settings.aboutTab.builtinModels")}</span>
                <Badge variant="secondary" className="text-[10px]">
                  {t("settings.aboutTab.builtinModelsCount")}
                </Badge>
              </div>
              <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                {t("settings.aboutTab.builtinModelsDesc")}
              </p>
            </div>
          </div>
        </div>
      </SettingsSection>

      <SettingsSection>
        <button
          type="button"
          onClick={() => setNotesOpen(true)}
          className="flex w-full items-center justify-between px-4 py-3 text-left text-sm transition-colors hover:bg-muted"
        >
          <span>{t("settings.aboutTab.releaseNotes")}</span>
          <ChevronRightIcon className="size-4 text-muted-foreground" />
        </button>
      </SettingsSection>

      <SettingsSection>
        {legalEntries.map((entry) => (
          <button
            key={entry.key}
            type="button"
            onClick={() => setView(entry.key)}
            className="flex w-full items-center justify-between border-b px-4 py-3 text-left text-sm transition-colors last:border-b-0 hover:bg-muted"
          >
            <span>{t(entry.labelKey)}</span>
            <ChevronRightIcon className="size-4 text-muted-foreground" />
          </button>
        ))}
      </SettingsSection>

      {/* 常驻入口的弹窗：不传 since = 列出最近几版的完整记录。 */}
      <ReleaseNotesDialog open={notesOpen} onOpenChange={setNotesOpen} />
    </div>
  );
}
