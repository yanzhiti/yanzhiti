import { useT } from "@stores/ui-lang";
import { cn } from "@/mainview/lib/utils";
import { formatBytes } from "@lib/download-view";
import { useEngineDownload } from "@stores/engine-download";
import type { EngineDownloadId } from "../../bun/engine-progress";

/**
 * 引擎下载进度条（llama.cpp / whisper.cpp / audio.cpp 共用）。
 *
 * 下载期间在安装按钮旁显示一行「下载中 42% · 120 MB / 280 MB · 3.2 MB/s」；
 * 不在下载时渲染 null，调用方不用自己判断状态。总大小未知（镜像不给
 * Content-Length）时显示已下字节 + 不定态条纹。
 */
export function EngineDownloadBar({ id, className }: { id: EngineDownloadId; className?: string }) {
  const download = useEngineDownload(id);
  const t = useT();
  if (!download) return null;

  const percent = download.percent != null ? Math.floor(download.percent) : null;
  const indeterminate = percent == null;
  return (
    <div className={cn("flex w-full min-w-0 flex-col gap-1", className)}>
      <div className="flex min-w-0 items-center justify-between gap-2 text-[10px] text-muted-foreground">
        <span className="min-w-0 truncate">
          {indeterminate
            ? t("engine.downloadingIndeterminate")
            : t("engine.downloadProgress", { p: String(percent) })}
        </span>
        <span className="shrink-0 font-mono tabular-nums">
          {download.total != null && download.total > 0
            ? `${formatBytes(download.received)} / ${formatBytes(download.total)}`
            : formatBytes(download.received)}
          {download.speed > 0 ? ` · ${formatBytes(download.speed)}/s` : ""}
        </span>
      </div>
      <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
        <div
          className={cn(
            "h-full rounded-full bg-primary transition-[width] duration-200",
            indeterminate && "w-1/3 animate-pulse",
          )}
          style={indeterminate ? undefined : { width: `${percent}%` }}
        />
      </div>
    </div>
  );
}
