import { Tray, Utils, type MenuItemConfig } from "electrobun/bun";
import type { BrowserWindow } from "electrobun/bun";
import { resolveAppIconPath } from "./app-icon";
import { logEvent } from "./app-log";
import { getSetting, onAccountSettingsRebind, updateSettings } from "./db/settings";
import { applyIslandSettings } from "./island-window";
import { islandSupportedOn } from "../shared/island-platform";
import { markAppQuitting, markQuitRequested } from "./window";

let tray: Tray | null = null;

/** macOS / Linux 用 PNG（NSImage / AppIndicator 都支持）。 */
const TRAY_IMAGE_PNG = "views://mainview/assets/yanzhiti-desk-logo.png";

/**
 * Windows 的托盘图标**必须给 .ico**，不能给 PNG。
 *
 * ── 根因（2026-11-12 本机取证）──────────────────────────────────────────
 * Electrobun 的 native 层（libNativeWrapper.dll）在 Windows 上用
 * `LoadImageW(..., IMAGE_ICON, ..., LR_LOADFROMFILE)` 从文件造 HICON，再喂给
 * `Shell_NotifyIconW`。**LoadImageW 不解码 PNG**：传 PNG 时它返回 NULL，
 * native 只往 app.log 打两行就静默降级：
 *
 *   Failed to load icon from: ...\yanzhiti-desk-logo.png
 *   Using default application icon
 *
 * 于是托盘显示的是 Windows 通用「灰白小窗口」图标（不是 Bun 吉祥物，
 * 也不是品牌图标），而且不报错、不影响菜单，极难察觉。
 * 注意 `views://` 解析本身没问题 —— 日志里已经是完整的绝对路径了，
 * 失败的纯粹是文件格式。
 *
 * 换成本项目唯一的 `icon.ico`（含 16/32/48/64/128/256 六档，托盘取小档）
 * 后，日志不再出现降级、截图确认品牌图标。用**绝对路径**而不是再复制一份
 * 到 views 目录，是为了保持图标只有一份事实来源（见 ./app-icon.ts）。
 * 一致性由 scripts/verify-brand-identity.ts 的门禁在提交前锁死。
 */
function trayImage(): string {
  if (process.platform !== "win32") return TRAY_IMAGE_PNG;
  const ico = resolveAppIconPath();
  if (ico) return ico;
  // 只在打包布局被改坏时才会走到这里；留日志便于排障，绝不阻断启动。
  console.warn("[tray] 找不到 icon.ico，Windows 托盘图标可能显示为默认图标");
  return TRAY_IMAGE_PNG;
}

/** 菜单按当前设置生成：岛的总开关状态要在托盘里一眼可见。 */
function buildMenu(): MenuItemConfig[] {
  const islandOn = getSetting("ISLAND_ENABLED") === "1";
  const islandItem: MenuItemConfig[] = islandSupportedOn(process.platform)
    ? [
        {
          type: "normal",
          label: `灵动岛：${islandOn ? "开" : "关"}`,
          action: "island-toggle",
          checked: islandOn,
        },
      ]
    : [];
  return [
    { type: "normal", label: "显示窗口", action: "show" },
    ...islandItem,
    { type: "separator" },
    { type: "normal", label: "退出", action: "quit" },
  ];
}

/** 设置页改动岛开关后，托盘菜单的勾选状态要跟着变。 */
export function refreshTrayMenu(): void {
  if (!tray) return;
  try {
    tray.setMenu(buildMenu());
  } catch {
    // 托盘可能已销毁
  }
}

// 账号库切换会改 ISLAND_ENABLED；托盘勾选态是 account 作用域设置的运行时视图，
// 统一订阅重评，不靠设置页 / 托盘点击路径手动同步。
onAccountSettingsRebind(() => refreshTrayMenu());

/**
 * 系统托盘（FUT-01）：提供快速显示窗口 + 灵动岛开关 + 退出的入口。
 *
 * 主窗口的「关闭」现在是隐藏到托盘（灵动岛可继续常驻），托盘里的「退出」才是
 * 真正的退出：先置退出标记，再走 before-quit 的完整清理链。
 */
export function createTray(mainWindow: BrowserWindow): void {
  try {
    tray = new Tray({
      image: trayImage(),
      title: "衍智",
    });

    refreshTrayMenu();

    // 托盘图标的点击与菜单项点击都从 `tray-clicked` 进来（`tray-menu-clicked`
    // 这个事件名在 Electrobun 里不存在，之前监听它导致菜单点了没反应）。
    // 空 action = 点了图标本身，默认行为是显示主窗口。
    tray.on("tray-clicked", (e: unknown) => {
      const action = (e as { data?: { action?: string } })?.data?.action;
      if (action === "show" || action == null || action === "") {
        try {
          mainWindow.show();
        } catch {
          // 窗口可能已销毁
        }
        return;
      }
      if (action === "island-toggle") {
        // 菜单已隐藏时仍可能收到旧菜单的点击：macOS 上直接吞掉，绝不建岛。
        if (!islandSupportedOn(process.platform)) return;
        const next = getSetting("ISLAND_ENABLED") === "1" ? "0" : "1";
        updateSettings({ ISLAND_ENABLED: next });
        applyIslandSettings();
        refreshTrayMenu();
        logEvent({
          level: "info",
          source: "app",
          event: "tray.island_toggle",
          message: next === "1" ? "托盘打开灵动岛" : "托盘关闭灵动岛",
        });
        return;
      }
      if (action === "quit") {
        markQuitRequested("tray");
        markAppQuitting();
        Utils.quit();
      }
    });

    logEvent({
      level: "info",
      source: "app",
      event: "tray.created",
      message: "系统托盘已创建",
    });
  } catch (e) {
    logEvent({
      level: "warn",
      source: "app",
      event: "tray.create_failed",
      message: `系统托盘创建失败：${e instanceof Error ? e.message : String(e)}`,
    });
  }
}

export function destroyTray(): void {
  if (tray) {
    try {
      tray.remove();
    } catch {
      // ignore
    }
    tray = null;
  }
}
