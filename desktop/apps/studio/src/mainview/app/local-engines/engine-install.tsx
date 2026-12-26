import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CloudDownloadIcon, Loader2Icon, RefreshCwIcon, XIcon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { DelegateAgentButton } from "@components/delegate-agent-button";
import { EngineDownloadBar } from "@components/engine-download-bar";
import { Button } from "@ui/button";
import { useT } from "@stores/ui-lang";
import { cn } from "@/mainview/lib/utils";

/**
 * llama.cpp 引擎一键安装/更新（YANZHITI DESK 专有，上游没有这块）。
 *
 * 设置 → 本地模型页的「引擎状态」安装行：自动解析 llama.cpp 最新带二进制的
 * nightly release，下载解压到用户引擎目录；启动时按 内置引擎 → 用户目录安装
 * → PATH 顺序解析二进制。应用内置引擎或 PATH 里已有的一律视为已安装。
 *
 * 更新（本项目新增）：已安装时静默检查最新 nightly（bun 侧 10 分钟 TTL 缓存，
 * 重复进页面不打网络），有新版本显示「更新至 bXXXXX」按钮；右侧刷新图标可
 * 手动强制检查。更新走 downloadLlamaEngine({force:true})：跳过"已安装"短路、
 * 强制拉最新包，安装前 bun 侧会把旧引擎备份成 prev-<版本> 供回滚。
 *
 * 上游把 local-engines/ 目录整体删掉、把内容并进了 local-models-screen.tsx，
 * 这份是我们的增量，因此单独留一个文件而不是跟着删。
 */

type EngineStatusTone = "off" | "busy" | "on" | "error";

const TONE_DOT: Record<EngineStatusTone, string> = {
  off: "bg-muted-foreground/50",
  busy: "bg-amber-500 animate-pulse",
  on: "bg-success-emphasis",
  error: "bg-destructive",
};

const TONE_TEXT: Record<EngineStatusTone, string> = {
  off: "text-muted-foreground",
  busy: "text-amber-600 dark:text-amber-400",
  on: "text-success-intense dark:text-success-strong",
  error: "text-destructive",
};

/** 检查时间的人类可读展示（本地时刻），供「已是最新版本」行反馈刷新真的打了一次网络。 */
function checkedAtText(ts: number): string {
  const d = new Date(ts);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString();
}

/** 状态行：圆点 + 文案（参照设置页「运行状态」排版）。 */
function StatusRow({
  label,
  tone,
  text,
  extra,
}: {
  label: string;
  tone: EngineStatusTone;
  text: string;
  extra?: React.ReactNode;
}) {
  return (
    <div className="flex min-w-0 flex-wrap items-center gap-2">
      <span className="text-[11px] text-muted-foreground">{label}</span>
      <span className={cn("inline-flex items-center gap-1.5 text-xs font-medium", TONE_TEXT[tone])}>
        <span className={cn("size-1.5 rounded-full", TONE_DOT[tone])} />
        {text}
      </span>
      {extra}
    </div>
  );
}

