import { useEffect, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { DownloadIcon, RefreshCwIcon, SparklesIcon } from "lucide-react";

import { Button } from "@ui/button";
import { Skeleton } from "@ui/skeleton";
import { rpcClient } from "@lib/rpc";
import { QUOTA_LOGS_KEY, useQuotaRefresh } from "../lib/quota-refresh";
import { useT } from "@stores/ui-lang";
import { useRouter } from "@stores/router";
import { cn } from "@/mainview/lib/utils";
import {
  formatQuotaPoints,
  type QuotaLogEntry,
  type QuotaProviderStatus,
} from "@/shared/cloud-providers";
import { planProgressPercent, useQuotaStatus } from "../components/quota-pill";

/**
 * 用量管理（设置 → 数据）：账号小窗「积分用量」入口的落地页。
 *
 * 参照 TRAE 桌面端的用量管理页：顶部「总可用积分」大数字卡 + 累计/今日/本月
 * 消耗，下面是用量明细工具条（今天 / 7 天 / 30 天预设 + 日期范围）+ 导出 CSV
 * + 明细表（时间 / 模型名称 / Tokens / 消耗积分）。
 *
 * 数据两口来源，口径一致（New API 站点真实扣费）：
 * - 余额卡走 quotaStatus 快照（60s 缓存，与顶栏胶囊同源）；
 * - 明细走 quotaLogs RPC（按窗口分页翻全量，最多 2000 条 / 服务商，60s 缓存）。
 * - 刷新按钮走统一的 useQuotaRefresh：先清主进程缓存再重拉，不是只失效
 *   webview 的 react-query（那样 RPC 仍会命中主进程 60s 旧快照）。
 * 不在本地另算一套，避免口径漂移。
 */

const DAY_MS = 86_400_000;

function timeFull(ms: number): string {
  try {
    return new Date(ms).toLocaleString([], {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
    });
  } catch {
    return "";
  }
}

/** <input type="date"> 需要的 YYYY-MM-DD（本地时区）。 */
function dateInputValue(ms: number): string {
  const d = new Date(ms);
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  return `${d.getFullYear()}-${mm}-${dd}`;
}

function startOfToday(now = Date.now()): number {
  const d = new Date(now);
  d.setHours(0, 0, 0, 0);
  return d.getTime();
}

function csvEscape(v: string): string {
  return /[",\n\r]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v;
}

/** 预设范围：今天 / 7 天 / 30 天（都含今天，与 TRAE 的 11/04 - 11/10 同语义）。 */
type Preset = "today" | "7d" | "30d";

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0">
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="mt-0.5 truncate font-mono text-sm font-medium tabular-nums">{value}</p>
    </div>
  );
}

/** 余额卡：quotaStatus 快照（与顶栏胶囊同源），失败时带具体原因。 */
function ProviderBalanceCard({ status }: { status: QuotaProviderStatus }) {
  const t = useT();
  return (
    <div className="rounded-lg border p-4">
      <div className="mb-3 flex items-center gap-1.5 text-[13px] font-medium">
        <SparklesIcon className="size-3.5 shrink-0 text-amber-500" />
        <span className="truncate">{status.providerName}</span>
        {status.ok && status.subscription ? (
          <span className="shrink-0 rounded-full bg-amber-500/10 px-1.5 py-0.5 text-[11px] font-medium text-amber-600 dark:text-amber-400">
            {status.subscription.planTitle}
          </span>
        ) : null}
        {status.ok ? (
          <span className="shrink-0 text-[11px] font-normal text-muted-foreground">
            {t("quota.updatedAt", { time: timeFull(status.fetchedAt) })}
          </span>
        ) : null}
      </div>
      {status.ok ? (
        <div className="flex flex-wrap items-end gap-x-10 gap-y-3">
          <div>
            <p className="text-xs text-muted-foreground">{t("quota.balance")}</p>
            <p className="mt-1 font-mono text-3xl font-semibold tabular-nums">
              {status.balanceQuota.toLocaleString()}
            </p>
            <p className="mt-0.5 text-xs text-muted-foreground">
              {t("quota.points", { n: formatQuotaPoints(status.balanceQuota) })}
            </p>
          </div>
          <Stat label={t("quota.used")} value={status.usedQuota.toLocaleString()} />
          <Stat label={t("quota.today")} value={status.todayQuota.toLocaleString()} />
          <Stat label={t("quota.month")} value={status.monthQuota.toLocaleString()} />
        </div>
      ) : null}
      {status.ok && status.subscription && status.subscription.totalPoints > 0 ? (
        <div className="mt-3">
          <div className="h-2 w-full overflow-hidden rounded-full bg-muted">
            <div
              className="h-full rounded-full bg-amber-500"
              style={{ width: `${planProgressPercent(status) ?? 0}%` }}
            />
          </div>
          <div className="mt-1 flex items-center justify-between gap-2 text-xs text-muted-foreground">
            <span className="font-mono tabular-nums">
              {status.subscription.remainingPoints.toLocaleString()} /{" "}
              {status.subscription.totalPoints.toLocaleString()}
            </span>
            <span className="tabular-nums">{planProgressPercent(status)}%</span>
          </div>
          {status.subscription.expiresAt > 0 ? (
            <p className="mt-1 text-xs text-muted-foreground">
              {t("quota.sub.expires", {
                date: new Date(status.subscription.expiresAt).toLocaleDateString(),
              })}
            </p>
          ) : null}
        </div>
      ) : null}
      {status.ok ? null : (
        <p className="text-sm text-destructive">{status.error || t("quota.error")}</p>
      )}
    </div>
  );
}

