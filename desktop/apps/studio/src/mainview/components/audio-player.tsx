import { useEffect, useRef, useState } from "react";
import { useT } from "@stores/ui-lang";
import { cn } from "@/mainview/lib/utils";

/**
 * 音频播放器：加载失败（文件已删除/不存在/无法解码）时给出提示，
 * 避免显示一个点了没反应的死播放器。
 */
export function AudioPlayer({ url, className }: { url: string; className?: string }) {
  const t = useT();
  const [failed, setFailed] = useState(false);
  const lastUrl = useRef(url);
  // url 变化时重置 failed（放进 effect，避免渲染期 setState 的反模式与并发渲染告警）；
  // 同一 url 重渲染时不重置，保留用户触发的失败状态。
  useEffect(() => {
    if (url !== lastUrl.current) {
      lastUrl.current = url;
      setFailed(false);
    }
  }, [url]);

  if (failed) {
    return (
      <div
        className={cn(
          "flex h-7 items-center overflow-hidden rounded-md bg-destructive/5 px-2 text-[10px] text-destructive",
          className,
        )}
      >
        <span className="truncate">{t("voice.records.missing")}</span>
      </div>
    );
  }

  return (
    <audio
      controls
      src={url}
      preload="metadata"
      onError={() => setFailed(true)}
      className={cn("h-8 w-full", className)}
    />
  );
}
