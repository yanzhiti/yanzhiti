import { useEffect } from "react";
import { useT } from "@stores/ui-lang";
import { useConsoleStore } from "@stores/console";
import { DualModelCard } from "./console/dual-model-card";
import { HitlCountCard } from "./console/hitl-count-card";

export function ConsoleScreen() {
  const t = useT();
  const refresh = useConsoleStore((s) => s.refresh);
  const connected = useConsoleStore((s) => s.connected);

  useEffect(() => {
    refresh();
    const interval = setInterval(refresh, 5000);
    return () => clearInterval(interval);
  }, [refresh]);

  return (
    <div className="flex h-full flex-col overflow-hidden p-4">
      {!connected && (
        <div className="mb-2 rounded bg-yellow-500/10 px-3 py-1.5 text-xs text-yellow-600">
          {t("console.disconnected")}
        </div>
      )}
      <div className="grid flex-1 grid-cols-2 gap-4 overflow-auto lg:grid-cols-4">
        <DualModelCard />
        <HitlCountCard />
      </div>
    </div>
  );
}
