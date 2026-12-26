#!/usr/bin/env bun
/**
 * 安装期盖章入口（CLI）—— 让**安装包本身**就产出带正确 AUMID 的快捷方式。
 *
 * 为什么需要它：NSIS 的 `CreateShortcut` 无法写 `System.AppUserModel.ID`，
 * Electrobun 更新器和 dev 实例重建的快捷方式同样不带这个属性。过去只能等
 * 应用启动后由主进程自愈，于是「每次安装/更新 → 先显示 Bun → 重启才变好」
 * 成了周期性复发的固定剧本。现在安装末尾直接跑这个脚本，装完即为正确状态。
 *
 * 用法（两个入口共用同一份字节级实现，杜绝逻辑漂移）：
 *   1. 构建期：`scripts/build-installer.mjs` 用 bun build 把本文件打成
 *      `Resources/stamp-shortcuts.js` 随包分发；
 *   2. 安装期：`windows.nsi` 末尾用随包的 `bin/bun.exe` 执行它；
 *   3. 运行期：主进程 `windows-identity.ts` 直接 import `shortcut-aumid.ts`
 *      （同一个模块，不是复制一份逻辑）。
 *
 * 可传入显式目录（安装器把 $DESKTOP / $SMPROGRAMS 传进来，测试传临时目录）：
 *   bun stamp-shortcuts.ts "C:\\...\\Desktop" "C:\\...\\Programs\\YANZHITI DESK"
 * 不传参时按 `candidateShortcuts()` 的默认目录枚举。
 *
 * 退出码：有错误时 1（安装器只警告不中断，运行期自愈仍会兜底）。
 */
import { APP_AUMID } from "../shared/app-identity";
import { ensureShortcutAumid } from "./shortcut-aumid";

const dirs = process.argv.slice(2).filter(Boolean);
const result = ensureShortcutAumid(APP_AUMID, dirs.length > 0 ? { dirs } : {});
console.log(`[shortcut-identity] ${JSON.stringify({ aumid: APP_AUMID, ...result })}`);
if (result.errors.length > 0) process.exitCode = 1;
