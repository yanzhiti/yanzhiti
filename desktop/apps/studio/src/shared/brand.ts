/**
 * 产品显示名：窗口标题、应用菜单、UI 顶栏、关于页、日志里统一用它。
 *
 * 为什么与 `electrobun.config.ts` 的 `app.name`（bundle 目录名）分开：
 * Electrobun 的自解包器是 Zig 的 std.tar，ustar 的条目名字段只有 100 字节，
 * 超长会退化成 GNU long-name（typeflag 'L'），它读不了并会中断整个安装。
 * 打包载荷里最长的路径来自 canvas 的平台原生包：
 *
 *   <app.name>-canary/Resources/app/node_modules/@napi-rs/canvas-win32-x64-msvc/skia.win32-x64-msvc.node
 *
 * 固定后缀已占 90 个字符（"-canary/Resources/app/" + node_modules 那段 + 文件名），
 * 于是 `app.name` 只剩 10 个字符的预算 —— "YANZHITI DESK"（13）会算到 103，
 * Windows/Linux 打包时 `assertPathsFitTar` 直接抛错。
 *
 * 显示名不参与任何文件路径，所以这里保留完整品牌名；bundle 目录名在
 * `electrobun.config.ts` 里用短名 "YANZHITI"。用户可见的地方一律读本常量。
 */
export const APP_DISPLAY_NAME = "衍智体/YANZHITI";

/** 出品方 / 公司：版权行、关于页、包元数据统一用它。 */
export const COMPANY_NAME = "XINGZIER";

/** 作者 / 维护者。 */
export const AUTHOR_NAME = "LML";

/**
 * 版权行（关于页等处显示）。
 *
 * 年份写死而不是 `new Date().getFullYear()`：版权年份是**首次发布**年份，
 * 不是当前年份 —— 用动态年份会让同一份代码在不同时间跑出不同字符串，
 * 也会让 i18n / 快照类测试每年元旦无故失败。
 */
export const COPYRIGHT_LINE = `© 2026 ${COMPANY_NAME} · ${AUTHOR_NAME}`;
