/**
 * 灵动岛的平台门禁（主进程 / webview 共用）。
 *
 * macOS 上岛窗的层级与光标采样链路跟系统 Dock / 全屏语义冲突，产品上直接隐藏：
 * 不启动岛窗、不显示设置入口、不显示托盘开关。其它平台保持原行为。
 *
 * 未知平台默认支持，避免将来新增平台时被这个门禁误伤。
 */
export function islandSupportedOn(platform: string | undefined | null): boolean {
  return platform !== "darwin";
}
