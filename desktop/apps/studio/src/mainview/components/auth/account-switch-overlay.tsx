import { useEffect, useState } from "react";
import { useAccountStore } from "@stores/account";
import { useT } from "@stores/ui-lang";

const SWITCH_TIMEOUT_MS = 10_000;

export function AccountSwitchOverlay() {
  const t = useT();
  const switching = useAccountStore((s) => s.switching);
  const switchingMessage = useAccountStore((s) => s.switchingMessage);
  const [timedOut, setTimedOut] = useState(false);

  useEffect(() => {
    if (!switching) {
      setTimedOut(false);
      return;
    }
    const timer = setTimeout(() => setTimedOut(true), SWITCH_TIMEOUT_MS);
    return () => clearTimeout(timer);
  }, [switching]);

  if (!switching) return null;

  return (
    <div
      className="fixed inset-0 z-[9999] flex items-center justify-center bg-background/80 backdrop-blur-sm"
      style={{ pointerEvents: "all" }}
      aria-modal="true"
      role="dialog"
    >
      <div className="flex flex-col items-center gap-3">
        <div className="size-8 animate-spin rounded-full border-2 border-primary border-t-transparent" />
        <p className="text-sm font-medium text-foreground">
          {timedOut
            ? t("account.switching.timeout")
            : switchingMessage || t("account.switching.title")}
        </p>
      </div>
    </div>
  );
}
