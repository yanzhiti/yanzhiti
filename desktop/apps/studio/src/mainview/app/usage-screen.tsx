import { useEffect } from "react";
import { RefreshCwIcon } from "lucide-react";
import { Button } from "@ui/button";
import { Spinner } from "@ui/spinner";
import { useT } from "@stores/ui-lang";
import { useUsageDashboard } from "@stores/usage-dashboard";
import { UsageTrajectoryView } from "./usage-trajectory-view";
import { UsageQuotaWarningBar } from "./usage-quota-warning-bar";

export function UsageScreen() {
  const t = useT();
  const {
    loading,
    error,
    results,
    groupBy,
    taskType,
    view,
    setGroupBy,
    setTaskType,
    setView,
    fetch,
  } = useUsageDashboard();

  useEffect(() => {
    void fetch();
  }, [fetch]);

  return (
    <div className="mx-auto flex h-full w-full max-w-5xl flex-col overflow-hidden px-6 py-6">
      <div className="mb-4 flex items-center justify-between">
        <h1 className="text-lg font-semibold">{t("apps.usage")}</h1>
        <div className="flex items-center gap-2">
          <div className="flex rounded-lg border p-0.5">
            <button
              type="button"
              onClick={() => setView("aggregate")}
              className={`rounded-md px-3 py-1 text-sm transition-colors ${
                view === "aggregate"
                  ? "bg-primary text-primary-foreground"
                  : "text-muted-foreground hover:bg-muted"
              }`}
            >
              {t("apps.usage.aggregate")}
            </button>
            <button
              type="button"
              onClick={() => setView("trajectory")}
              className={`rounded-md px-3 py-1 text-sm transition-colors ${
                view === "trajectory"
                  ? "bg-primary text-primary-foreground"
                  : "text-muted-foreground hover:bg-muted"
              }`}
            >
              {t("apps.usage.trajectory")}
            </button>
          </div>
          <select
            className="rounded border bg-background px-2 py-1 text-sm"
            value={groupBy[0] ?? "taskType"}
            onChange={(e) => setGroupBy([e.target.value as "taskType" | "day" | "modelId"])}
          >
            <option value="taskType">{t("settings.usageDashboard.byTaskType")}</option>
            <option value="day">{t("settings.usageDashboard.byDay")}</option>
            <option value="modelId">{t("settings.usageDashboard.byModel")}</option>
          </select>
          <select
            className="rounded border bg-background px-2 py-1 text-sm"
            value={taskType ?? ""}
            onChange={(e) => setTaskType(e.target.value || undefined)}
          >
            <option value="">{t("settings.usageDashboard.allTasks")}</option>
            <option value="chat">chat</option>
            <option value="ocr">ocr</option>
            <option value="translate">translate</option>
            <option value="pr_delivery">pr_delivery</option>
            <option value="swarm">swarm</option>
          </select>
          <Button variant="outline" size="sm" onClick={() => void fetch()} disabled={loading}>
            <RefreshCwIcon className="size-4" />
            {t("common.refresh")}
          </Button>
        </div>
      </div>

      <UsageQuotaWarningBar />

      <div className="flex-1 overflow-y-auto">
        {view === "trajectory" ? (
          <UsageTrajectoryView />
        ) : loading ? (
          <Spinner />
        ) : error ? (
          <div className="py-4 text-sm text-destructive">{error}</div>
        ) : results.length === 0 ? (
          <div className="py-8 text-center text-sm text-muted-foreground">
            {t("apps.usage.emptyData")}
          </div>
        ) : (
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="py-2">{t("settings.usageDashboard.key")}</th>
                <th className="py-2 text-right">{t("settings.usageDashboard.tokens")}</th>
                <th className="py-2 text-right">{t("settings.usageDashboard.cost")}</th>
              </tr>
            </thead>
            <tbody>
              {results.map((r) => (
                <tr key={Object.values(r.key).join("/")} className="border-b last:border-b-0">
                  <td className="py-2">{Object.values(r.key).join(" / ")}</td>
                  <td className="py-2 text-right">
                    {r.totalTokens ?? t("apps.usage.dataMissing")}
                  </td>
                  <td className="py-2 text-right">
                    {r.totalCostUsd ?? t("apps.usage.dataMissing")}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}
