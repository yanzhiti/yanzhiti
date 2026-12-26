import { useEffect, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { CopyIcon, MinusIcon, SquareIcon, XIcon } from "lucide-react";

import { rpcClient } from "@lib/rpc";
import { cn } from "@lib/utils";
import { useT } from "@stores/ui-lang";

/**
 * Windows 原生风格的窗口控制按钮（最小化 / 最大化-还原 / 关闭）。
 *
 * 应用用的是 hiddenInset 无框窗口，Windows 上没有系统标题栏按钮，
 * 这里补上标准的右上角三键：
 *   - 尺寸 / 位置对齐 Windows 11 规范（46×32px，固定像素 —— 窗口部件
 *     不随「界面缩放」的 rem 缩放走）；
 *   - 悬停浅灰、关闭键悬停红色（#c42b1c，Windows 11 官方色）；
 *   - 动作走 RPC 到主进程的 window-controls.ts（最大化不盖任务栏）。
 *
 * 图标状态与真实窗口状态同步：主进程在启动时 / 看门狗纠偏 / Aero Snap 等
 * 路径都会不经按钮改变最大化态，所以挂载时先 windowState() 对齐一次，
 * 之后每 1.5s 轮询兜底 —— 否则"启动即最大化"的窗口按钮却显示最大化图标，
 * 用户第一次点击实际触发的是还原（2026-11-04 报障根因之一）。
 *
 * 固定挂在窗口右上角，MainLayout 里挂载一次即可覆盖全部页面。
 *
 * macOS 不渲染：系统在左上角自带 traffic lights（关闭 / 最小化 / 最大化），
 * 右上角再出现一套自绘按钮属于重复冗余（2026-12-03）。webview 里
 * process.platform 不可用，用 navigator.userAgent 判定（与
 * session-sidebar.tsx / delegate-to-agent.ts 的 Mac 检测惯例一致）。
 * 规范见 window-controls.spec.md。
 */
/**
 * 当前 webview 是否运行在 macOS（含 iPad/iPhone UA 兜底，惯例同 session-sidebar.tsx）。
 */
function isMacWebview(): boolean {
  return /Mac|iPhone|iPad/.test(navigator.userAgent);
}

export function WindowControls() {
  // 平台判定放在渲染时（而非模块加载时），测试可通过替换 userAgent 覆盖两条分支；
  // 提前返回在所有 hooks 之前，macOS 下不启动 windowState 轮询（无谓的 RPC 开销）。
  if (isMacWebview()) return null;
  const t = useT();
  const [maximized, setMaximized] = useState(false);

  useEffect(() => {
    let alive = true;
    const sync = async () => {
      try {
        const res = await rpcClient.windowState();
        if (alive && typeof res?.maximized === "boolean") setMaximized(res.maximized);
      } catch {
        // 主进程忙或 RPC 未就绪：忽略，下一轮轮询再对齐
      }
    };
    void sync();
    const timer = setInterval(sync, 1500);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, []);

  const control = useMutation({
    mutationFn: (action: "minimize" | "toggleMaximize" | "close") =>
      rpcClient.windowControl({ action }),
    onSuccess: (res) => {
      if (typeof res?.maximized === "boolean") setMaximized(res.maximized);
    },
  });

  const btnBase =
    "electrobun-webkit-app-region-no-drag flex h-[32px] w-[46px] shrink-0 items-center justify-center text-foreground/75 transition-colors duration-100 outline-none hover:bg-foreground/10 active:bg-foreground/15";

  return (
    <div className="electrobun-webkit-app-region-no-drag fixed top-0 right-0 z-[60] flex h-[32px] items-start">
      <button
        type="button"
        title={t("window.minimize")}
        aria-label={t("window.minimize")}
        className={btnBase}
        onClick={() => control.mutate("minimize")}
      >
        <MinusIcon className="h-[16px] w-[16px]" strokeWidth={1.5} />
      </button>
      <button
        type="button"
        title={maximized ? t("window.restore") : t("window.maximize")}
        aria-label={maximized ? t("window.restore") : t("window.maximize")}
        className={btnBase}
        onClick={() => control.mutate("toggleMaximize")}
      >
        {maximized ? (
          <CopyIcon className="h-[13px] w-[13px]" strokeWidth={1.5} />
        ) : (
          <SquareIcon className="h-[12px] w-[12px]" strokeWidth={1.5} />
        )}
      </button>
      <button
        type="button"
        title={t("window.close")}
        aria-label={t("window.close")}
        className={cn(btnBase, "hover:bg-[#c42b1c] hover:text-white active:bg-[#c42b1c]/90")}
        onClick={() => control.mutate("close")}
      >
        <XIcon className="h-[16px] w-[16px]" strokeWidth={1.5} />
      </button>
    </div>
  );
}