/** 引擎安装/更新行：状态 + 未安装时的下载按钮 + 有新版本时的更新按钮。 */
export function LlamaEngineInstall() {
  const t = useT();
  const queryClient = useQueryClient();
  const infoQuery = useQuery({
    queryKey: ["llama-engine"],
    queryFn: () => rpcClient.getLlamaEngineInfo(),
  });
  // 引擎更新检查：首屏静默拉一次。bun 侧有 10 分钟 TTL 缓存 + inflight 去重，
  // 重复进页面不打网络；检查失败（GitHub 不可达）不自动重试 —— 用户可点右侧
  // 刷新按钮手动再试（force 绕过硬缓存）。
  const updateQuery = useQuery({
    queryKey: ["llama-engine-update"],
    queryFn: () => rpcClient.checkLlamaEngineUpdate(),
    retry: false,
    staleTime: 5 * 60 * 1000,
  });
  // 刷新按钮的失败也要看得见：checkLlamaEngineUpdate 检查失败时 resolve 出
  // {error}（GitHub 不可达），网络层异常时 reject —— 两路都不接住的话，用户
  // 点刷新就真的"没反应"（图省事的错觉：其实在打网络，只是什么都不显示）。
  const [checkError, setCheckError] = useState<string | null>(null);
  const checkMutation = useMutation({
    mutationFn: () => rpcClient.checkLlamaEngineUpdate({ force: true }),
    onSuccess: (data) => {
      queryClient.setQueryData(["llama-engine-update"], data);
      setCheckError(data.error ?? null);
    },
    onError: (e) => setCheckError(e instanceof Error ? e.message : String(e)),
  });
  // force = true 是"更新"（跳过已安装短路，拉最新 nightly）；false 是首装。
  // 失败必须可见：downloadLlamaEngine 返回 {ok:false,error} 是 resolve 而非
  // reject（GitHub 不可达 / 平台不支持等），不接住就静默消失——用户只看到
  // "按钮点了没反应"。600MB 下载期间也只有按钮转圈，因此失败原因更要摆出来。
  const [installError, setInstallError] = useState<string | null>(null);
  const installMutation = useMutation({
    mutationFn: (force: boolean) => rpcClient.downloadLlamaEngine({ force }),
    onSuccess: (data) => {
      setInstallError(data.ok ? null : (data.error ?? t("engine.installFailed")));
      queryClient.invalidateQueries({ queryKey: ["llama-engine"] });
      queryClient.invalidateQueries({ queryKey: ["llama-engine-update"] });
    },
    onError: (e) => setInstallError(e instanceof Error ? e.message : String(e)),
  });

  const info = infoQuery.data;
  const installed = !!info?.installed;
  const update = updateQuery.data;
  const hasUpdate = installed && !!update?.updateAvailable && !!update.latestVersion;
  const busy = installMutation.isPending;
  // 推理服务器是否在跑（running/starting 都会锁着引擎文件）：Windows 下运行中的
  // llama-server.exe 无法替换，下载 25 分钟后卡在最后一步是最伤的失败模式。
  // 更新按钮点击时先自动停服务再装（见 onUpdateClick）。
  const serverStatusQuery = useQuery({
    queryKey: ["llama-engine-server-status"],
    queryFn: () => rpcClient.getServerStatus(),
    retry: false,
    staleTime: 15_000,
  });
  const serverBusy =
    serverStatusQuery.data?.status === "running" ||
    serverStatusQuery.data?.status === "starting" ||
    !!serverStatusQuery.data?.reachable;
  const onUpdateClick = async () => {
    setInstallError(null);
    if (serverBusy) {
      try {
        await rpcClient.stopServer();
      } catch {
        // 停不掉就继续尝试安装：安装失败时错误信息会明确指出文件被占用
      }
    }
    installMutation.mutate(true);
  };
  const detail = installed
    ? info?.version
      ? `llama.cpp ${info.version}`
      : t("engine.status.ready")
    : undefined;

  return (
    <div className="space-y-0.5">
      <div className="flex flex-wrap items-center gap-3">
        <StatusRow
          label={t("engine.engineStatus")}
          tone={installed ? "on" : "off"}
          text={installed ? (detail ?? t("engine.status.ready")) : t("engine.status.notInstalled")}
        />
        {!installed && (
          <Button
            size="sm"
            className="h-7 text-xs"
            disabled={busy}
            onClick={() => {
              setInstallError(null);
              installMutation.mutate(false);
            }}
          >
            {busy ? (
              <Loader2Icon data-icon="inline-start" className="animate-spin" />
            ) : (
              <CloudDownloadIcon data-icon="inline-start" />
            )}
            {busy ? t("engine.downloadingEngine") : t("engine.downloadEngine")}
          </Button>
        )}
        {hasUpdate && (
          <Button
            size="sm"
            className="h-7 text-xs"
            disabled={busy}
            onClick={() => {
              void onUpdateClick();
            }}
          >
            {busy ? (
              <Loader2Icon data-icon="inline-start" className="animate-spin" />
            ) : (
              <CloudDownloadIcon data-icon="inline-start" />
            )}
            {t("engine.updateTo", { version: update?.latestVersion ?? "" })}
          </Button>
        )}
        {installed && (
          <Button
            size="icon-sm"
            variant="ghost"
            tooltip={t("engine.checkUpdate")}
            disabled={busy || checkMutation.isPending || updateQuery.isFetching}
            onClick={() => {
              setCheckError(null);
              checkMutation.mutate();
            }}
          >
            {checkMutation.isPending || updateQuery.isFetching ? (
              <Loader2Icon className="size-3.5 animate-spin" />
            ) : (
              <RefreshCwIcon className="size-3.5" />
            )}
          </Button>
        )}
        {installed && info?.binaryPath && (
          <span className="text-[11px] break-all text-muted-foreground/70">{info.binaryPath}</span>
        )}
      </div>
      <EngineDownloadBar id="llama.cpp" className="max-w-md" />
      {hasUpdate && (
        <p className="text-[11px] text-muted-foreground">
          {serverBusy
            ? t("engine.updateStopHint")
            : t("engine.updateHint")}
        </p>
      )}
      {installed && !hasUpdate && update && !update.error && update.latestVersion && (
        <p className="text-[11px] text-muted-foreground/70">
          {t("engine.upToDate", { version: update.latestVersion })}
          {update.checkedAt ? ` · ${t("engine.checkedAt", { time: checkedAtText(update.checkedAt) })}` : ""}
        </p>
      )}
      {checkError && (
        <p className="text-[11px] break-all text-destructive">
          {t("engine.updateCheckFailed")}：{checkError}
        </p>
      )}
      {update?.error && (
        <p className="text-[11px] break-all text-destructive">
          {t("engine.updateCheckFailed")}：{update.error}
        </p>
      )}
      {installMutation.isError && (
        <p className="text-[11px] break-all text-destructive">{String(installMutation.error)}</p>
      )}
      {installError && (
        <div
          className="flex items-start gap-1.5 rounded-md border border-destructive/40 bg-destructive/10 px-2 py-1.5 text-[11px] text-destructive"
          role="alert"
        >
          <span className="min-w-0 flex-1 break-all">
            {t("engine.installFailed")}：{installError}
          </span>
          <button
            type="button"
            className="mt-px shrink-0 opacity-70 hover:opacity-100"
            title={t("agent.dismiss")}
            onClick={() => setInstallError(null)}
          >
            <XIcon className="size-3" aria-hidden />
          </button>
        </div>
      )}
      {/* 首装失败（引擎还没装上）→ 逃生口：转给 Agent（Goal 模式）自主安装。 */}
      {installError && !installed && (
        <DelegateAgentButton target="llamacpp" context={{ error: installError }} />
      )}
    </div>
  );
}
