import { useQuery } from "@tanstack/react-query";
import { ActivityIcon, AlertTriangleIcon, CheckIcon, PowerIcon, RefreshCwIcon } from "lucide-react";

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

type RsiFoundryView = {
  state: SidecarUiState;
  reason: string;
  port: number | null;
  configuredPort: string;
  mode: string;
  health: { ok: boolean; status: number | null } | null;
  rsi: {
    ok: boolean;
    status: number | null;
    error: string;
    phase: string;
    running: string;
    halted: string;
    currentRound: string;
    totalRounds: string;
    tokensUsed: string;
    budget: string;
    heartbeat: string;
  } | null;
  queueAudit: {
    status: "idle" | "ok" | "violation";
    stranded: string;
    wakeDispatched: string;
    budgetAvailableTokens: string;
    budgetReservations: string;
    violations: number;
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

function normalizeState(raw: unknown): SidecarUiState {
  return typeof raw === "string" && (KNOWN_STATES as readonly string[]).includes(raw)
    ? (raw as SidecarUiState)
    : "disabled";
}

function metricText(raw: unknown): string {
  if (typeof raw === "number" && Number.isFinite(raw)) return String(raw);
  if (typeof raw === "boolean") return raw ? "true" : "false";
  if (typeof raw === "string" && raw.trim()) return raw.trim().slice(0, 64);
  return "-";
}

function parseQueueAudit(raw: unknown): RsiFoundryView["queueAudit"] {
  if (raw === null || typeof raw !== "object" || Array.isArray(raw)) return null;
  const audit = asRecord(raw);
  const violations = Array.isArray(audit.violations) ? audit.violations.length : 0;
  const hasReconcile = typeof audit.reconcile_ok === "boolean";
  const status: "idle" | "ok" | "violation" = !hasReconcile
    ? "idle"
    : audit.reconcile_ok === true && violations === 0
      ? "ok"
      : "violation";
  return {
    status,
    stranded: metricText(audit.stranded),
    wakeDispatched: metricText(audit.wake_dispatched),
    budgetAvailableTokens: metricText(audit.budget_available_tokens),
    budgetReservations: metricText(audit.budget_reservations),
    violations,
  };
}

function parseView(raw: unknown): RsiFoundryView {
  const root = asRecord(raw);
  const status = asRecord(root.status);
  const config = asRecord(root.config);
  const healthRaw = asRecord(root.health);
  const rsiRaw = asRecord(root.rsi);
  const rsiData = asRecord(rsiRaw.data);
  const hasHealth = root.health !== null && typeof root.health === "object";
  const hasRsi = root.rsi !== null && typeof root.rsi === "object";
  return {
    state: normalizeState(status.state),
    reason: asText(status.reason),
    port: asNumber(status.port),
    configuredPort: asText(config.port) || "8655",
    mode: asText(config.mode) === "enabled" ? "enabled" : "disabled",
    health: hasHealth ? { ok: healthRaw.ok === true, status: asNumber(healthRaw.status) } : null,
    rsi: hasRsi
      ? {
          ok: rsiRaw.ok === true,
          status: asNumber(rsiRaw.status),
          error: asText(rsiRaw.error),
          phase: metricText(rsiData.phase ?? rsiData.status),
          running: metricText(rsiData.running),
          halted: metricText(rsiData.halted),
          currentRound: metricText(rsiData.current_round ?? rsiData.round),
          totalRounds: metricText(rsiData.total_rounds),
          tokensUsed: metricText(rsiData.tokens_used),
          budget: metricText(rsiData.budget),
          heartbeat: metricText(rsiData.ts ?? rsiData.heartbeat ?? rsiData.heartbeat_at),
        }
      : null,
    queueAudit: parseQueueAudit(rsiData.queue_audit),
    error: asText(root.error),
  };
}

/**
 * 只读「RSI / Foundry 状态」面板：展示 YANZHITI07 侧车健康与 /api/rsi/status 关键字段。
 * 数据仅走既有只读 RPC getYanzhiti07SidecarStatus；无写操作、无外部网络、无新依赖。
 */
export function RsiFoundryStatusPanel() {
  const t = useT();
  const statusQuery = useQuery({
    queryKey: ["yanzhiti07-sidecar-status"],
    queryFn: () => rpcClient.getYanzhiti07SidecarStatus(),
    refetchInterval: 5000,
  });
  const view = parseView(statusQuery.data);
  const endpoint = `http://127.0.0.1:${view.port ?? view.configuredPort}`;
  const running = view.state === "running";
  const degraded =
    view.state === "failed" ||
    view.state === "unavailable" ||
    Boolean(view.error) ||
    (running && (view.health?.ok === false || view.rsi?.ok === false));
  const unconfigured = !running && view.state !== "failed" && view.state !== "unavailable";
  const degradeReason =
    (view.rsi?.ok === false ? view.rsi.error : "") ||
    view.reason ||
    view.error ||
    "";
  const cells: { label: string; value: string }[] = view.rsi?.ok
    ? [
        { label: t("rsiFoundry.phase"), value: view.rsi.phase },
        { label: t("rsiFoundry.running"), value: view.rsi.running },
        { label: t("rsiFoundry.halted"), value: view.rsi.halted },
        { label: t("rsiFoundry.currentRound"), value: view.rsi.currentRound },
        { label: t("rsiFoundry.totalRounds"), value: view.rsi.totalRounds },
        { label: t("rsiFoundry.tokens"), value: `${view.rsi.tokensUsed} / ${view.rsi.budget}` },
        { label: t("rsiFoundry.heartbeat"), value: view.rsi.heartbeat },
      ]
    : [];

  return (
    <div
      className="relative overflow-hidden rounded-xl border bg-card p-4"
      data-testid="rsi-foundry-status-panel"
      data-sidecar-state={view.state}
    >
      <span
        className={cn(
          "absolute inset-y-0 left-0 w-0.5",
          running ? "bg-primary" : degraded ? "bg-destructive" : "bg-muted-foreground/40",
        )}
        aria-hidden
      />
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex size-7 items-center justify-center rounded-md bg-primary/10 text-primary">
          <ActivityIcon className="size-4" />
        </span>
        <h2 className="text-sm font-semibold tracking-tight">{t("rsiFoundry.title")}</h2>
        <span
          className="inline-flex h-5 items-center rounded-full bg-muted px-2 text-[10px] font-medium text-muted-foreground"
          data-testid="rsi-foundry-readonly"
        >
          {t("rsiFoundry.readOnly")}
        </span>
        <span
          className={cn(
            "inline-flex h-5 items-center gap-1 rounded-full px-2 text-[10px] font-medium",
            STATE_CLS[view.state],
          )}
          data-testid="rsi-foundry-state"
        >
          {running ? <CheckIcon className="size-3" /> : <PowerIcon className="size-3" />}
          {t(`settings.yanzhiti07.state.${view.state}`)}
        </span>
        <code className="truncate font-mono text-[11px] text-muted-foreground">
          {running ? endpoint : t("settings.yanzhiti07.notConfigured")}
        </code>
        <Button
          type="button"
          variant="outline"
          size="icon-sm"
          className="ml-auto"
          tooltip={t("rsiFoundry.refresh")}
          disabled={statusQuery.isFetching}
          data-testid="rsi-foundry-refresh"
          onClick={() => {
            void statusQuery.refetch();
          }}
        >
          <RefreshCwIcon className={cn("size-3.5", statusQuery.isFetching && "animate-spin")} />
        </Button>
      </div>

      {running && (
        <div className="mt-2 flex flex-wrap gap-2 text-[11px]">
          <span
            className={cn(
              "inline-flex items-center gap-1 rounded-full px-2 py-0.5",
              view.health?.ok
                ? "bg-success-emphasis/15 text-success-intense dark:text-success-strong"
                : "bg-destructive/10 text-destructive",
            )}
            data-testid="rsi-foundry-health"
          >
            {t("rsiFoundry.health")}:{" "}
            {view.health?.ok ? t("settings.yanzhiti07.probeOk") : t("rsiFoundry.unreachable")}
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
            data-testid="rsi-foundry-rsi"
          >
            {t("rsiFoundry.rsiStatus")}:{" "}
            {view.rsi?.ok ? t("settings.yanzhiti07.probeOk") : t("rsiFoundry.unreachable")}
            {view.rsi?.status !== null && view.rsi?.status !== undefined
              ? ` (HTTP ${view.rsi.status})`
              : ""}
          </span>
        </div>
      )}

      {running && cells.length > 0 && (
        <div className="mt-3 grid grid-cols-2 gap-2 md:grid-cols-3" data-testid="rsi-foundry-cells">
          {cells.map((cell) => (
            <div
              key={cell.label}
              className="rounded-lg border bg-muted/20 px-2.5 py-2 transition-colors hover:bg-muted/40"
            >
              <p className="text-[10px] text-muted-foreground">{cell.label}</p>
              <p className="mt-0.5 truncate font-mono text-xs tabular-nums">{cell.value}</p>
            </div>
          ))}
        </div>
      )}

      {view.rsi?.ok && view.queueAudit && (
        <div className="mt-3" data-testid="rsi-foundry-queue-audit">
          <div className="mb-1.5 flex items-center gap-2 text-[11px] font-medium">
            <span>{t("rsiFoundry.queueAuditTitle")}</span>
            <span
              className={cn(
                "inline-flex h-4 items-center rounded-full px-1.5 text-[10px]",
                view.queueAudit.status === "ok"
                  ? "bg-success-emphasis/15 text-success-intense dark:text-success-strong"
                  : view.queueAudit.status === "violation"
                    ? "bg-destructive/10 text-destructive"
                    : "bg-muted text-muted-foreground",
              )}
            >
              {view.queueAudit.status === "ok"
                ? t("rsiFoundry.queueAuditOk")
                : view.queueAudit.status === "violation"
                  ? t("rsiFoundry.queueAuditBad")
                  : t("rsiFoundry.queueAuditIdle")}
            </span>
          </div>
          <div className="grid grid-cols-2 gap-2 md:grid-cols-4">
            {[
              { label: t("rsiFoundry.stranded"), value: view.queueAudit.stranded },
              { label: t("rsiFoundry.wakeDispatched"), value: view.queueAudit.wakeDispatched },
              {
                label: t("rsiFoundry.budgetAvailable"),
                value: view.queueAudit.budgetAvailableTokens,
              },
              {
                label: t("rsiFoundry.budgetReservations"),
                value: view.queueAudit.budgetReservations,
              },
            ].map((cell) => (
              <div
                key={cell.label}
                className="rounded-lg border bg-muted/20 px-2.5 py-2 transition-colors hover:bg-muted/40"
              >
                <p className="text-[10px] text-muted-foreground">{cell.label}</p>
                <p className="mt-0.5 truncate font-mono text-xs tabular-nums">{cell.value}</p>
              </div>
            ))}
          </div>
          {view.queueAudit.violations > 0 && (
            <p className="mt-1.5 text-[11px] text-destructive">
              {t("rsiFoundry.violations")}: {view.queueAudit.violations}
            </p>
          )}
        </div>
      )}

      {unconfigured && (
        <p
          className="mt-2 text-[11px] text-muted-foreground"
          data-testid="rsi-foundry-unconfigured"
        >
          {t("rsiFoundry.unconfiguredHint")}
        </p>
      )}

      {degraded && (
        <div
          className="mt-2 flex items-start gap-1.5 rounded-md border border-amber-500/30 bg-amber-500/10 px-2.5 py-2 text-[11px] text-amber-700 dark:text-amber-300"
          data-testid="rsi-foundry-degraded"
        >
          <AlertTriangleIcon className="mt-0.5 size-3 shrink-0" />
          <span>
            {t("rsiFoundry.degraded")}
            {degradeReason ? ` (${degradeReason.slice(0, 160)})` : ""}
          </span>
        </div>
      )}
    </div>
  );
}
