import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { SearchIcon, Trash2Icon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { useT } from "@stores/ui-lang";
import { Button } from "@ui/button";
import { cn } from "@/mainview/lib/utils";
import type { AppLogLevel, AppLogQuery } from "../../../bun/app-log";

const LOG_SOURCES = [
  "app",
  "client",
  "agent",
  "chat",
  "image",
  "video",
  "tts",
  "asr",
  "ocr",
  "translate",
  "media-server",
  "server",
  "gateway",
  "download",
  "engine",
  "skills",
  "kb",
  "memory",
  "backup",
  "mcp",
  "automation",
  "simul",
  "update",
  "notice",
  "usage",
  "cli",
  "jev",
  "router",
  "command-center",
  "signaling",
  "work2skill",
  "recording",
  "voice-bridge",
  "input-sim",
  "kb-triples",
];

const LEVEL_BADGE: Record<AppLogLevel, string> = {
  debug: "bg-gray-500/20 text-gray-400",
  info: "bg-blue-500/20 text-blue-400",
  warn: "bg-amber-500/20 text-amber-400",
  error: "bg-error-emphasis/20 text-error-strong",
};

const LEVELS: (AppLogLevel | "")[] = ["", "error", "warn", "info", "debug"];

function formatTs(ts: number): string {
  const d = new Date(ts);
  return (
    d.toLocaleTimeString("zh-CN", { hour12: false }) +
    "." +
    String(d.getMilliseconds()).padStart(3, "0")
  );
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

/**
 * 统一应用日志查看器（`<dataDir>/logs/app.log`）。
 *
 * 后端 `getAppLogs` 已支持 level / source / search / limit / since 过滤，
 * 这里提供前端控件：级别按钮组、来源下拉、搜索框、条数、文件列表、清空。
 * 2s 自动轮询，与仪表盘同频。
 */
export function AppLogViewer() {
  const t = useT();
  const queryClient = useQueryClient();
  const [level, setLevel] = useState<AppLogLevel | "">("");
  const [source, setSource] = useState("");
  const [search, setSearch] = useState("");
  const [limit, setLimit] = useState(200);

  const query: AppLogQuery = useMemo(
    () => ({
      ...(level ? { level } : {}),
      ...(source ? { source } : {}),
      ...(search ? { search } : {}),
      limit,
      oldestFirst: false,
    }),
    [level, source, search, limit],
  );

  const { data, isLoading } = useQuery({
    queryKey: ["appLogs", query],
    queryFn: async () => rpcClient.getAppLogs(query),
    refetchInterval: 2000,
  });

  const { data: logInfo } = useQuery({
    queryKey: ["appLogInfo"],
    queryFn: async () => rpcClient.getAppLogInfo(undefined),
    refetchInterval: 5000,
  });

  const clearMutation = useMutation({
    mutationFn: async () => rpcClient.clearAppLogs(undefined),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["appLogs"] });
      queryClient.invalidateQueries({ queryKey: ["appLogInfo"] });
    },
  });

  const entries = data?.entries ?? [];

  return (
    <div className="flex h-full min-h-0 flex-col gap-2">
      {/* 工具栏 */}
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex items-center gap-1">
          <span className="text-[11px] text-muted-foreground">{t("console.level")}</span>
          {LEVELS.map((lv) => (
            <button
              key={lv}
              type="button"
              onClick={() => setLevel(lv)}
              className={cn(
                "rounded px-2 py-0.5 text-[11px] font-medium transition-colors",
                level === lv
                  ? "bg-primary text-primary-foreground"
                  : "bg-muted text-muted-foreground hover:bg-muted/80",
              )}
            >
              {lv === "" ? t("console.all") : lv.toUpperCase()}
            </button>
          ))}
        </div>

        <select
          value={source}
          onChange={(e) => setSource(e.target.value)}
          className="h-7 rounded border bg-background px-2 text-[11px]"
        >
          <option value="">{t("console.allSources")}</option>
          {LOG_SOURCES.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </select>

        <div className="relative flex items-center">
          <SearchIcon className="absolute left-2 size-3 text-muted-foreground" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={t("console.search")}
            className="h-7 w-40 rounded border bg-background pr-2 pl-7 text-[11px]"
          />
        </div>

        <div className="flex items-center gap-1">
          <span className="text-[11px] text-muted-foreground">{t("console.limit")}</span>
          <input
            type="number"
            value={limit}
            onChange={(e) => setLimit(Math.max(1, Math.min(2000, Number(e.target.value) || 200)))}
            className="h-7 w-16 rounded border bg-background px-2 text-[11px] tabular-nums"
          />
        </div>

        <div className="flex-1" />

        <Button
          variant="ghost"
          size="xs"
          onClick={() => clearMutation.mutate()}
          disabled={clearMutation.isPending}
        >
          <Trash2Icon className="size-3.5" />
          {t("console.clear")}
        </Button>
      </div>

      {/* 文件信息 */}
      {logInfo && logInfo.files.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 text-[10px] text-muted-foreground">
          <span>{t("console.files")}:</span>
          {logInfo.files.map((f) => (
            <span key={f.path} className="rounded bg-muted px-1.5 py-0.5">
              {f.path.split(/[\\/]/).pop()}
              {f.rotated ? " (rotated)" : ""} · {formatSize(f.size)}
            </span>
          ))}
          <span className="ml-auto">
            {t("console.memoryEntries")}: {logInfo.memoryEntries}
          </span>
        </div>
      )}

      {/* 日志列表 */}
      <div className="min-h-0 flex-1 overflow-y-auto rounded-lg border bg-zinc-950 font-mono text-[11px] leading-relaxed">
        {isLoading ? (
          <div className="p-4 text-center text-muted-foreground">…</div>
        ) : entries.length === 0 ? (
          <div className="p-4 text-center text-muted-foreground">{t("console.noLogs")}</div>
        ) : (
          <div className="divide-y divide-white/5">
            {entries.map((entry) => (
              <div key={entry.seq} className="flex gap-2 px-2 py-1 hover:bg-white/5">
                <span className="shrink-0 text-white/40">{formatTs(entry.ts)}</span>
                <span
                  className={cn(
                    "shrink-0 rounded px-1 text-[10px] font-medium",
                    LEVEL_BADGE[entry.level],
                  )}
                >
                  {entry.level.toUpperCase()}
                </span>
                <span className="shrink-0 text-cyan-400/70">{entry.source}</span>
                <span className="min-w-0 flex-1 truncate text-white/90" title={entry.message}>
                  <span className="text-purple-400/70">{entry.event}</span> {entry.message}
                </span>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
