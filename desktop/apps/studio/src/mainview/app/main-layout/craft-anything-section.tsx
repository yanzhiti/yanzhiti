import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckIcon, DownloadIcon, ShieldAlertIcon, XIcon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { Badge } from "@ui/badge";
import { Spinner } from "@ui/spinner";
import { Switch } from "@ui/switch";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@ui/select";
import { useT } from "@stores/ui-lang";
import { useCraftAnythingDownloadStore } from "@stores/craftanything-download";
import { craftAnythingEnableBlocker, type CraftAnythingMode } from "@/shared/craftanything";
import { SettingsSection, SettingRow } from "./setting-ui";

const MODES: CraftAnythingMode[] = ["inspect", "clean-room", "full"];
const BUSY_PHASES = new Set(["downloading", "verifying", "extracting"]);

function formatSpeed(bytesPerSec: number): string {
  if (!bytesPerSec || bytesPerSec < 0) return "";
  return bytesPerSec >= 1024 * 1024
    ? `${(bytesPerSec / 1024 / 1024).toFixed(1)} MB/s`
    : `${Math.round(bytesPerSec / 1024)} KB/s`;
}

/**
 * 设置 → MCP → Craft Anything：按需安装 / 档位 / 责任使用声明 / 启用开关。
 *
 * 与通用 MCP 行的分工：通用行只负责「编辑 / 测试 / 删除」，这个 server 的开关
 * 收在本面板，因为启用前必须过两道门（声明已确认 + CLI 已安装），
 * 且默认档位会读取目标文件本体，需要把风险明示在用户眼前。
 */
