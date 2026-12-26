/**
 * 品牌图标文件的唯一定位器 —— 全项目只有根目录这一份 `icon.ico`。
 *
 * 消费者：
 *   - windows-identity.ts：窗口图标（WM_SETICON）、AUMID 的 IconUri
 *   - tray.ts：Windows 系统托盘图标
 *
 * 单独成模块（不放在 windows-identity.ts 里）是为了**跨平台安全**：
 * windows-identity.ts 在模块顶层就 `dlopen("shell32.dll")`，macOS / Linux
 * 上 import 它会直接失败；而托盘模块在三端都要加载。
 *
 * ── 路径布局 ────────────────────────────────────────────────────────────
 * dev（跑源码）：import.meta.dir = <studio>/src/bun/  → 上两级是 <studio>/
 * 打包后：主进程被合成 Resources/app/bun/index.js，import.meta.dir =
 *   Resources/app/bun/ → 上一级就是 Resources/app/（config 的
 *   `"icon.ico": "icon.ico"` 把图标复制到这里）。
 */
import { existsSync } from "node:fs";
import { join } from "node:path";

const ICON_FILE = "icon.ico";

/** 返回 icon.ico 的绝对路径；找不到返回 null（调用方决定如何降级）。 */
export function resolveAppIconPath(): string | null {
  const here = import.meta.dir;
  const candidates = [
    // 打包后的真实位置：Resources/app/icon.ico
    join(here, "..", ICON_FILE),
    // 兼容早期 copy 布局 / dev 打包差异
    join(here, "app", ICON_FILE),
    join(here, ICON_FILE),
    // dev：src/bun/ → ../.. = <studio>/
    join(here, "..", "..", ICON_FILE),
    join(here, "..", "..", "..", ICON_FILE),
    join(process.cwd(), ICON_FILE),
  ];
  for (const candidate of candidates) {
    if (existsSync(candidate)) return candidate;
  }
  return null;
}
