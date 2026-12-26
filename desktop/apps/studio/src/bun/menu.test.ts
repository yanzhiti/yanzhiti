import { describe, expect, test } from "bun:test";

import { buildAppMenu } from "./app-menu-config";

// ---------------------------------------------------------------------------
// 行为规范：主窗口原生应用菜单（纯配置，见 ./app-menu-config.ts 顶部注释）。
//
// 目标是「主窗口不显示原生菜单栏」，但在 macOS 上不能清成空数组——
//   WKWebView 的 ⌘C / ⌘V / ⌘X / ⌘Z / ⌘A 是靠**原生 Edit 菜单项**（NSResponder
//   selector）触发的，不是前端 keydown；菜单被清空后，用户在会话里选中文字按
//   ⌘C 复制不了、输入框按 ⌘V 粘贴不了（2026-12-07 实测回归）。
// 规范：
//   1. darwin：标准双项菜单 —— 第一项是应用菜单（about/quit，macOS 把
//      mainMenu 首项显示为应用菜单），第二项是带标准编辑角色的 Edit 菜单
//      （undo/redo/cut/copy/paste/selectAll），每个角色显式携带
//      CommandOrControl 加速键（实测 accelerator 支持 commandorctrl 等写法，
//      缺省时菜单项没有键位、快捷键失效）；
//   2. win32 / linux：空数组（真正隐藏菜单栏）；
//   3. refreshMenu（menu.ts）按当前平台把 buildAppMenu 结果交给
//      ApplicationMenu.setApplicationMenu —— 该 wiring 打原生 FFI，bun test
//      里无法加载真模块，且 bun 不保证测试文件顺序、mock 泄漏不可撤，故由
//      类型检查钉住（见 menu.ts 顶部说明）。
//
// 本文件只 import 纯配置模块，不 mock 任何模块 —— 与其他测试文件零耦合，
// 任何执行顺序都稳定。
// ---------------------------------------------------------------------------

/** 从构建出的菜单里找含指定 role 的菜单项。 */
function findRoleItem(menu: unknown[], role: string): Record<string, unknown> | null {
  const stack = [...menu];
  while (stack.length > 0) {
    const item = stack.pop() as { role?: string; submenu?: unknown[] } | undefined;
    if (!item || typeof item !== "object") continue;
    if (item.role === role) return item as Record<string, unknown>;
    if (Array.isArray(item.submenu)) stack.push(...item.submenu);
  }
  return null;
}

describe("buildAppMenu", () => {
  test("darwin：标准双项 —— 应用菜单(about/quit) + Edit 菜单", () => {
    const menu = buildAppMenu("darwin");
    expect(menu.length).toBe(2);
    const appItem = menu[0] as { label?: string; submenu?: unknown[] };
    expect(appItem.label).toBe("应用");
    expect(findRoleItem([appItem], "about")).not.toBeNull();
    expect(findRoleItem([appItem], "quit")).not.toBeNull();
    // 第二项必须是 Edit 菜单（macOS 会自动本地化标准角色文案）
    const editItem = menu[1] as { label?: string; submenu?: unknown[] };
    expect(editItem.label).toBe("编辑");
    for (const role of ["undo", "redo", "cut", "copy", "paste", "selectAll"]) {
      expect(findRoleItem([editItem], role), `缺少 role: ${role}`).not.toBeNull();
    }
  });

  test("darwin：copy / paste 等角色显式带 CommandOrControl 加速键", () => {
    const menu = buildAppMenu("darwin");
    expect(findRoleItem(menu, "copy")?.accelerator).toBe("CommandOrControl+C");
    expect(findRoleItem(menu, "paste")?.accelerator).toBe("CommandOrControl+V");
    expect(findRoleItem(menu, "cut")?.accelerator).toBe("CommandOrControl+X");
    expect(findRoleItem(menu, "selectAll")?.accelerator).toBe("CommandOrControl+A");
    expect(findRoleItem(menu, "undo")?.accelerator).toBe("CommandOrControl+Z");
    expect(findRoleItem(menu, "redo")?.accelerator).toBe("Shift+CommandOrControl+Z");
  });

  test("win32 / linux：空数组（无菜单栏目标不变）", () => {
    expect(buildAppMenu("win32")).toEqual([]);
    expect(buildAppMenu("linux")).toEqual([]);
  });

  // ---------------------------------------------------------------------------
  // 远控豁免：指挥端屏幕（command-screen）要把 ⌘C / ⌘V 等按键**转发给被控端**。
  // macOS 原生菜单 accelerator 优先于 webview keydown —— 加速键在位时，按键被
  // 菜单吃掉，webview 收不到 keydown，转发就断了。进入远控时必须临时摘掉
  // Edit 菜单的加速键（菜单项本身保留：不加速键 ≠ 不响应点击），退出后恢复。
  // ---------------------------------------------------------------------------
  test("editingShortcuts:false：Edit 菜单角色保留、加速键全部摘除", () => {
    const menu = buildAppMenu("darwin", { editingShortcuts: false });
    expect(menu.length).toBe(2);
    // 菜单项还在（结构不变）
    for (const role of ["undo", "redo", "cut", "copy", "paste", "selectAll"]) {
      expect(findRoleItem(menu, role), `缺少 role: ${role}`).not.toBeNull();
    }
    // 加速键全空：按键不再被原生菜单拦截，keydown 能进 webview 供转发。
    for (const role of ["undo", "redo", "cut", "copy", "paste", "selectAll"]) {
      expect(findRoleItem(menu, role)?.accelerator, `role ${role} 仍带加速键`).toBeUndefined();
    }
  });

  test("editingShortcuts 缺省为 true：加速键在位（现有行为不回归）", () => {
    const menu = buildAppMenu("darwin", { editingShortcuts: true });
    expect(findRoleItem(menu, "copy")?.accelerator).toBe("CommandOrControl+C");
  });
});
