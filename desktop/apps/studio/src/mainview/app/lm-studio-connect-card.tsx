import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2Icon,
  FolderOpenIcon,
  Link2Icon,
  Loader2Icon,
  PlugZapIcon,
  SearchIcon,
  UnplugIcon,
} from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { Button } from "@ui/button";
import { Input } from "@ui/input";
import { Label } from "@ui/label";
import { useT } from "@stores/ui-lang";
import type { ModelCategory } from "@/shared/modelscope";
import { cn } from "@/mainview/lib/utils";

type Tab = "service" | "files";

type ProbeResult = {
  ok: boolean;
  baseUrl?: string;
  models?: string[];
  error?: string;
  tried?: string[];
};

type Status = {
  connected: boolean;
  providerId?: string;
  baseUrl?: string;
  models?: { id: string; types?: ModelCategory[] }[];
  active?: boolean;
};

type FilesResult = {
  ok: boolean;
  dir: string;
  exists: boolean;
  files: string[];
  error?: string;
};

/**
 * LM Studio 一键接入卡片：两个 tab —— 「连运行中的服务」与「模型文件」。
 *
 * 服务 tab 是核心：探测本机 /v1/models → 一键连接（后端幂等建厂商 + 激活 + 切
 * remote）→ 回显已连地址与模型。所有状态直接内联展示，不引额外 toast 依赖。
 * 连接成功后让「已安装模型 / 服务商 / 设置 / 对话模型」几组查询失效，界面立刻同步。
 */