export function PointsUsageScreen() {
  const t = useT();
  const setRoute = useRouter((s) => s.setRoute);
  const { refresh, isRefreshing } = useQuotaRefresh();

  // 余额快照（顶栏同源）
  const { data: statusData, isLoading: statusLoading } = useQuotaStatus();
  const providers = statusData?.providers ?? [];

  // 明细时间范围：预设（今天 / 7 天 / 30 天）或日期选择的自定义范围。
  const [preset, setPreset] = useState<Preset>("7d");
  const [isCustom, setIsCustom] = useState(false);
  const todayStart = startOfToday();
  const [customStart, setCustomStart] = useState(dateInputValue(todayStart - 6 * DAY_MS));
  const [customEnd, setCustomEnd] = useState(dateInputValue(todayStart));

  // 查询窗口终点（现在 + 60s 容差）的时钟基准：渲染期直接 Date.now() 会被 memo
  // 冻结，页面停留超过 60s 后窗口相对真实「现在」过期、漏掉最新记录。用秒级
  // 刷新的 now 状态驱动，窗口随时间推进（依赖含 now，时间到即重算）。
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 30_000);
    return () => clearInterval(timer);
  }, []);

  const { startMs, endMs } = useMemo(() => {
    const end = now + 60_000;
    if (isCustom) {
      // 自定义：起点取当天 0 点，终点取当天 24 点（含选中日全天）。
      const s = new Date(`${customStart}T00:00:00`).getTime();
      const e = new Date(`${customEnd}T23:59:59.999`).getTime();
      return {
        startMs: Number.isFinite(s) ? s : todayStart - 6 * DAY_MS,
        endMs: Number.isFinite(e) ? e : end,
      };
    }
    if (preset === "today") return { startMs: todayStart, endMs: end };
    if (preset === "7d") return { startMs: todayStart - 6 * DAY_MS, endMs: end };
    return { startMs: todayStart - 29 * DAY_MS, endMs: end };
  }, [preset, isCustom, customStart, customEnd, todayStart, now]);

  // 明细：按窗口分页翻全量（主进程 60s 缓存，切预设 / 重进页面不打站点）。
  const logsQuery = useQuery({
    queryKey: [...QUOTA_LOGS_KEY, startMs, endMs],
    queryFn: () => rpcClient.quotaLogs({ startMs, endMs }),
  });

  // 多服务商合并成一张表（常见只有 1 个；多个时加「服务商」列区分）。
  // logProviders 引用稳定化：`?? []` 每次渲染产生新数组，会让依赖 [logProviders]
  // 的 useMemo 每帧失效重算。用 useMemo 把空数组也缓存，引用稳定。
  const logProviders = useMemo(() => logsQuery.data?.providers ?? [], [logsQuery.data]);
  const failed = logProviders.filter((p) => !p.ok);
  const merged = useMemo(() => {
    const all: (QuotaLogEntry & { providerName: string })[] = [];
    for (const p of logProviders) {
      for (const e of p.entries) all.push({ ...e, providerName: p.providerName });
    }
    return all.sort((a, b) => b.createdAt - a.createdAt);
  }, [logProviders]);
  const truncated = logProviders.some((p) => p.truncated);
  const totalPoints = useMemo(() => merged.reduce((s, e) => s + e.quota, 0), [merged]);

  // 导出 CSV（UTF-8 + BOM，Excel 直接打开不乱码）。
  const exportCsv = () => {
    const cols = [
      t("pointsUsage.colTime"),
      ...(logProviders.length > 1 ? [t("pointsUsage.colProvider")] : []),
      t("pointsUsage.colModel"),
      t("pointsUsage.colPrompt"),
      t("pointsUsage.colCompletion"),
      t("pointsUsage.colPoints"),
    ];
    const lines = [cols.join(",")];
    for (const e of merged) {
      lines.push(
        [
          timeFull(e.createdAt),
          ...(logProviders.length > 1 ? [e.providerName] : []),
          e.modelName || "—",
          String(e.promptTokens),
          String(e.completionTokens),
          String(e.quota),
        ]
          .map(csvEscape)
          .join(","),
      );
    }
    const blob = new Blob([`\uFEFF${lines.join("\r\n")}`], {
      type: "text/csv;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `用量明细_${dateInputValue(startMs)}_${dateInputValue(endMs)}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const presetButton = (key: Preset, labelKey: string) => (
    <button
      key={key}
      type="button"
      onClick={() => {
        setIsCustom(false);
        setPreset(key);
      }}
      className={cn(
        "rounded-md px-3 py-1 text-sm transition-colors",
        !isCustom && preset === key
          ? "bg-primary text-primary-foreground"
          : "text-muted-foreground hover:bg-muted",
      )}
    >
      {t(labelKey)}
    </button>
  );

  return (
    <div className="mx-auto w-full max-w-5xl px-6 py-6">
      <h1 className="text-lg font-semibold tracking-tight">{t("pointsUsage.title")}</h1>
      <p className="mt-1 text-xs text-muted-foreground">{t("pointsUsage.desc")}</p>

      {/* 余额卡（没配任何积分统计 → 空态 + 去配置的路） */}
      <div className="mt-4 space-y-4">
        {providers.length === 0 ? (
          <div className="rounded-lg border border-dashed p-8 text-center">
            <p className="text-sm text-muted-foreground">{t("quota.notConfigured")}</p>
            <Button
              size="sm"
              variant="outline"
              className="mt-3"
              onClick={() => setRoute({ path: "settings", tab: "network" })}
            >
              {t("pointsUsage.gotoConfig")}
            </Button>
          </div>
        ) : (
          providers.map((p) => <ProviderBalanceCard key={p.providerId} status={p} />)
        )}
      </div>

      {/* 用量明细：工具条（预设 + 日期范围 | 合计 + 导出 + 刷新）+ 明细表 */}
      {providers.length > 0 && (
        <div className="mt-6">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2">
              <p className="mr-1 text-[13px] font-medium">{t("pointsUsage.detailTitle")}</p>
              <div className="flex rounded-lg border p-0.5">
                {presetButton("today", "pointsUsage.presetToday")}
                {presetButton("7d", "pointsUsage.preset7d")}
                {presetButton("30d", "pointsUsage.preset30d")}
              </div>
              <input
                type="date"
                value={dateInputValue(startMs)}
                onChange={(e) => {
                  if (!e.target.value) return;
                  setCustomStart(e.target.value);
                  setIsCustom(true);
                }}
                className="rounded-md border bg-background px-2 py-1 text-xs"
                aria-label={t("pointsUsage.colTime")}
              />
              <span className="text-xs text-muted-foreground">–</span>
              <input
                type="date"
                value={dateInputValue(endMs)}
                onChange={(e) => {
                  if (!e.target.value) return;
                  setCustomEnd(e.target.value);
                  setIsCustom(true);
                }}
                className="rounded-md border bg-background px-2 py-1 text-xs"
                aria-label={t("pointsUsage.colPoints")}
              />
            </div>
            <div className="flex items-center gap-2">
              {merged.length > 0 && (
                <span className="text-xs text-muted-foreground tabular-nums">
                  {t("pointsUsage.rangeSummary", {
                    n: String(merged.length),
                    points: totalPoints.toLocaleString(),
                  })}
                </span>
              )}
              <Button
                size="sm"
                variant="outline"
                disabled={merged.length === 0}
                onClick={exportCsv}
              >
                <DownloadIcon data-icon="inline-start" />
                {t("pointsUsage.export")}
              </Button>
              <Button
                size="sm"
                variant="outline"
                disabled={isRefreshing || logsQuery.isFetching || statusLoading}
                onClick={() => void refresh()}
              >
                <RefreshCwIcon
                  data-icon="inline-start"
                  className={cn(
                    (isRefreshing || logsQuery.isFetching || statusLoading) && "animate-spin",
                  )}
                />
                {t("pointsUsage.refresh")}
              </Button>
            </div>
          </div>

          {truncated ? (
            <p className="mt-2 text-xs text-amber-600 dark:text-amber-400">
              {t("pointsUsage.truncated", { n: "2000" })}
            </p>
          ) : null}

          {logsQuery.isLoading ? (
            /* 加载期不再交白卷（原来直接渲染 null）：按表格行高铺骨架，数据到时不跳 */
            <div className="mt-3 space-y-2" aria-busy="true" aria-live="polite">
              {Array.from({ length: 6 }, (_, i) => (
                <Skeleton key={i} className="h-8 w-full rounded-md" />
              ))}
            </div>
          ) : merged.length === 0 ? (
            <p className="mt-3 py-4 text-sm text-muted-foreground">
              {t("pointsUsage.noDataInRange")}
            </p>
          ) : (
            <table className="mt-3 w-full text-sm">
              <thead>
                <tr className="border-b text-left text-xs text-muted-foreground">
                  <th className="py-1.5 pr-3 font-medium">{t("pointsUsage.colTime")}</th>
                  {logProviders.length > 1 && (
                    <th className="py-1.5 pr-3 font-medium">{t("pointsUsage.colProvider")}</th>
                  )}
                  <th className="py-1.5 pr-3 font-medium">{t("pointsUsage.colModel")}</th>
                  <th className="py-1.5 pr-3 text-right font-medium">
                    {t("pointsUsage.colPrompt")}
                  </th>
                  <th className="py-1.5 pr-3 text-right font-medium">
                    {t("pointsUsage.colCompletion")}
                  </th>
                  <th className="py-1.5 text-right font-medium">{t("pointsUsage.colPoints")}</th>
                </tr>
              </thead>
              <tbody>
                {merged.map((e) => (
                  <tr
                    key={`${e.providerName}-${e.createdAt}-${e.modelName}-${e.quota}`}
                    className="border-b last:border-b-0"
                  >
                    <td className="py-2 pr-3 whitespace-nowrap text-muted-foreground tabular-nums">
                      {timeFull(e.createdAt)}
                    </td>
                    {logProviders.length > 1 && (
                      <td className="max-w-[140px] truncate py-2 pr-3" title={e.providerName}>
                        {e.providerName}
                      </td>
                    )}
                    <td
                      className="max-w-[220px] truncate py-2 pr-3 font-mono text-[13px]"
                      title={e.modelName}
                    >
                      {e.modelName || "—"}
                    </td>
                    <td className="py-2 pr-3 text-right text-muted-foreground tabular-nums">
                      {e.promptTokens.toLocaleString()}
                    </td>
                    <td className="py-2 pr-3 text-right text-muted-foreground tabular-nums">
                      {e.completionTokens.toLocaleString()}
                    </td>
                    <td className="py-2 text-right font-mono tabular-nums">
                      −{formatQuotaPoints(e.quota)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}

          {/* 明细拉取失败的服务商：错误行（余额卡可能是好的，分开报） */}
          {failed.map((p) => (
            <p key={p.providerId} className="mt-2 text-xs text-destructive">
              {p.providerName}：{p.error || t("quota.error")}
            </p>
          ))}
        </div>
      )}
    </div>
  );
}
