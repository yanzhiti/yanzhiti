import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangleIcon,
  CheckIcon,
  Loader2Icon,
  PowerIcon,
  RefreshCwIcon,
  WaypointsIcon,
} from "lucide-react";
import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { useT } from "@stores/ui-lang";
import { cn } from "@/mainview/lib/utils";

const KNOWN_STATES = [
  "disabled",
  "stopped",
  "starting",
  "running",
  "stopping",
  "failed",
  "unavailable",
] as const;
type SidecarUiState = (typeof KNOWN_STATES)[number];

const STATE_CLS: Record<SidecarUiState, string> = {
  running: "bg-success-emphasis/15 text-success-intense dark:text-success-strong",
  starting: "bg-amber-500/15 text-amber-600 dark:text-amber-400",
  stopping: "bg-amber-500/15 text-amber-600 dark:text-amber-400",
  disabled: "bg-muted text-muted-foreground",
  stopped: "bg-muted text-muted-foreground",
  failed: "bg-destructive/10 text-destructive",
  unavailable: "bg-amber-500/15 text-amber-600 dark:text-amber-400",
};

type SafeView = {
  state: SidecarUiState;
  reason: string;
  port: number | null;
  pid: number | null;
  mode: string;
  configuredPort: string;
  repoDir: string;
  health: { ok: boolean; status: number | null } | null;
  rsi: { ok: boolean; status: number | null; phase: string; round: string } | null;
  models: {
    ok07: boolean;
    endpoint07: string;
    models07: string[];
    deskModels: string[];
    onlyIn07: string[];
    onlyInDesk: string[];
    common: string[];
    error: string;
  } | null;
  error: string;
};

function asRecord(raw: unknown): Record<string, unknown> {
  return raw !== null && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
}

function asText(raw: unknown): string {
  return typeof raw === "string" ? raw : "";
}

function asNumber(raw: unknown): number | null {
  return typeof raw === "number" && Number.isFinite(raw) ? raw : null;
}

function asBool(raw: unknown): boolean {
  return raw === true;
}

function normalizeState(raw: unknown): SidecarUiState {
  return typeof raw === "string" && (KNOWN_STATES as readonly string[]).includes(raw)
    ? (raw as SidecarUiState)
    : "disabled";
}

function metricText(raw: unknown): string {
  if (typeof raw === "number" && Number.isFinite(raw)) return String(raw);
  if (typeof raw === "string" && raw.trim()) return raw.trim().slice(0, 48);
  return "-";
}

function parseView(raw: unknown): SafeView {
  const root = asRecord(raw);
  const status = asRecord(root.status);
  const config = asRecord(root.config);
  const healthRaw = asRecord(root.health);
  const rsiRaw = asRecord(root.rsi);
  const rsiData = asRecord(rsiRaw.data);
  const hasHealth = root.health !== null && typeof root.health === "object";
  const hasRsi = root.rsi !== null && typeof root.rsi === "object";
  const modelsRaw = asRecord(root.models);
  const hasModels = root.models !== null && typeof root.models === "object";
  const from07Raw = asRecord(modelsRaw.from07);
  const fromDeskRaw = asRecord(modelsRaw.fromDesk);
  const diffRaw = asRecord(modelsRaw.diff);
  const stringList = (raw: unknown): string[] =>
    Array.isArray(raw)
      ? raw.filter((x): x is string => typeof x === "string" && x.trim().length > 0).slice(0, 64)
      : [];
  return {
    state: normalizeState(status.state),
    reason: asText(status.reason),
    port: asNumber(status.port),
    pid: asNumber(status.pid),
    mode: asText(config.mode) === "enabled" ? "enabled" : "disabled",
    configuredPort: asText(config.port) || "8655",
    repoDir: asText(config.repoDir),
    health: hasHealth
      ? { ok: asBool(healthRaw.ok), status: asNumber(healthRaw.status) }
      : null,
    rsi: hasRsi
      ? {
          ok: asBool(rsiRaw.ok),
          status: asNumber(rsiRaw.status),
          phase: metricText(rsiData.phase ?? rsiData.status),
          round: metricText(rsiData.current_round ?? rsiData.round),
        }
      : null,
    models: hasModels
      ? {
          ok07: asBool(from07Raw.ok),
          endpoint07: asText(from07Raw.endpoint) || "/api/local-models/models",
          models07: stringList(from07Raw.models),
          deskModels: stringList(fromDeskRaw.models),
          onlyIn07: stringList(diffRaw.onlyIn07),
          onlyInDesk: stringList(diffRaw.onlyInDesk),
          common: stringList(diffRaw.common),
          error: asText(modelsRaw.error) || asText(from07Raw.error),
        }
      : null,
    error: asText(root.error),
  };
}