export function LmStudioConnectCard() {
  const t = useT();
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<Tab>("service");
  const [address, setAddress] = useState("");
  const [probe, setProbe] = useState<ProbeResult | null>(null);

  const statusQuery = useQuery({
    queryKey: ["lmstudio-status"],
    queryFn: () => rpcClient.lmStudioStatus(),
  });
  const status = statusQuery.data as Status | undefined;

  const filesQuery = useQuery({
    queryKey: ["lmstudio-files"],
    queryFn: () => rpcClient.lmStudioFiles(),
    enabled: tab === "files",
  });
  const files = filesQuery.data as FilesResult | undefined;

  const invalidate = () => {
    queryClient.invalidateQueries({ queryKey: ["lmstudio-status"] });
    queryClient.invalidateQueries({ queryKey: ["lmstudio-files"] });
    queryClient.invalidateQueries({ queryKey: ["cloud-providers"] });
    queryClient.invalidateQueries({ queryKey: ["installed-models"] });
    queryClient.invalidateQueries({ queryKey: ["settings"] });
    queryClient.invalidateQueries({ queryKey: ["chat-models"] });
    queryClient.invalidateQueries();
  };

  const probeMutation = useMutation({
    mutationFn: () => rpcClient.lmStudioProbe(address.trim() ? { baseUrl: address.trim() } : undefined),
    onSuccess: (res) => setProbe(res as ProbeResult),
    onError: (e) => setProbe({ ok: false, error: String(e) }),
  });

  const connectMutation = useMutation({
    mutationFn: () =>
      rpcClient.lmStudioConnect(address.trim() ? { baseUrl: address.trim() } : undefined),
    onSuccess: (res) => {
      if (res.ok) {
        setProbe({
          ok: true,
          baseUrl: res.baseUrl,
          models: res.models,
        });
      } else {
        setProbe({ ok: false, error: res.error });
      }
      invalidate();
    },
    onError: (e) => setProbe({ ok: false, error: String(e) }),
  });

  const disconnectMutation = useMutation({
    mutationFn: () => rpcClient.lmStudioDisconnect(undefined),
    onSuccess: () => {
      setProbe(null);
      invalidate();
    },
  });

  const shownProbe = probe ?? (status?.connected
    ? { ok: true as const, baseUrl: status.baseUrl, models: status.models?.map((m) => m.id) }
    : null);

  return (
    <div className="flex flex-col gap-3 rounded-lg border bg-muted/20 p-3">
      <div className="flex items-start gap-2.5">
        <span className="mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-md bg-primary/10 text-primary">
          <PlugZapIcon className="size-4" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2">
            <h3 className="text-sm font-medium">{t("lmstudio.title")}</h3>
            <span
              className={cn(
                "rounded-full px-2 py-0.5 text-[10px] font-medium",
                status?.connected
                  ? "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400"
                  : "bg-muted text-muted-foreground",
              )}
            >
              {status?.connected ? t("lmstudio.status.connected") : t("lmstudio.status.disconnected")}
            </span>
          </div>
          <p className="mt-0.5 text-[11px] text-muted-foreground">{t("lmstudio.subtitle")}</p>
        </div>
      </div>

      {/* Tab 切换 */}
      <div className="flex gap-1 rounded-md bg-muted p-0.5">
        <button
          type="button"
          onClick={() => setTab("service")}
          className={cn(
            "flex flex-1 items-center justify-center gap-1.5 rounded px-2 py-1 text-xs transition-colors",
            tab === "service" ? "bg-background font-medium shadow-sm" : "text-muted-foreground",
          )}
        >
          <Link2Icon className="size-3.5" />
          {t("lmstudio.tab.service")}
        </button>
        <button
          type="button"
          onClick={() => setTab("files")}
          className={cn(
            "flex flex-1 items-center justify-center gap-1.5 rounded px-2 py-1 text-xs transition-colors",
            tab === "files" ? "bg-background font-medium shadow-sm" : "text-muted-foreground",
          )}
        >
          <FolderOpenIcon className="size-3.5" />
          {t("lmstudio.tab.files")}
        </button>
      </div>

      {tab === "service" ? (
        <div className="flex flex-col gap-2.5">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="lmstudio-address" className="text-xs">
              {t("lmstudio.address")}
            </Label>
            <Input
              id="lmstudio-address"
              placeholder={t("lmstudio.addressPh")}
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              className="h-8 font-mono text-xs"
            />
            <p className="text-[11px] text-muted-foreground">{t("lmstudio.hint")}</p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              size="sm"
              variant="outline"
              disabled={probeMutation.isPending || connectMutation.isPending}
              onClick={() => probeMutation.mutate()}
            >
              {probeMutation.isPending ? (
                <Loader2Icon data-icon="inline-start" className="animate-spin" />
              ) : (
                <SearchIcon data-icon="inline-start" className="size-3.5" />
              )}
              {t("lmstudio.probe")}
            </Button>
            <Button
              size="sm"
              disabled={connectMutation.isPending || probeMutation.isPending}
              onClick={() => connectMutation.mutate()}
            >
              {connectMutation.isPending ? (
                <Loader2Icon data-icon="inline-start" className="animate-spin" />
              ) : (
                <PlugZapIcon data-icon="inline-start" className="size-3.5" />
              )}
              {t("lmstudio.connect")}
            </Button>
            {status?.connected && (
              <Button
                size="sm"
                variant="ghost"
                disabled={disconnectMutation.isPending}
                onClick={() => disconnectMutation.mutate()}
              >
                {disconnectMutation.isPending ? (
                  <Loader2Icon data-icon="inline-start" className="animate-spin" />
                ) : (
                  <UnplugIcon data-icon="inline-start" className="size-3.5" />
                )}
                {t("lmstudio.disconnect")}
              </Button>
            )}
            {status?.active && (
              <span className="flex items-center gap-1 text-[11px] text-emerald-600 dark:text-emerald-400">
                <CheckCircle2Icon className="size-3.5" />
                {t("lmstudio.status.active")}
              </span>
            )}
          </div>

          {shownProbe && (
            <div className="flex flex-col gap-1.5 rounded-md border px-3 py-2">
              {shownProbe.ok ? (
                <>
                  <p className="flex items-center gap-1.5 text-xs text-emerald-600 dark:text-emerald-400">
                    <CheckCircle2Icon className="size-3.5" />
                    {t("lmstudio.found", { count: String(shownProbe.models?.length ?? 0) })}
                  </p>
                  {shownProbe.baseUrl && (
                    <p className="truncate font-mono text-[11px] text-muted-foreground">
                      {t("lmstudio.status.endpoint")}: {shownProbe.baseUrl}
                    </p>
                  )}
                  {(shownProbe.models?.length ?? 0) > 0 && (
                    <ul className="flex flex-col gap-0.5">
                      {shownProbe.models!.map((id) => (
                        <li key={id} className="truncate font-mono text-[11px] text-muted-foreground">
                          · {id}
                        </li>
                      ))}
                    </ul>
                  )}
                </>
              ) : (
                <>
                  <p className="text-xs text-muted-foreground">
                    {shownProbe.error || t("lmstudio.noFound")}
                  </p>
                  {(shownProbe.tried?.length ?? 0) > 0 && (
                    <p className="truncate text-[10px] text-muted-foreground/70" title={shownProbe.tried!.join(", ")}>
                      {t("lmstudio.tried", { list: shownProbe.tried!.join(", ") })}
                    </p>
                  )}
                </>
              )}
            </div>
          )}
        </div>
      ) : (
        <div className="flex flex-col gap-2.5">
          <p className="text-[11px] text-muted-foreground">{t("lmstudio.tab.files.hint")}</p>
          {filesQuery.isLoading ? (
            <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
              <Loader2Icon className="size-3.5 animate-spin" /> …
            </p>
          ) : files && files.exists ? (
            <div className="flex flex-col gap-1.5 rounded-md border px-3 py-2">
              <p className="text-xs">
                {files.files.length > 0
                  ? t("lmstudio.files.count", { count: String(files.files.length) })
                  : t("lmstudio.files.none")}
              </p>
              <p className="truncate font-mono text-[11px] text-muted-foreground" title={files.dir}>
                {t("lmstudio.files.dir")}: {files.dir}
              </p>
              {files.files.length > 0 && (
                <ul className="flex flex-col gap-0.5">
                  {files.files.slice(0, 5).map((f) => (
                    <li key={f} className="truncate font-mono text-[11px] text-muted-foreground">
                      · {f.split(/[\\/]/).pop()}
                    </li>
                  ))}
                  {files.files.length > 5 && (
                    <li className="text-[11px] text-muted-foreground">
                      … +{files.files.length - 5}
                    </li>
                  )}
                </ul>
              )}
            </div>
          ) : (
            <p className="rounded-md border border-dashed px-3 py-2 text-xs text-muted-foreground">
              {files?.error ?? t("lmstudio.files.missing")}
            </p>
          )}
          <div className="flex flex-wrap gap-2">
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                document.getElementById("lm-installed-models")?.scrollIntoView({
                  behavior: "smooth",
                  block: "start",
                });
              }}
            >
              {t("lmstudio.files.open")}
            </Button>
            {files?.exists && (
              <Button
                size="sm"
                variant="ghost"
                onClick={() => {
                  void rpcClient.showInExplorer({ filePath: files.dir }).catch(() => {});
                }}
              >
                <FolderOpenIcon data-icon="inline-start" className="size-3.5" />
                {t("lmstudio.files.openDir")}
              </Button>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
