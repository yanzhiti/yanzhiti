import { useT } from "@stores/ui-lang";
import { useConsoleStore } from "@stores/console";
import { useAppStore } from "@stores/app";

export function HitlCountCard() {
  const t = useT();
  const status = useConsoleStore((s) => s.status);
  const setActiveApp = useAppStore((s) => s.setActiveApp);

  const count = status?.hitlPendingCount ?? 0;

  return (
    <div className="space-y-2 rounded-lg border p-4">
      <h3 className="text-sm font-medium">{t("console.hitl")}</h3>
      <button
        onClick={() => setActiveApp("hitl")}
        className="flex w-full items-center justify-between rounded px-2 py-1 text-xs hover:bg-muted"
      >
        <span>
          {count} {t("console.hitl.pending")}
        </span>
        <span className="text-primary">→</span>
      </button>
    </div>
  );
}