/**
 * YANZHITI07 后端（sidecar）状态卡：设置页「本地 API 网关」分区内展示。
 * 数据只走既有 RPC（getYanzhiti07SidecarStatus / setYanzhiti07SidecarEnabled），
 * 不绕过主进程架构；启停开关先持久化 YANZHITI07_SIDECAR_MODE 再驱动 sidecar 状态机。
 */
export function Yanzhiti07SidecarCard() {
  const t = useT();
  const queryClient = useQueryClient();

  const statusQuery = useQuery({
    queryKey: ["yanzhiti07-sidecar-status"],
    queryFn: () => rpcClient.getYanzhiti07SidecarStatus(),
    refetchInterval: 5000,
  });
  const view = parseView(statusQuery.data);
  const enabled = view.mode === "enabled";

  const toggleMutation = useMutation({
    mutationFn: async (next: boolean) => {
      const fn = rpcClient.setYanzhiti07SidecarEnabled;
      if (typeof fn !== "function") throw new Error("RPC unavailable");
      const res = (await fn({ enabled: next })) as unknown;
      const rec = asRecord(res);
      if (rec.ok !== true) {
        throw new Error(asText(rec.error) || t("settings.yanzhiti07.toggleFailed"));
      }
      return true;
    },
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: ["yanzhiti07-sidecar-status"] });
      queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
  });

  const degraded =
    view.state === "failed" || view.state === "unavailable" || Boolean(view.error);
  const endpoint = `http://127.0.0.1:${view.port ?? view.configuredPort}`;

  return (
    <div
      className="flex flex-col gap-3 rounded-lg border p-4"
      data-testid="yanzhiti07-sidecar-card"
      data-sidecar-state={view.state}
    >
      <div className="flex flex-wrap items-center gap-3">
        <div className="flex items-center gap-2">
          <WaypointsIcon className="size-4 text-muted-foreground" />
          <h3 className="text-sm font-medium">{t("settings.yanzhiti07.title")}</h3>
        </div>
        <span
          className={cn(
            "inline-flex h-6 items-center gap-1.5 rounded-full px-2.5 text-[11px] font-medium",
            STATE_CLS[view.state],
          )}
          data-testid="yanzhiti07-sidecar-state"
        >
          {view.state === "starting" || view.state === "stopping" ? (
            <Loader2Icon className="size-3 animate-spin" />
          ) : view.state === "running" ? (
            <CheckIcon className="size-3" />
          ) : (
            <PowerIcon className="size-3" />
          )}
          {t(`settings.yanzhiti07.state.${view.state}`)}
        </span>
        <code className="truncate font-mono text-xs text-muted-foreground">
          {view.state === "running" ? endpoint : t("settings.yanzhiti07.notConfigured")}
        </code>

        <div className="ml-auto flex items-center gap-2">
          <Button
            type="button"
            variant="outline"
            size="icon-sm"
            tooltip={t("settings.yanzhiti07.refresh")}
            disabled={statusQuery.isFetching}
            onClick={() => {
              void statusQuery.refetch();
            }}
          >
            <RefreshCwIcon className={cn("size-3.5", statusQuery.isFetching && "animate-spin")} />
          </Button>
          <Button
            type="button"
            size="sm"
            variant={enabled ? "default" : "outline"}
            className="h-7 text-xs"
            disabled={toggleMutation.isPending}
            data-testid="yanzhiti07-sidecar-toggle"
            onClick={() => toggleMutation.mutate(!enabled)}
          >
            {toggleMutation.isPending ? (
              <Loader2Icon data-icon="inline-start" className="size-3 animate-spin" />
            ) : (
              <PowerIcon data-icon="inline-start" className="size-3" />
            )}
            {t("settings.yanzhiti07.enable")}：{enabled ? t("common.on") : t("common.off")}
          </Button>
        </div>
      </div>

      <p className="text-[11px] text-muted-foreground">{t("settings.yanzhiti07.desc")}</p>

      <div className="flex flex-wrap gap-x-6 gap-y-1 text-[11px] text-muted-foreground">
        <span>
          {t("settings.yanzhiti07.mode")}:{" "}
          <code className="font-mono">{view.mode}</code>
        </span>
        <span>
          {t("settings.yanzhiti07.port")}:{" "}
          <code className="font-mono">{view.port ?? view.configuredPort}</code>
        </span>
        {view.pid !== null && (
          <span>
            PID: <code className="font-mono">{view.pid}</code>
          </span>
        )}
        {view.repoDir && (
          <span>
            {t("settings.yanzhiti07.repoDir")}:{" "}
            <code className="max-w-72 truncate font-mono">{view.repoDir}</code>
          </span>
        )}
      </div>

      {view.state === "running" && (
        <div className="flex flex-wrap gap-2 text-[11px]">
          <span
            className={cn(
              "inline-flex items-center gap-1 rounded-full px-2 py-0.5",
              view.health?.ok
                ? "bg-success-emphasis/15 text-success-intense dark:text-success-strong"
                : "bg-destructive/10 text-destructive",
            )}
            data-testid="yanzhiti07-sidecar-health"
          >
            {t("settings.yanzhiti07.health")}:{" "}
            {view.health?.ok
              ? t("settings.yanzhiti07.probeOk")
              : t("settings.yanzhiti07.probeFail")}
            {view.health?.status !== null && view.health?.status !== undefined
              ? ` (HTTP ${view.health.status})`
              : ""}
          </span>
          <span
            className={cn(
              "inline-flex items-center gap-1 rounded-full px-2 py-0.5",
              view.rsi?.ok
                ? "bg-success-emphasis/15 text-success-intense dark:text-success-strong"
                : "bg-destructive/10 text-destructive",
            )}
            data-testid="yanzhiti07-sidecar-rsi"
          >
            {t("settings.yanzhiti07.rsi")}:{" "}
            {view.rsi?.ok
              ? t("settings.yanzhiti07.probeOk")
              : t("settings.yanzhiti07.probeFail")}
            {view.rsi?.ok
              ? ` · ${t("settings.yanzhiti07.rsiPhase")} ${view.rsi.phase} · ${t(
                  "settings.yanzhiti07.rsiRound",
                )} ${view.rsi.round}`
              : ""}
          </span>
        </div>
      )}

      {view.state === "running" && view.models && (
        <div
          className="flex flex-col gap-1.5 rounded-md border bg-muted/30 px-2.5 py-2 text-[11px]"
          data-testid="yanzhiti07-sidecar-models"
        >
          {view.models.ok07 ? (
            <>
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-medium">{t("settings.yanzhiti07.models07")}:</span>
                {view.models.models07.length === 0 ? (
                  <span className="text-muted-foreground">-</span>
                ) : (
                  view.models.models07.slice(0, 8).map((id) => (
                    <code
                      key={id}
                      className="rounded bg-background px-1.5 py-0.5 font-mono text-[10px]"
                    >
                      {id}
                    </code>
                  ))
                )}
                {view.models.models07.length > 8 && (
                  <span className="text-muted-foreground">
                    +{view.models.models07.length - 8}
                  </span>
                )}
              </div>
              <div className="text-muted-foreground" data-testid="yanzhiti07-sidecar-models-diff">
                {t("settings.yanzhiti07.modelsDiff")}: {t("settings.yanzhiti07.modelsOnly07")}{" "}
                {view.models.onlyIn07.length} · {t("settings.yanzhiti07.modelsOnlyDesk")}{" "}
                {view.models.onlyInDesk.length} · {t("settings.yanzhiti07.modelsCommon")}{" "}
                {view.models.common.length}
                {view.models.onlyIn07.length > 0 && (
                  <span className="ml-1">
                    （{view.models.onlyIn07.slice(0, 4).join(", ")}
                    {view.models.onlyIn07.length > 4 ? " …" : ""}）
                  </span>
                )}
              </div>
              {view.models.models07.length === 0 && view.models.error && (
                <span className="text-amber-600 dark:text-amber-400">
                  {t("settings.yanzhiti07.modelsDegraded")}: {view.models.error.slice(0, 120)}
                </span>
              )}
            </>
          ) : (
            <span className="text-amber-600 dark:text-amber-400">
              {t("settings.yanzhiti07.modelsDegraded")}
              {view.models.error ? `: ${view.models.error.slice(0, 120)}` : ""}
            </span>
          )}
        </div>
      )}

      {view.state !== "running" && !degraded && (
        <p className="text-[11px] text-muted-foreground/70">
          {t("settings.yanzhiti07.idleHint")}
        </p>
      )}

      {degraded && (
        <div
          className="flex items-start gap-1.5 rounded-md border border-amber-500/30 bg-amber-500/10 px-2.5 py-2 text-[11px] text-amber-700 dark:text-amber-300"
          data-testid="yanzhiti07-sidecar-degraded"
        >
          <AlertTriangleIcon className="mt-0.5 size-3 shrink-0" />
          <span>
            {t("settings.yanzhiti07.degraded")}
            {(view.reason || view.error) &&
              ` （${(view.reason || view.error).slice(0, 160)}）`}
          </span>
        </div>
      )}

      {toggleMutation.isError && (
        <p className="flex items-start gap-1.5 text-[11px] text-destructive">
          <AlertTriangleIcon className="mt-0.5 size-3 shrink-0" />
          {t("settings.yanzhiti07.toggleFailed")}：
          {toggleMutation.error instanceof Error
            ? toggleMutation.error.message
            : String(toggleMutation.error)}
        </p>
      )}
    </div>
  );
}
