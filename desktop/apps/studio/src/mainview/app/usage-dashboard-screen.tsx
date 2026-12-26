import { useEffect } from "react";
import { ChartColumnIcon, RefreshCwIcon } from "lucide-react";
import { Button } from "@ui/button";
import { Spinner } from "@ui/spinner";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@ui/select";
import { useT } from "@stores/ui-lang";
import { useUsageDashboard } from "@stores/usage-dashboard";
import { SettingsSection } from "./main-layout/setting-ui";

export function UsageDashboardScreen() {
  const t = useT();
  const { loading, error, results, groupBy, taskType, setGroupBy, setTaskType, fetch } =
    useUsageDashboard();

  useEffect(() => {
    void fetch();
  }, [fetch]);

  return (
    <SettingsSection
      title={t("settings.usageDashboard.title")}
      description={t("settings.usageDashboard.desc")}
    >
      <div className="flex items-center gap-2 px-4 py-2">
        <Select
          value={groupBy[0] ?? "taskType"}
          onValueChange={(v) => setGroupBy([v as "taskType" | "day" | "modelId"])}
        >
          <SelectTrigger className="w-44">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="taskType">{t("settings.usageDashboard.byTaskType")}</SelectItem>
            <SelectItem value="day">{t("settings.usageDashboard.byDay")}</SelectItem>
            <SelectItem value="modelId">{t("settings.usageDashboard.byModel")}</SelectItem>
          </SelectContent>
        </Select>
        {/* Radix 不允许空字符串 item value，用哨兵值表示「全部任务」。 */}
        <Select
          value={taskType ?? "__all__"}
          onValueChange={(v) => setTaskType(v === "__all__" ? undefined : v)}
        >
          <SelectTrigger className="w-40">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="__all__">{t("settings.usageDashboard.allTasks")}</SelectItem>
            <SelectItem value="chat">chat</SelectItem>
            <SelectItem value="ocr">ocr</SelectItem>
            <SelectItem value="translate">translate</SelectItem>
            <SelectItem value="pr_delivery">pr_delivery</SelectItem>
            <SelectItem value="swarm">swarm</SelectItem>
          </SelectContent>
        </Select>
        <Button variant="outline" size="sm" onClick={() => void fetch()} disabled={loading}>
          <RefreshCwIcon className="size-4" />
          {t("common.refresh")}
        </Button>
      </div>

      {loading ? (
        <div className="px-4 py-6">
          <Spinner />
        </div>
      ) : error ? (
        <div className="px-4 py-4 text-sm text-destructive">{error}</div>
      ) : results.length === 0 ? (
        <div className="flex flex-col items-center gap-2 px-4 py-10 text-center">
          <ChartColumnIcon className="size-8 text-muted-foreground/40" />
          <p className="text-sm text-muted-foreground">{t("settings.usageDashboard.noData")}</p>
        </div>
      ) : (
        <div className="px-4 pb-4">
          <table className="w-full text-sm">
          <thead>
            <tr className="border-b text-left text-muted-foreground">
              <th className="py-2">{t("settings.usageDashboard.key")}</th>
              <th className="py-2 text-right">{t("settings.usageDashboard.tokens")}</th>
              <th className="py-2 text-right">{t("settings.usageDashboard.cost")}</th>
              <th className="py-2 text-right">{t("settings.usageDashboard.success")}</th>
              <th className="py-2 text-right">{t("settings.usageDashboard.failure")}</th>
              <th className="py-2 text-right">{t("settings.usageDashboard.avgMs")}</th>
            </tr>
          </thead>
          <tbody>
            {results.map((row, i) => (
              <tr key={i} className="border-b">
                <td className="py-2">{JSON.stringify(row.key)}</td>
                <td className="py-2 text-right">{row.totalTokens.toLocaleString()}</td>
                <td className="py-2 text-right">${row.totalCostUsd.toFixed(4)}</td>
                <td className="py-2 text-right">{row.successCount}</td>
                <td className="py-2 text-right">{row.failureCount}</td>
                <td className="py-2 text-right">{Math.round(row.avgDurationMs)}</td>
              </tr>
            ))}
          </tbody>
          </table>
        </div>
      )}
    </SettingsSection>
  );
}
