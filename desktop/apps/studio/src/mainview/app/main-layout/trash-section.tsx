/**
 * 回收站面板（设置 → 数据 → 备份与恢复 tab 底部）。
 *
 * Agent 删除的文件 / 目录先进回收站，用户在这里恢复或彻底删除。
 * 文案走通俗路线：说"搬进回收站、可恢复"，不说"move-then-index"。
 */
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FolderIcon, RotateCcwIcon, Trash2Icon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { Switch } from "@ui/switch";
import { Spinner } from "@ui/spinner";
import { useT } from "@stores/ui-lang";
import { SettingsSection, SettingRow } from "./setting-ui";

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return "—";
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(2)} GB`;
  if (bytes >= 1024 ** 2) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  if (bytes >= 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  return `${bytes} B`;
}

function formatTime(ms: number): string {
  const date = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

type TrashItemView = {
  id: string;
  name: string;
  originalPath: string;
  kind: "file" | "dir";
  sizeBytes: number;
  deletedAt: number;
  conversationId?: number;
  source: string;
};

export function TrashSection() {
  const t = useT();
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const [confirmEmpty, setConfirmEmpty] = useState(false);

  const list = useQuery({
    queryKey: ["trash-items"],
    queryFn: () => rpcClient.listTrashItems(undefined),
  });

  const refresh = () => queryClient.invalidateQueries({ queryKey: ["trash-items"] });

  const settingsMutation = useMutation({
    mutationFn: (params: { enabled?: boolean; retentionDays?: number; maxGb?: number }) =>
      rpcClient.setTrashSettings(params),
    onSuccess: refresh,
  });

  const restoreMutation = useMutation({
    mutationFn: (id: string) => rpcClient.restoreTrashItem({ id }),
    onSuccess: (res) => {
      if (res.ok) {
        setNotice(t("trash.restored", { path: res.restoredPath ?? "" }));
        refresh();
      } else {
        setNotice(res.error ?? t("trash.actionFailed"));
      }
    },
    onError: (err) => setNotice(err instanceof Error ? err.message : String(err)),
  });

  const purgeMutation = useMutation({
    mutationFn: (id: string) => rpcClient.purgeTrashItem({ id }),
    onSuccess: (res) => {
      if (res.ok) refresh();
      else setNotice(res.error ?? t("trash.actionFailed"));
    },
    onError: (err) => setNotice(err instanceof Error ? err.message : String(err)),
  });

  const emptyMutation = useMutation({
    mutationFn: () => rpcClient.emptyTrash(undefined),
    onSuccess: (res) => {
      setConfirmEmpty(false);
      if (res.ok) {
        setNotice(t("trash.emptied", { count: String(res.removed ?? 0) }));
        refresh();
      } else {
        setNotice(res.error ?? t("trash.actionFailed"));
      }
    },
    onError: (err) => setNotice(err instanceof Error ? err.message : String(err)),
  });

  const data = list.data;
  const items: TrashItemView[] = data?.items ?? [];
  const settings = data?.settings;

  return (
    <SettingsSection title={t("trash.title")} description={t("trash.description")} className="mb-4">
      {notice && (
        <div className="mb-3 flex items-start justify-between gap-2 rounded-lg border px-3 py-2 text-xs">
          <span className="min-w-0 flex-1 break-words">{notice}</span>
          <button
            type="button"
            onClick={() => setNotice(null)}
            className="shrink-0 text-muted-foreground"
          >
            ×
          </button>
        </div>
      )}

      {settings && (
        <SettingRow title={t("trash.enabled")} description={t("trash.enabledHint")}>
          <Switch
            checked={settings.enabled}
            disabled={settingsMutation.isPending}
            onCheckedChange={(v) => settingsMutation.mutate({ enabled: v })}
          />
        </SettingRow>
      )}
      {settings && (
        <SettingRow title={t("trash.retention")} description={t("trash.retentionHint")}>
          <Input
            type="number"
            min={0}
            max={365}
            className="h-8 w-24"
            defaultValue={settings.retentionDays}
            key={`days-${settings.retentionDays}`}
            onBlur={(e) => {
              const days = Number.parseInt(e.target.value, 10);
              if (Number.isFinite(days) && days >= 0 && days !== settings.retentionDays) {
                settingsMutation.mutate({ retentionDays: days });
              }
            }}
          />
        </SettingRow>
      )}
      {settings && (
        <SettingRow title={t("trash.maxSize")} description={t("trash.maxSizeHint")}>
          <Input
            type="number"
            min={0}
            max={100}
            className="h-8 w-24"
            defaultValue={settings.maxGb}
            key={`gb-${settings.maxGb}`}
            onBlur={(e) => {
              const gb = Number.parseInt(e.target.value, 10);
              if (Number.isFinite(gb) && gb >= 0 && gb !== settings.maxGb) {
                settingsMutation.mutate({ maxGb: gb });
              }
            }}
          />
        </SettingRow>
      )}

      <div className="mt-3 flex items-center justify-between gap-2 border-t pt-3">
        <p className="text-[11px] text-muted-foreground">
          {t("trash.totalLine", {
            count: String(items.length),
            size: formatBytes(data?.totalBytes ?? 0),
          })}
        </p>
        {items.length > 0 && (
          <Button
            size="sm"
            variant="outline"
            disabled={emptyMutation.isPending}
            onClick={() => setConfirmEmpty(true)}
          >
            <Trash2Icon data-icon="inline-start" />
            {t("trash.empty")}
          </Button>
        )}
      </div>

      {list.isLoading ? (
        <p className="flex items-center gap-2 px-1 py-4 text-[11px] text-muted-foreground">
          <Spinner /> {t("trash.loading")}
        </p>
      ) : items.length === 0 ? (
        <p className="px-1 py-4 text-[11px] text-muted-foreground">{t("trash.emptyState")}</p>
      ) : (
        <div className="max-h-72 overflow-y-auto rounded-lg border">
          {items.map((item) => (
            <div
              key={item.id}
              className="flex items-center gap-3 border-b px-4 py-2.5 last:border-b-0"
            >
              {item.kind === "dir" ? (
                <FolderIcon className="size-3.5 shrink-0 text-muted-foreground" />
              ) : (
                <Trash2Icon className="size-3.5 shrink-0 text-muted-foreground" />
              )}
              <div className="min-w-0 flex-1">
                <p className="truncate text-xs font-medium">{item.name}</p>
                <p className="truncate text-[11px] text-muted-foreground" title={item.originalPath}>
                  {item.originalPath}
                </p>
                <p className="text-[11px] text-muted-foreground">
                  {formatTime(item.deletedAt)} · {formatBytes(item.sizeBytes)}
                  {item.conversationId !== undefined ? ` · ${t("trash.fromSession")}` : ""}
                </p>
              </div>
              <Button
                size="sm"
                variant="outline"
                disabled={restoreMutation.isPending}
                onClick={() => restoreMutation.mutate(item.id)}
              >
                <RotateCcwIcon data-icon="inline-start" />
                {t("trash.restore")}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                disabled={purgeMutation.isPending}
                title={t("trash.purge")}
                onClick={() => purgeMutation.mutate(item.id)}
              >
                <Trash2Icon className="size-3.5" />
              </Button>
            </div>
          ))}
        </div>
      )}

      {confirmEmpty && (
        <div className="mt-3 rounded-lg border border-destructive/40 bg-destructive/5 px-3 py-3 text-xs">
          <p className="mb-2">{t("trash.emptyConfirm")}</p>
          <div className="flex justify-end gap-2">
            <Button size="sm" variant="outline" onClick={() => setConfirmEmpty(false)}>
              {t("trash.emptyCancel")}
            </Button>
            <Button
              size="sm"
              variant="destructive"
              disabled={emptyMutation.isPending}
              onClick={() => emptyMutation.mutate()}
            >
              {emptyMutation.isPending ? <Spinner /> : t("trash.emptyConfirmYes")}
            </Button>
          </div>
        </div>
      )}
    </SettingsSection>
  );
}
