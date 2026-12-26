import { useEffect } from "react";
import { rpcClient } from "@lib/rpc";
import { useAccountStore } from "@stores/account";
import { useUsageDashboard } from "@stores/usage-dashboard";
import { useT } from "@stores/ui-lang";

export function UsageQuotaWarningBar() {
  const t = useT();
  const quotaWarning = useUsageDashboard((s) => s.quotaWarning);
  const setQuotaWarning = useUsageDashboard((s) => s.setQuotaWarning);
  const currentAccount = useAccountStore((s) => s.currentAccount);

  useEffect(() => {
    const check = async () => {
      const accountId = currentAccount?.accountId ?? "guest";
      try {
        const result = await rpcClient.checkUsageQuota({ accountId });
        if (result.ok && result.usageRatio >= 0.9) {
          setQuotaWarning({
            percent: Math.round(result.usageRatio * 100),
            remaining: `${Math.round((1 - result.usageRatio) * 100)}%`,
          });
        } else {
          setQuotaWarning(null);
        }
      } catch {
        setQuotaWarning(null);
      }
    };
    void check();
  }, [setQuotaWarning, currentAccount]);

  if (!quotaWarning) return null;

  return (
    <div className="mb-3 flex items-center justify-between rounded-lg border border-amber-300 bg-amber-50 px-4 py-2 dark:border-amber-700 dark:bg-amber-950">
      <span className="text-sm text-amber-900 dark:text-amber-200">
        {t("apps.usage.quotaWarning", {
          percent: String(quotaWarning.percent),
          remaining: quotaWarning.remaining,
        })}
      </span>
    </div>
  );
}
