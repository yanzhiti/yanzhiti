import { useT } from "@stores/ui-lang";
import { useJudgmentStore } from "@stores/judgment";
import { cn } from "@/mainview/lib/utils";

export function JudgmentModelCard() {
  const t = useT();
  const modelStatus = useJudgmentStore((s) => s.modelStatus);

  const status = modelStatus?.available ? "online" : modelStatus ? "degraded" : "offline";
  const statusColor =
    status === "online" ? "bg-success-emphasis" : status === "degraded" ? "bg-yellow-500" : "bg-error-emphasis";

  return (
    <div className="space-y-2 rounded-lg border p-4">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-medium">{t("judgment.modelStatus")}</h3>
        <div className="flex items-center gap-2">
          <span className={cn("h-2 w-2 rounded-full", statusColor)} />
          <span className="text-xs text-muted-foreground">
            {status === "online"
              ? t("judgment.model.online")
              : status === "degraded"
                ? t("judgment.model.degraded")
                : t("judgment.model.offline")}
          </span>
        </div>
      </div>
      {modelStatus && (
        <div className="grid grid-cols-2 gap-2 text-xs">
          <div>
            <span className="text-muted-foreground">{t("judgment.model.backend")}:</span>{" "}
            <span className="font-mono">{modelStatus.model}</span>
          </div>
          <div>
            <span className="text-muted-foreground">{t("judgment.model.latency")}:</span>{" "}
            <span className="font-mono">{modelStatus.avgLatencyMs}ms</span>
          </div>
          <div>
            <span className="text-muted-foreground">{t("judgment.model.version")}:</span>{" "}
            <span className="font-mono">{modelStatus.judgeVersion}</span>
          </div>
        </div>
      )}
      {status === "degraded" && (
        <p className="text-xs text-yellow-600">{t("judgment.model.degraded")}</p>
      )}
    </div>
  );
}
