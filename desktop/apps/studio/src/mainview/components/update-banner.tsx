import { useState } from "react";
import { DownloadIcon, RefreshCcwIcon, XIcon } from "lucide-react";
import { rpcClient } from "../lib/rpc";
import { useUpdateStore } from "../lib/update-store";
import { useT } from "../stores/ui-lang";

/**
 * 顶部更新通知横幅：
 * - downloading：自动下载进行中，显示进度百分比（首个进度事件到达前为不定态）；
 *   绿色就绪态之前的唯一可见反馈，让用户知道后台正在下载。
 * - update-ready：新版本已下载就绪，搭配「立即更新（需要重启）」和「下次再说」。
 * - applying / error：用户主动操作（点「立即更新」）之后的安装过程与失败，必须可见。
 * 检查阶段（checking）不打扰用户；自动检查的网络失败已在主进程重试并静默处理
 * （连续 3 次失败只记日志、不弹横幅）。
 */
export function UpdateBanner() {
  const t = useT();
  const { status, newVersion, error, progress } = useUpdateStore((s) => s.updateState);
  const dismissedVersion = useUpdateStore((s) => s.dismissedVersion);
  const dismissUpdate = useUpdateStore((s) => s.dismissUpdate);
  // 点击「立即更新」后立即锁定按钮：主进程要先把其他实例收敛退出（最长
  // 20s 轮询）才推进到 applying 状态，这期间按钮不锁定就能被点无数次，
  // 而且没有「点上了没有」的反馈。
  const [restartRequested, setRestartRequested] = useState(false);

  // 只在下载中、需要用户决策（新版本就绪）或用户主动操作的后续（安装中/安装失败）
  // 时出现；checking / no-update 一律静默。
  if (
    status !== "downloading" &&
    status !== "update-ready" &&
    status !== "applying" &&
    status !== "error"
  ) {
    return null;
  }

  // 用户点过「下次再说」：这个版本本轮会话不再提醒（下次启动恢复提示）。
  if (status === "update-ready" && dismissedVersion && dismissedVersion === newVersion) {
    return null;
  }

  let icon: React.ReactNode;
  let message: string;
  let bgClass: string;

  switch (status) {
    case "downloading":
      icon = <DownloadIcon className="size-3.5 shrink-0 animate-pulse" />;
      message =
        typeof progress === "number"
          ? t("updateBanner.downloading", { v: newVersion ?? "", p: String(Math.round(progress)) })
          : t("updateBanner.downloadingIndeterminate", { v: newVersion ?? "" });
      bgClass = "bg-blue-500/10 border-blue-500/30 text-blue-600 dark:text-blue-400";
      break;
    case "update-ready":
      icon = <RefreshCcwIcon className="size-3.5 shrink-0" />;
      message = t("updateBanner.ready", { v: newVersion ?? "" });
      bgClass = "bg-success-emphasis/10 border-success-emphasis/30 text-success-intense dark:text-success-strong";
      break;
    case "applying":
      icon = <RefreshCcwIcon className="size-3.5 shrink-0 animate-spin" />;
      message = t("updateBanner.applying");
      bgClass = "bg-success-emphasis/10 border-success-emphasis/30 text-success-intense dark:text-success-strong";
      break;
    case "error":
      icon = <XIcon className="size-3.5 shrink-0" />;
      message = error || t("updateBanner.checkFailed");
      bgClass = "bg-destructive/10 border-destructive/30 text-destructive";
      break;
    default:
      return null;
  }

  const onRestart = () => {
    setRestartRequested(true);
    // 失败（如多实例收敛失败）要把按钮放出来让用户重试；成功路径
    // 应用很快退出 / 横幅切到 applying，不再回来。
    rpcClient
      .applyUpdate(undefined)
      .then((r) => {
        if (r && r.ok === false) setRestartRequested(false);
      })
      .catch(() => setRestartRequested(false));
  };

  return (
    <div className={`flex items-center gap-2 border-b px-4 py-1.5 text-xs font-medium ${bgClass}`}>
      {icon}
      <span className="flex-1">{message}</span>
      {status === "update-ready" && (
        <div className="flex items-center gap-1">
          <button
            type="button"
            onClick={onRestart}
            disabled={restartRequested}
            className={`rounded px-2 py-0.5 font-semibold transition-colors ${
              restartRequested
                ? "cursor-not-allowed opacity-60"
                : "hover:bg-black/10 dark:hover:bg-white/10"
            }`}
          >
            {restartRequested ? t("updateBanner.applying") : t("updateBanner.restart")}
          </button>
          {!restartRequested && (
            <button
              type="button"
              onClick={() => dismissUpdate(newVersion)}
              className="rounded px-2 py-0.5 opacity-70 transition-colors hover:bg-black/10 hover:opacity-100 dark:hover:bg-white/10"
            >
              {t("updateBanner.later")}
            </button>
          )}
        </div>
      )}
    </div>
  );
}
