import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { LogOutIcon, Loader2Icon, HardDriveIcon, ClockIcon } from "lucide-react";

import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@ui/dialog";
import { Button } from "@ui/button";

import { rpcClient } from "@lib/rpc";
import { cn } from "@lib/utils";
import { useAccountStore } from "@stores/account";
import { useT } from "@stores/ui-lang";

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(1)} GB`;
}

function formatRelativeTime(ts: number | null): string {
  if (ts === null) return "—";
  const diff = Date.now() - ts;
  if (diff < 60_000) return "刚刚";
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`;
  return `${Math.floor(diff / 86_400_000)} 天前`;
}

export function AccountManageDialog() {
  const t = useT();
  const open = useAccountStore((s) => s.manageDialogOpen);
  const setOpen = useAccountStore((s) => s.setManageDialogOpen);
  const migrateGuest = useAccountStore((s) => s.migrateGuest);
  const queryClient = useQueryClient();

  const [loggingOutId, setLoggingOutId] = useState<string | null>(null);
  const [migratePrompt, setMigratePrompt] = useState<string | null>(null);
  const [migrating, setMigrating] = useState(false);

  const { data: accounts, refetch } = useQuery({
    queryKey: ["account-manage-list"],
    queryFn: async () => {
      const result = await rpcClient.listAccounts(undefined);
      if (result.ok) return result.accounts;
      return [];
    },
    enabled: open,
  });

  const { data: guestData } = useQuery({
    queryKey: ["guest-data-info"],
    queryFn: async () => {
      const result = await rpcClient.getGuestDataInfo(undefined);
      return result;
    },
    enabled: open,
  });

  useEffect(() => {
    if (open && guestData?.hasData && guestData?.sizeBytes > 0) {
      setMigratePrompt(guestData.sizeBytes.toString());
    }
  }, [open, guestData]);

  const handleLogout = async (accountId: string) => {
    setLoggingOutId(accountId);
    try {
      await rpcClient.logoutAccountRpc({ accountId });
      await refetch();
      await queryClient.invalidateQueries({ queryKey: ["account-list"] });
    } finally {
      setLoggingOutId(null);
    }
  };

  const handleMigrate = async () => {
    const current = useAccountStore.getState().currentAccount;
    if (!current) return;
    setMigrating(true);
    try {
      await migrateGuest(current.accountId);
      setMigratePrompt(null);
    } finally {
      setMigrating(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogContent className="max-w-2xl">
        <DialogHeader>
          <DialogTitle>{t("account.manage.title")}</DialogTitle>
        </DialogHeader>

        {migratePrompt && (
          <div className="flex items-center justify-between rounded-lg border border-amber-300 bg-amber-50 px-4 py-3 dark:border-amber-700 dark:bg-amber-950">
            <span className="text-sm text-amber-900 dark:text-amber-200">
              {t("account.guest.migratePrompt")}
            </span>
            <Button size="sm" disabled={migrating} onClick={() => void handleMigrate()}>
              {migrating ? (
                <Loader2Icon className="size-4 animate-spin" />
              ) : (
                t("account.guest.migrateAction")
              )}
            </Button>
          </div>
        )}

        <div className="max-h-[400px] overflow-y-auto rounded-lg border">
          <div className="grid grid-cols-[1fr_auto_auto_auto_auto] gap-x-3 border-b px-3 py-2 text-xs font-medium text-muted-foreground">
            <span>{t("account.manage.name")}</span>
            <span>{t("account.manage.status")}</span>
            <span>{t("account.manage.dataSize")}</span>
            <span>{t("account.manage.lastActive")}</span>
            <span className="text-right">{t("account.manage.actions")}</span>
          </div>
          {(accounts ?? []).map((account) => (
            <div
              key={account.accountId}
              className="grid grid-cols-[1fr_auto_auto_auto_auto] items-center gap-x-3 border-b px-3 py-2 text-sm last:border-b-0"
            >
              <span className="font-medium">{account.displayName}</span>
              <span>
                <span
                  className={cn(
                    "rounded-full px-2 py-0.5 text-xs",
                    account.status === "active" &&
                      "bg-emerald-100 text-emerald-700 dark:bg-emerald-950 dark:text-emerald-300",
                    account.status === "disabled" && "bg-muted text-muted-foreground",
                    account.status === "guest" &&
                      "bg-blue-100 text-blue-700 dark:bg-blue-950 dark:text-blue-300",
                  )}
                >
                  {t(`account.manage.statusLabel.${account.status}`)}
                </span>
              </span>
              <span className="flex items-center gap-1 text-xs text-muted-foreground">
                <HardDriveIcon className="size-3" />
                {formatBytes(account.dataSizeBytes)}
              </span>
              <span className="flex items-center gap-1 text-xs text-muted-foreground">
                <ClockIcon className="size-3" />
                {formatRelativeTime(account.lastUsedAt)}
              </span>
              <span className="text-right">
                {account.status !== "guest" && (
                  <Button
                    variant="ghost"
                    size="sm"
                    disabled={loggingOutId === account.accountId}
                    onClick={() => void handleLogout(account.accountId)}
                  >
                    {loggingOutId === account.accountId ? (
                      <Loader2Icon className="size-4 animate-spin" />
                    ) : (
                      <LogOutIcon className="size-4" />
                    )}
                  </Button>
                )}
              </span>
            </div>
          ))}
        </div>
      </DialogContent>
    </Dialog>
  );
}
