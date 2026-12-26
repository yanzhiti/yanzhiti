/**
 * SetupCard 设计系统内核：「引擎 + 模型」两步安装卡（纯展示，无数据依赖）。
 *
 * 设计规范（从语音通话页的 AsrSetupGuide / TtsUpgradeGuide 提炼，见第 10 轮 UI 推演）：
 * - 第 1 步引擎行：一键安装 → 绿勾就绪；失败 → 错误 + 「转给 Agent 安装」逃生口；
 * - 第 2 步模型行：大白话描述 + 体积 + 下载进度条；推荐款带徽章；装好显示「已就绪」。
 * 文案按 variant 取 `voicecall.{asr|tts}Setup*` 对称 key；ASR/TTS 的差异只在数据与外壳。
 * 调用方（引导卡壳）负责数据准备（queries / mutations / 排序），这里只管渲染。
 */
import { CheckIcon, CpuIcon, DownloadIcon, Loader2Icon } from "lucide-react";

import { Badge } from "@ui/badge";
import { Button } from "@ui/button";
import { useT } from "@stores/ui-lang";
import { DelegateAgentButton } from "@components/delegate-agent-button";
import { EngineDownloadBar } from "@components/engine-download-bar";

/** 侧栏窄卡片用的体积展示：MB 起步，过 1GB 带一位小数。 */
export function formatMb(bytes: number): string {
  const mb = bytes / (1024 * 1024);
  return mb >= 1024 ? `${(mb / 1024).toFixed(1)}GB` : `${Math.round(mb)}MB`;
}

/** EngineSetupSteps 的模型行数据（调用方把大白话/体积都准备成展示串）。 */
export type SetupModelRow = {
  id: string;
  label: string;
  plainDesc: string;
  sizeLabel: string;
  installed: boolean;
  recommended: boolean;
  downloading: boolean;
  percent: number | null;
  failed: boolean;
  onDownload: () => void;
};

/**
 * 「引擎 + 模型」两步安装卡。安装失败自带三道防线的第三道（转给 Agent，
 * Goal 模式自主安装）——target 由 variant 推导（asr→whisper、tts→audiocpp）。
 */
export function EngineSetupSteps({
  variant,
  engine,
  models,
}: {
  variant: "asr" | "tts";
  engine: { installed: boolean; installing: boolean; error?: string; onInstall: () => void };
  models: SetupModelRow[];
}) {
  const t = useT();
  return (
    <>
      {/* 第 1 步：引擎（窄面板 / 大字号下按钮自动换行，不把文本挤成竖排） */}
      <div className="flex flex-wrap items-center gap-2 rounded-lg border bg-background/50 p-2.5">
        {engine.installed ? (
          <CheckIcon className="size-4 shrink-0 text-success-intense" />
        ) : (
          <CpuIcon className="size-4 shrink-0 text-muted-foreground" />
        )}
        <div className="min-w-40 flex-1">
          <p className="font-medium">{t(`voicecall.${variant}SetupStepEngine`)}</p>
          <p className="text-[11px] text-muted-foreground">
            {engine.installed
              ? t(`voicecall.${variant}SetupEngineReady`)
              : t(`voicecall.${variant}SetupEngineHint`)}
          </p>
          {engine.error && (
            <div className="mt-1 space-y-1.5">
              <p className="text-[11px] break-words text-destructive">{engine.error}</p>
              {/* 一键装不上 → 逃生口：转给 Agent（Goal 模式）自主安装，带上失败原因。 */}
              <DelegateAgentButton
                target={variant === "asr" ? "whisper" : "audiocpp"}
                context={{ error: engine.error }}
              />
            </div>
          )}
        </div>
        {!engine.installed && (
          <Button
            size="sm"
            className="h-7 shrink-0 text-xs"
            disabled={engine.installing}
            onClick={engine.onInstall}
          >
            {engine.installing ? (
              <Loader2Icon className="size-3.5 animate-spin" />
            ) : (
              <DownloadIcon className="size-3.5" />
            )}
            {engine.installing
              ? t(`voicecall.${variant}SetupInstallingEngine`)
              : t(`voicecall.${variant}SetupInstallEngine`)}
          </Button>
        )}
      </div>

      {/* 引擎二进制下载进度（asr 卡装 whisper.cpp，tts 卡装 audio.cpp）。 */}
      {!engine.installed && (
        <EngineDownloadBar id={variant === "asr" ? "whisper.cpp" : "audio.cpp"} />
      )}

      {/* 第 2 步：模型（通俗列表） */}
      <div>
        <p className="mb-1 font-medium">{t(`voicecall.${variant}SetupStepModel`)}</p>
        <p className="mb-1.5 text-[11px] text-muted-foreground">
          {t(`voicecall.${variant}SetupModelHint`)}
        </p>
        <div className="flex flex-col gap-1.5">
          {models.map((m) => (
            <div
              key={m.id}
              className="flex flex-wrap items-center gap-2 rounded-lg border bg-background/50 p-2.5"
            >
              <div className="min-w-40 flex-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <span className="font-medium">{m.label}</span>
                  {m.recommended && (
                    <Badge variant="secondary" className="text-[10px]">
                      {t("voicecall.asrSetupRecommended")}
                    </Badge>
                  )}
                  {m.installed && (
                    <span className="flex items-center gap-0.5 text-[10px] text-success-intense">
                      <CheckIcon className="size-3" />
                      {t("voicecall.asrSetupModelInstalled")}
                    </span>
                  )}
                  {m.failed && (
                    <span className="text-[10px] text-destructive">{t("voice.failed")}</span>
                  )}
                </div>
                <p className="mt-0.5 truncate text-[11px] text-muted-foreground">{m.plainDesc}</p>
                <p className="mt-0.5 text-[10px] text-muted-foreground/70 tabular-nums">
                  {m.sizeLabel}
                </p>
                {m.downloading && (
                  <div className="mt-1 h-1 w-full max-w-48 overflow-hidden rounded-full bg-muted">
                    <div
                      className="h-full rounded-full bg-primary transition-[width] duration-300"
                      style={{ width: `${m.percent ?? 0}%` }}
                    />
                  </div>
                )}
              </div>
              {!m.installed && (
                <Button
                  size="sm"
                  className="h-7 shrink-0 text-xs"
                  disabled={m.downloading}
                  onClick={m.onDownload}
                >
                  {m.downloading ? (
                    <Loader2Icon className="size-3.5 animate-spin" />
                  ) : (
                    <DownloadIcon className="size-3.5" />
                  )}
                  {m.downloading
                    ? m.percent != null
                      ? `${Math.round(m.percent)}%`
                      : "…"
                    : t("voicecall.asrSetupDownload")}
                </Button>
              )}
            </div>
          ))}
        </div>
      </div>
    </>
  );
}
