import { useT } from "@stores/ui-lang";
import { useConsoleStore } from "@stores/console";
import { cn } from "@/mainview/lib/utils";

export function DualModelCard() {
  const t = useT();
  const status = useConsoleStore((s) => s.status);

  const brain = status?.dualModel;
  const vision = status?.dualModel;

  return (
    <div className="space-y-2 rounded-lg border p-4">
      <h3 className="text-sm font-medium">{t("console.dualModel")}</h3>
      <div className="space-y-1 text-xs">
        <div className="flex items-center justify-between">
          <span>{t("console.dualModel.brain")}</span>
          <div className="flex items-center gap-1.5">
            <span
              className={cn(
                "h-2 w-2 rounded-full",
                brain?.brainOnline ? "bg-success-emphasis" : "bg-error-emphasis",
              )}
            />
            <span className="text-muted-foreground">{brain?.brainModel || "—"}</span>
          </div>
        </div>
        <div className="flex items-center justify-between">
          <span>{t("console.dualModel.vision")}</span>
          <div className="flex items-center gap-1.5">
            <span
              className={cn(
                "h-2 w-2 rounded-full",
                vision?.visionOnline ? "bg-success-emphasis" : "bg-error-emphasis",
              )}
            />
            <span className="text-muted-foreground">{vision?.visionModel || "—"}</span>
          </div>
        </div>
        {!vision?.visionOnline && (
          <p className="text-yellow-600">{t("console.dualModel.offline")}</p>
        )}
      </div>
    </div>
  );
}
