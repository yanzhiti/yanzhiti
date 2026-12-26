/**
 * 清理重复的桌面 / 开始菜单快捷方式。
 *
 * 根因：Electrobun 的原生更新管理器（Resources/uninstall）在每次自动更新后
 * 都会用 version.json 里的 `name`（短名 "YANZHITI"，受 ustar 100 字符路径预算
 * 约束不能加长）重建快捷方式 —— 桌面 `YANZHITI.lnk`、开始菜单根目录散装
 * `YANZHITI.lnk`。
 *
 * 修复策略（NSIS ≥ 0.1.6，三管齐下）：
 * 1. NSIS 桌面快捷方式改用短名 `YANZHITI.lnk` —— 与 Electrobun 更新器同名，
 *    更新后覆盖不重复，桌面永远只有 1 个入口（NSIS 编译期保证，无需运行时清理）。
 * 2. 本模块启动时删除旧版 NSIS（≤ 0.1.5）遗留的完整名桌面快捷方式
 *    `YANZHITI DESK.lnk`（升级用户的历史遗留）。
 * 3. 本模块启动时删除 Electrobun 更新器在开始菜单根目录重建的散装
 *    `YANZHITI.lnk`（NSIS 程序组「YANZHITI DESK」才是标准入口）。
 *
 * 注意：文件名常量必须用 PRODUCT_DISPLAY_NAME（"YANZHITI DESK"，无路径分隔符），
 * 不能用 APP_DISPLAY_NAME（"衍智体/YANZHITI" 含 `/`，拼进 lnk 路径后
 * existsSync 永远 false，旧版 cleanup 因此从未生效）。
 */
import { existsSync, unlinkSync } from "fs";
import { homedir } from "os";
import { join } from "path";
import { PRODUCT_DISPLAY_NAME } from "../shared/publisher";

/** Electrobun app.name（短名，受 tar 路径预算约束）。 */
const SHORT_NAME = "YANZHITI";

/** Windows 开始菜单 Programs 目录（每用户）。 */
function startMenuProgramsDir(): string {
  return join(
    process.env.APPDATA ?? join(homedir(), "AppData", "Roaming"),
    "Microsoft",
    "Windows",
    "Start Menu",
    "Programs",
  );
}

/**
 * 清理重复快捷方式。只在 Windows 执行。
 * 全程静默：任何异常只 warn 不抛，不影响启动。
 */
export function cleanupDuplicateShortcuts(): void {
  if (process.platform !== "win32") return;

  const desktopDir = join(homedir(), "Desktop");
  const programsDir = startMenuProgramsDir();

  // ---- 桌面：删除旧版 NSIS 遗留的完整名快捷方式 ----
  // 新版 NSIS 与 Electrobun 都用短名 YANZHITI.lnk（同名覆盖，永不重复）；
  // 旧版 NSIS 创建的「YANZHITI DESK.lnk」是升级遗留的重复项，删掉。
  const desktopLegacy = join(desktopDir, `${PRODUCT_DISPLAY_NAME}.lnk`);
  if (existsSync(desktopLegacy)) {
    try {
      unlinkSync(desktopLegacy);
      console.log(`[shortcut-cleanup] 已删除桌面旧版遗留快捷方式 ${PRODUCT_DISPLAY_NAME}.lnk`);
    } catch (e) {
      console.warn(`[shortcut-cleanup] 删除桌面 ${PRODUCT_DISPLAY_NAME}.lnk 失败`, e);
    }
  }

  // ---- 开始菜单根目录：删除 Electrobun 更新器重建的散装短名 ----
  // NSIS 在「YANZHITI DESK」程序组里建了标准入口；根目录散装 lnk 是重复项。
  const startMenuCanonical = join(programsDir, PRODUCT_DISPLAY_NAME, `${PRODUCT_DISPLAY_NAME}.lnk`);
  const startMenuDuplicate = join(programsDir, `${SHORT_NAME}.lnk`);
  if (existsSync(startMenuCanonical) && existsSync(startMenuDuplicate)) {
    try {
      unlinkSync(startMenuDuplicate);
      console.log(`[shortcut-cleanup] 已删除开始菜单重复快捷方式 ${SHORT_NAME}.lnk`);
    } catch (e) {
      console.warn(`[shortcut-cleanup] 删除开始菜单 ${SHORT_NAME}.lnk 失败`, e);
    }
  }
}
