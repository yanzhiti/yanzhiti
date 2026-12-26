import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckIcon,
  DownloadIcon,
  RefreshCwIcon,
  ShieldAlertIcon,
  UsersIcon,
  XIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { Badge } from "@ui/badge";
import { Input } from "@ui/input";
import { Spinner } from "@ui/spinner";
import { Switch } from "@ui/switch";
import { useIsZh, useT } from "@stores/ui-lang";
import { useReasonNetworkDownloadStore } from "@stores/reasonnetwork-download";
import { reasonNetworkEnableBlocker } from "@/shared/reasonnetwork";
import { SettingsSection, SettingRow } from "./setting-ui";

const BUSY_PHASES = new Set(["downloading", "verifying", "extracting"]);

function formatSpeed(bytesPerSec: number): string {
  if (!bytesPerSec || bytesPerSec < 0) return "";
  return bytesPerSec >= 1024 * 1024
    ? `${(bytesPerSec / 1024 / 1024).toFixed(1)} MB/s`
    : `${Math.round(bytesPerSec / 1024)} KB/s`;
}

/**
 * 设置 → MCP → Reason Network：按需安装 / 责任声明 / 启用 / 团队。
 *
 * 与 Craft Anything 面板的差别：这里多一段「团队」。工具在未加入团队时也能加载，
 * 但没有任何队友可联系，所以 UI 必须把「未加入」和「邀请链接」摆出来，
 * 且创建/加入一律由用户主动触发（服务端强制 --no-setup --json）。
 */
