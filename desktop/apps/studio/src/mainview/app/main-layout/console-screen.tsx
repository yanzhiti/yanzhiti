import { useState } from "react";
import { ScrollTextIcon, TerminalSquareIcon } from "lucide-react";

import {
  ServedModelsPanel,
  ServedModelLogs,
  StopAllServedButton,
} from "@components/served-models-panel";
import { useServedStore } from "@stores/served";
import { useT } from "@stores/ui-lang";
import { AppLogViewer } from "./app-log-viewer";
import { cn } from "@/mainview/lib/utils";

/**
 * 控制台：**已启动模型**的总览与操作台 + 统一应用日志查看器。
 *
 * 两个 tab：
 * - 服务器日志：模型列表 + 每个实例的实时 stdout/stderr（推理服务器进程级）。
 * - 应用日志：`<dataDir>/logs/app.log` 的结构化事件（各子系统失败 / 关键事件），
 *   支持 level / source / 搜索 / 条数筛选 —— 排查「某个功能不好使」先看这里。
 */
export function ConsoleScreen() {
  const t = useT();
  const models = useServedStore((s) => s.models);
  const running = models.filter((m) => m.status === "running").length;
  const [tab, setTab] = useState<"server" | "app">("server");

  return (
    <div className="mx-auto flex h-full w-full max-w-5xl min-h-0 flex-col gap-4 px-6 py-6">
      <div className="flex flex-wrap items-center gap-2">
        <span className="flex size-6 items-center justify-center rounded-md bg-primary/10 text-primary">
          <TerminalSquareIcon className="size-4" />
        </span>
        <h2 className="text-lg font-semibold tracking-tight">{t("settings.console.title")}</h2>
        <span className="rounded-full bg-muted px-2 py-0.5 text-[10px] font-medium text-muted-foreground tabular-nums">
          {t("console.runningCount", { n: String(running) })}
        </span>
        <span className="text-[11px] text-muted-foreground/70">{t("console.subtitle")}</span>
        <div className="flex-1" />
        {tab === "server" && <StopAllServedButton />}
      </div>

      {/* Tab 切换 */}
      <div className="flex items-center gap-1">
        <button
          type="button"
          onClick={() => setTab("server")}
          className={cn(
            "flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors",
            tab === "server"
              ? "bg-primary/10 text-primary"
              : "text-muted-foreground hover:bg-muted",
          )}
        >
          <TerminalSquareIcon className="size-3.5" />
          {t("console.serverLogs")}
        </button>
        <button
          type="button"
          onClick={() => setTab("app")}
          className={cn(
            "flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition-colors",
            tab === "app" ? "bg-primary/10 text-primary" : "text-muted-foreground hover:bg-muted",
          )}
        >
          <ScrollTextIcon className="size-3.5" />
          {t("console.appLogs")}
        </button>
      </div>

      {tab === "server" ? (
        <>
          {/* 模型列表可滚动（多开时不会把日志挤没），日志区吃剩余高度 */}
          <div className="max-h-[40%] min-h-0 shrink-0 overflow-y-auto pr-1">
            <ServedModelsPanel />
          </div>
          <ServedModelLogs />
        </>
      ) : (
        <AppLogViewer />
      )}
    </div>
  );
}