export function CraftAnythingSection() {
  const t = useT();
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ["craft-anything-status"],
    queryFn: () => rpcClient.craftAnythingStatus(),
  });

  // 进度靠主进程广播；进屏同步一次 + 下载中 1s 轮询兜底（广播在个别环境会丢）。
  const dl = useCraftAnythingDownloadStore((s) => s.state);
  const busy = BUSY_PHASES.has(dl.phase);
  useEffect(() => {
    rpcClient
      .craftAnythingDownloadStatus()
      .then(({ state }) => useCraftAnythingDownloadStore.getState().setState(state))
      .catch(() => {});
  }, []);
  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(() => {
      rpcClient
        .craftAnythingDownloadStatus()
        .then(({ state }) => useCraftAnythingDownloadStore.getState().setState(state))
        .catch(() => {});
    }, 1000);
    return () => clearInterval(timer);
  }, [busy]);

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["craft-anything-status"] });
    qc.invalidateQueries({ queryKey: ["mcp-servers"] });
  };

  const startMutation = useMutation({
    mutationFn: () => rpcClient.craftAnythingDownloadStart(),
    onSuccess: (res) => {
      setError(res.ok ? null : (res.error ?? null));
      refresh();
    },
    onError: (e: unknown) => setError(String(e)),
  });
  const cancelMutation = useMutation({
    mutationFn: () => rpcClient.craftAnythingDownloadCancel(),
    onSuccess: refresh,
  });
  const modeMutation = useMutation({
    mutationFn: (mode: CraftAnythingMode) => rpcClient.craftAnythingSetMode({ mode }),
    onSuccess: (res) => {
      setError(res.ok ? null : (res.error ?? null));
      refresh();
    },
    onError: (e: unknown) => setError(String(e)),
  });
  const ackMutation = useMutation({
    mutationFn: () => rpcClient.craftAnythingAckNotice(),
    onSuccess: refresh,
  });
  const enableMutation = useMutation({
    mutationFn: (enabled: boolean) => rpcClient.craftAnythingSetEnabled({ enabled }),
    onSuccess: (res) => {
      // RPC 返回的是错误码而不是中文串，英文界面也要能读。
      setError(res.ok ? null : t(`settings.craft.error.${res.error ?? "no-server"}`));
      refresh();
    },
    onError: (e: unknown) => setError(String(e)),
  });

  // 下载落地后刷新一次安装检测：completed 是终态，只在状态切换时触发。
  useEffect(() => {
    if (dl.phase === "completed") refresh();
    // refresh 每次渲染都是新函数，这里只按 phase 触发
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dl.phase]);

  const install = data?.install;
  const noticeAcked = data?.noticeAcked ?? false;
  const enabled = data?.enabled ?? false;
  // 与 RPC 用同一个判据；平台无官方资产时仍可用手工指定的 CLI，不额外卡 supported。
  const canEnable =
    craftAnythingEnableBlocker({
      enabled: true,
      noticeAcked,
      installed: Boolean(install?.installed),
      cliPath: install?.cliPath ?? null,
      serverId: data?.serverId ?? null,
    }) === null;
  const percent = dl.percent != null ? Math.round(dl.percent) : 0;

  const progressText =
    dl.phase === "downloading"
      ? t("settings.craft.downloading", { percent: String(percent) })
      : dl.phase === "verifying"
        ? t("settings.craft.verifying")
        : dl.phase === "extracting"
          ? t("settings.craft.extracting")
          : dl.phase === "completed"
            ? t("settings.craft.completed")
            : dl.phase === "failed"
              ? t("settings.craft.failed", { error: dl.error ?? "" })
              : "";

  return (
    <SettingsSection title={t("settings.craft.title")} description={t("settings.craft.desc")}>
      <SettingRow
        title={t("settings.craft.status")}
        description={
          install?.cliPath ? `${t("settings.craft.cliPath")}: ${install.cliPath}` : undefined
        }
      >
        {isLoading ? (
          <Spinner className="size-4" />
        ) : (
          <div className="flex flex-wrap items-center justify-end gap-1.5">
            <Badge variant={install?.installed ? "secondary" : "outline"} className="text-[10px]">
              {install?.installed
                ? t("settings.craft.installed", {
                    version: install.version ?? data?.version ?? "?",
                  })
                : t("settings.craft.notInstalled")}
            </Badge>
            {install?.installed && (
              <Badge
                variant={install.licensesPresent ? "outline" : "destructive"}
                className="text-[10px]"
              >
                {install.licensesPresent
                  ? t("settings.craft.licensesOk")
                  : t("settings.craft.licensesMissing")}
              </Badge>
            )}
          </div>
        )}
      </SettingRow>

      {data?.supported === false && (
        <SettingRow title={t("settings.craft.unsupported")} stacked>
          <span />
        </SettingRow>
      )}

      <SettingRow
        title={t("settings.craft.download")}
        description={progressText ? `${progressText} ${formatSpeed(dl.speed)}` : undefined}
        stacked
      >
        {(busy || dl.percent != null) && dl.phase !== "idle" && (
          <div className="h-2 w-full overflow-hidden rounded-full bg-muted">
            <div
              className="h-full rounded-full bg-primary transition-[width] duration-300"
              style={{ width: `${Math.max(0, Math.min(100, percent))}%` }}
            />
          </div>
        )}
        <div className="flex items-center gap-2">
          <Button
            size="sm"
            className="h-7 text-xs"
            disabled={busy || startMutation.isPending || data?.supported === false}
            onClick={() => startMutation.mutate()}
          >
            {busy || startMutation.isPending ? (
              <Spinner data-icon="inline-start" />
            ) : (
              <DownloadIcon data-icon="inline-start" />
            )}
            {t("settings.craft.download")}
          </Button>
          {/* 解包是同步 tar 调用，cancel 只能中断下载/校验两态，别给一个点了没反应的按钮。 */}
          {busy && dl.phase !== "extracting" && (
            <Button
              variant="outline"
              size="sm"
              className="h-7 text-xs"
              disabled={cancelMutation.isPending}
              onClick={() => cancelMutation.mutate()}
            >
              <XIcon data-icon="inline-start" />
              {t("settings.craft.cancel")}
            </Button>
          )}
        </div>
      </SettingRow>

      <SettingRow
        title={t("settings.craft.mode")}
        description={t("settings.craft.modeHint")}
        stacked
      >
        <Select
          value={data?.mode ?? "inspect"}
          disabled={modeMutation.isPending}
          onValueChange={(v) => modeMutation.mutate(v as CraftAnythingMode)}
        >
          <SelectTrigger className="h-8 w-full max-w-xs text-xs">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {MODES.map((m) => (
              <SelectItem key={m} value={m}>
                {t(`settings.craft.mode.${m === "clean-room" ? "cleanRoom" : m}`)}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </SettingRow>

      <SettingRow title={t("settings.craft.noticeTitle")} stacked>
        <div className="flex items-start gap-2 rounded-md border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs">
          <ShieldAlertIcon className="mt-0.5 size-4 shrink-0 text-amber-600" />
          <p className="leading-relaxed whitespace-pre-line text-muted-foreground">
            {data?.notice ?? ""}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <Button
            variant={noticeAcked ? "outline" : "default"}
            size="sm"
            className="h-7 text-xs"
            disabled={noticeAcked || ackMutation.isPending}
            onClick={() => ackMutation.mutate()}
          >
            <CheckIcon data-icon="inline-start" />
            {noticeAcked ? t("settings.craft.noticeAcked") : t("settings.craft.noticeAck")}
          </Button>
        </div>
      </SettingRow>

      <SettingRow title={t("settings.craft.enable")} description={t("settings.craft.enableHint")}>
        <div className="flex items-center gap-2">
          <Badge variant={enabled ? "secondary" : "outline"} className="text-[10px]">
            {enabled ? t("settings.craft.enabled") : t("settings.craft.disabled")}
          </Badge>
          <Switch
            checked={enabled}
            disabled={(!canEnable && !enabled) || enableMutation.isPending}
            onCheckedChange={(v) => enableMutation.mutate(v)}
          />
        </div>
      </SettingRow>

      {error && <p className="border-t px-4 py-2 text-xs text-destructive">{error}</p>}
    </SettingsSection>
  );
}