export function ReasonNetworkSection() {
  const t = useT();
  const isZh = useIsZh();
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const [person, setPerson] = useState("");
  const [teamName, setTeamName] = useState("");
  const [invite, setInvite] = useState("");
  const [inviteLine, setInviteLine] = useState<string | null>(null);

  const { data, isLoading } = useQuery({
    queryKey: ["reason-network-status"],
    queryFn: () => rpcClient.reasonNetworkStatus(),
  });

  const dl = useReasonNetworkDownloadStore((s) => s.state);
  const busy = BUSY_PHASES.has(dl.phase);
  useEffect(() => {
    rpcClient
      .reasonNetworkDownloadStatus()
      .then(({ state }) => useReasonNetworkDownloadStore.getState().setState(state))
      .catch(() => {});
  }, []);
  useEffect(() => {
    if (!busy) return;
    const timer = setInterval(() => {
      rpcClient
        .reasonNetworkDownloadStatus()
        .then(({ state }) => useReasonNetworkDownloadStore.getState().setState(state))
        .catch(() => {});
    }, 1000);
    return () => clearInterval(timer);
  }, [busy]);

  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["reason-network-status"] });
    qc.invalidateQueries({ queryKey: ["mcp-servers"] });
  };

  const startMutation = useMutation({
    mutationFn: () => rpcClient.reasonNetworkDownloadStart(),
    onSuccess: (res) => {
      setError(res.ok ? null : (res.error ?? null));
      refresh();
    },
    onError: (e: unknown) => setError(String(e)),
  });
  const cancelMutation = useMutation({
    mutationFn: () => rpcClient.reasonNetworkDownloadCancel(),
    onSuccess: refresh,
  });
  const ackMutation = useMutation({
    mutationFn: () => rpcClient.reasonNetworkAckNotice(),
    onSuccess: refresh,
  });
  const enableMutation = useMutation({
    mutationFn: (enabled: boolean) => rpcClient.reasonNetworkSetEnabled({ enabled }),
    onSuccess: (res) => {
      setError(res.ok ? null : t(`settings.reason.error.${res.error ?? "no-server"}`));
      refresh();
    },
    onError: (e: unknown) => setError(String(e)),
  });
  const teamMutation = useMutation({
    mutationFn: (vars: { action: "init" | "join"; value: string; person: string }) =>
      rpcClient.reasonNetworkTeamAction(vars),
    onSuccess: (res) => {
      if (!res.ok) {
        setError(res.error ?? "failed");
      } else {
        setError(null);
        setInviteLine(res.inviteLine ?? null);
      }
      refresh();
    },
    onError: (e: unknown) => setError(String(e)),
  });

  // 下载落地后刷新安装检测；completed 是终态，只在状态切换时触发。
  useEffect(() => {
    if (dl.phase === "completed") refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [dl.phase]);

  const install = data?.install;
  const noticeAcked = data?.noticeAcked ?? false;
  const enabled = data?.enabled ?? false;
  const team = data?.team;
  const canEnable =
    reasonNetworkEnableBlocker({
      enabled: true,
      noticeAcked,
      installed: Boolean(install?.installed),
      cliPath: install?.cliPath ?? null,
      serverId: data?.serverId ?? null,
    }) === null;
  const percent = dl.percent != null ? Math.round(dl.percent) : 0;

  const progressText =
    dl.phase === "downloading"
      ? t("settings.reason.downloading", { percent: String(percent) })
      : dl.phase === "verifying"
        ? t("settings.reason.verifying")
        : dl.phase === "extracting"
          ? t("settings.reason.extracting")
          : dl.phase === "completed"
            ? t("settings.reason.completed")
            : dl.phase === "failed"
              ? t("settings.reason.failed", { error: dl.error ?? "" })
              : "";

  const canRunTeam =
    Boolean(install?.installed) && person.trim().length > 0 && !teamMutation.isPending;

  return (
    <SettingsSection title={t("settings.reason.title")} description={t("settings.reason.subtitle")}>
      <SettingRow
        title={t("settings.reason.status")}
        description={
          install?.cliPath ? `${t("settings.reason.cliPath")}: ${install.cliPath}` : undefined
        }
      >
        {isLoading ? (
          <Spinner className="size-4" />
        ) : (
          <div className="flex flex-wrap items-center justify-end gap-1.5">
            <Badge variant={install?.installed ? "secondary" : "outline"} className="text-[10px]">
              {install?.installed
                ? t("settings.reason.installed", {
                    version: install.version ?? data?.version ?? "?",
                  })
                : t("settings.reason.notInstalled")}
            </Badge>
            {install?.installed && (
              <Badge
                variant={install.licensesPresent ? "outline" : "destructive"}
                className="text-[10px]"
              >
                {install.licensesPresent
                  ? t("settings.reason.licensesOk")
                  : t("settings.reason.licensesMissing")}
              </Badge>
            )}
          </div>
        )}
      </SettingRow>

      {data?.supported === false && (
        <SettingRow title={t("settings.reason.unsupported")} stacked>
          <span />
        </SettingRow>
      )}

      <SettingRow
        title={t("settings.reason.download")}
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
            {t("settings.reason.download")}
          </Button>
          {busy && dl.phase !== "extracting" && (
            <Button
              variant="outline"
              size="sm"
              className="h-7 text-xs"
              disabled={cancelMutation.isPending}
              onClick={() => cancelMutation.mutate()}
            >
              <XIcon data-icon="inline-start" />
              {t("settings.reason.cancel")}
            </Button>
          )}
        </div>
      </SettingRow>

      <SettingRow
        title={t("settings.reason.noticeTitle")}
        description={t("settings.reason.noticeHint")}
        stacked
      >
        <div className="flex items-start gap-2 rounded-md border border-amber-500/30 bg-amber-500/5 px-3 py-2 text-xs">
          <ShieldAlertIcon className="mt-0.5 size-4 shrink-0 text-amber-600" />
          <p className="leading-relaxed whitespace-pre-line text-muted-foreground">
            {isZh() ? (data?.noticeZh ?? "") : (data?.noticeEn ?? "")}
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
            {noticeAcked ? t("settings.reason.acked") : t("settings.reason.ack")}
          </Button>
        </div>
      </SettingRow>

      <SettingRow title={t("settings.reason.enable")} description={t("settings.reason.stateHint")}>
        <div className="flex items-center gap-2">
          <Badge variant={enabled ? "secondary" : "outline"} className="text-[10px]">
            {enabled ? t("settings.reason.enabled") : t("settings.reason.disabled")}
          </Badge>
          <Switch
            checked={enabled}
            disabled={(!canEnable && !enabled) || enableMutation.isPending}
            onCheckedChange={(v) => enableMutation.mutate(v)}
          />
        </div>
      </SettingRow>

      <SettingRow title={t("settings.reason.teamTitle")} stacked>
        <div className="flex items-start gap-2 rounded-md border px-3 py-2 text-xs">
          <UsersIcon className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
          <div className="flex-1 space-y-1">
            <p className="leading-relaxed text-muted-foreground">
              {team?.joined
                ? t("settings.reason.teamJoined", {
                    team: team.teamName ?? "?",
                    n: String(team.memberCount),
                    person: team.person ?? "?",
                  })
                : t("settings.reason.teamNone")}
            </p>
            {!team?.joined && team?.detail && (
              <p className="text-[11px] text-muted-foreground/80">
                {t("settings.reason.teamError", { detail: team.detail })}
              </p>
            )}
          </div>
          <Button variant="outline" size="sm" className="h-7 text-xs" onClick={refresh}>
            <RefreshCwIcon data-icon="inline-start" />
            {t("settings.reason.refresh")}
          </Button>
        </div>
      </SettingRow>

      <SettingRow title={t("settings.reason.teamNoSetup")} stacked>
        <div className="grid gap-2 sm:grid-cols-2">
          <Input
            className="h-8 text-xs"
            placeholder={t("settings.reason.person")}
            value={person}
            onChange={(e) => setPerson(e.target.value)}
          />
          <Input
            className="h-8 text-xs"
            placeholder={t("settings.reason.teamName")}
            value={teamName}
            onChange={(e) => setTeamName(e.target.value)}
          />
        </div>
        <Input
          className="h-8 text-xs"
          placeholder={t("settings.reason.invite")}
          value={invite}
          onChange={(e) => setInvite(e.target.value)}
        />
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            className="h-7 text-xs"
            disabled={!canRunTeam || !teamName.trim()}
            onClick={() =>
              teamMutation.mutate({ action: "init", value: teamName.trim(), person: person.trim() })
            }
          >
            {teamMutation.isPending ? (
              <Spinner data-icon="inline-start" />
            ) : (
              <UsersIcon data-icon="inline-start" />
            )}
            {t("settings.reason.createTeam")}
          </Button>
          <Button
            variant="outline"
            size="sm"
            className="h-7 text-xs"
            disabled={!canRunTeam || !invite.trim()}
            onClick={() =>
              teamMutation.mutate({ action: "join", value: invite.trim(), person: person.trim() })
            }
          >
            {teamMutation.isPending ? (
              <Spinner data-icon="inline-start" />
            ) : (
              <UsersIcon data-icon="inline-start" />
            )}
            {t("settings.reason.joinTeam")}
          </Button>
          {teamMutation.isPending && (
            <span className="text-[11px] text-muted-foreground">
              {t("settings.reason.teamWorking")}
            </span>
          )}
        </div>
        {inviteLine && (
          <div className="space-y-1">
            <p className="text-[11px] text-muted-foreground">{t("settings.reason.inviteLine")}</p>
            <Input
              className="h-8 text-xs"
              readOnly
              value={inviteLine}
              onFocus={(e) => e.target.select()}
            />
          </div>
        )}
      </SettingRow>

      {error && <p className="border-t px-4 py-2 text-xs text-destructive">{error}</p>}
    </SettingsSection>
  );
}
