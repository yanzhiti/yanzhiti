import { ApplicationMenu, type ApplicationMenuItemConfig } from "electrobun/bun";

import { buildAppMenu } from "./app-menu-config";

/**
 * 主窗口的原生应用菜单：updates.ts 的 broadcastUpdateStatus() 在 dom-ready 和
 * 更新状态变化时都会调用 refreshMenu()，按当前平台重建菜单（darwin 带 Edit
 * 子菜单保住 ⌘C/⌘V 等原生编辑快捷键，其余平台无菜单栏）—— 设计细节与行为
 * 规范见 ./app-menu-config.ts 顶部注释。
 *
 * 测试说明：refreshMenu 这一行 wiring 打的是原生 FFI，bun test 里连
 * "electrobun/bun" 真模块都加载不起来（FFI 崩溃），且 bun 不保证测试文件
 * 执行顺序、mock.module 进程级生效 —— wiring 的行为规范由 app-menu-config
 * 的纯函数用例（menu.test.ts）+ 类型检查共同钉住。
 */
export const refreshMenu = () => {
  ApplicationMenu.setApplicationMenu(
    buildAppMenu(process.platform) as ApplicationMenuItemConfig[],
  );
};

/**
 * 临时摘掉 / 恢复 Edit 菜单的 ⌘C / ⌘V 等加速键（远控指挥端转发用）。
 *
 * macOS 原生菜单 accelerator 优先于 webview keydown：指挥端远控时必须摘掉，
 * 否则 ⌘C / ⌘V 被菜单吃掉、webview 收不到 keydown、按键转发不到被控端。
 * 摘掉的是 accelerator 不是菜单项 —— 菜单栏结构不变，退出远控时恢复。
 */
export const setEditingShortcutsEnabled = (enabled: boolean) => {
  ApplicationMenu.setApplicationMenu(
    buildAppMenu(process.platform, { editingShortcuts: enabled }) as ApplicationMenuItemConfig[],
  );
};
