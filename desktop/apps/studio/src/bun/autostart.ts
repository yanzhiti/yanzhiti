/**
 * 开机自启（Windows 走 HKCU\...\CurrentVersion\Run）。
 *
 * 只写一个值的理由：其它平台（macOS LaunchAgent / Linux systemd user unit）本仓库
 * 还没有发布流程依赖，先不做半套；`isAutoLaunchSupported()` 让界面把开关显式禁用，
 * 而不是写进一个永远不会生效的设置。
 *
 * 每次启动都会 `applyAutoLaunch()` 对齐一次：应用更新后可执行文件路径会变，
 * 只靠「用户拨开关那一刻」写入的话，升级后自启会指向旧路径。
 */

import { existsSync } from "node:fs";
import { dirname, join } from "node:path";

import { getSetting } from "./db/settings";
import { logEvent } from "./app-log";
import { APP_DISPLAY_NAME } from "../shared/brand";
import { dlopen, FFIType, ptr } from "bun:ffi";

const RUN_KEY = "Software\\Microsoft\\Windows\\CurrentVersion\\Run";
const RUN_KEY_FULL = `HKCU\\${RUN_KEY}`;
const VALUE_NAME = APP_DISPLAY_NAME;

export function isAutoLaunchSupported(): boolean {
  return process.platform === "win32";
}

/**
 * 用 advapi32 直接读写注册表，而不是拉 `reg.exe` 子进程。
 *
 * 关键原因（2026-11-11 实测）：宿主安全沙箱的**程序黑名单**会拦截 reg.exe
 * 的进程创建，且拦截是进程级的 —— 拉起 reg.exe 的主进程会被整体杀死。
 * 而 applyAutoLaunch() 每次启动都会跑，等于每次启动都可能「随机自杀」。
 * 同款手法 windows-identity.ts（RegSetKeyValueW）/ vip.ts（RegGetValueW）已在用。
 */
const advapi32 =
  process.platform === "win32"
    ? dlopen("advapi32.dll", {
        // LSTATUS RegGetValueW(HKEY, LPCWSTR lpSubKey, LPCWSTR lpValue,
        //                      DWORD dwFlags, LPDWORD pdwType, PVOID pvData, LPDWORD pcbData)
        RegGetValueW: {
          args: [
            FFIType.ptr,
            FFIType.ptr,
            FFIType.ptr,
            FFIType.u32,
            FFIType.ptr,
            FFIType.ptr,
            FFIType.ptr,
          ],
          returns: FFIType.i32,
        },
        // LSTATUS RegSetKeyValueW(HKEY, LPCWSTR lpSubKey, LPCWSTR lpValueName,
        //                         DWORD dwType, const void *pvData, DWORD cbData)
        RegSetKeyValueW: {
          args: [FFIType.ptr, FFIType.ptr, FFIType.ptr, FFIType.u32, FFIType.ptr, FFIType.u32],
          returns: FFIType.i32,
        },
        // LSTATUS RegDeleteKeyValueW(HKEY, LPCWSTR lpSubKey, LPCWSTR lpValueName)
        RegDeleteKeyValueW: {
          args: [FFIType.ptr, FFIType.ptr, FFIType.ptr],
          returns: FFIType.i32,
        },
      })
    : null;

const HKEY_CURRENT_USER = 0x80000001;
const RRF_RT_REG_SZ = 0x02;
const REG_SZ = 1;

function wide(s: string): Buffer {
  return Buffer.from(`${s}\0`, "utf16le");
}

/** 读 HKCU\<RUN_KEY> 下 VALUE_NAME 的 REG_SZ 值；没有/失败返回 null。 */
function regReadString(): string | null {
  const adv = advapi32;
  if (!adv) return null;
  try {
    const data = Buffer.alloc(2048);
    const len = Buffer.alloc(4);
    len.writeUInt32LE(data.length);
    const type = Buffer.alloc(4);
    const hr = adv.symbols.RegGetValueW(
      HKEY_CURRENT_USER as never,
      ptr(wide(RUN_KEY)),
      ptr(wide(VALUE_NAME)),
      RRF_RT_REG_SZ,
      ptr(type),
      ptr(data),
      ptr(len),
    );
    if (hr !== 0) return null;
    const bytes = len.readUInt32LE();
    const n = Math.max(0, Math.floor((bytes - 2) / 2)); // 去掉结尾 \0
    return data.toString("utf16le", 0, n * 2).trim();
  } catch {
    return null;
  }
}

/** 写 HKCU\<RUN_KEY> 下 VALUE_NAME 为 REG_SZ command；返回是否成功。 */
function regWriteString(command: string): boolean {
  const adv = advapi32;
  if (!adv) return false;
  const data = wide(command);
  const hr = adv.symbols.RegSetKeyValueW(
    HKEY_CURRENT_USER as never,
    ptr(wide(RUN_KEY)),
    ptr(wide(VALUE_NAME)),
    REG_SZ,
    ptr(data),
    data.length,
  );
  return hr === 0;
}

/** 删除 HKCU\<RUN_KEY> 下 VALUE_NAME；值本来就不存在也算成功。 */
function regDeleteValue(): boolean {
  const adv = advapi32;
  if (!adv) return false;
  const hr = adv.symbols.RegDeleteKeyValueW(
    HKEY_CURRENT_USER as never,
    ptr(wide(RUN_KEY)),
    ptr(wide(VALUE_NAME)),
  );
  return hr === 0 || hr === 2; // 2 = ERROR_FILE_NOT_FOUND（本来就没有）
}

/** 已写入的自启命令；没有该项时为 null。 */
export function readAutoLaunchEntry(): string | null {
  if (!isAutoLaunchSupported()) return null;
  return regReadString();
}

/**
 * 可自启的宿主：Electrobun 的 launcher（与运行时的 bun.exe 同目录）。
 *
 * 不能直接用 `process.execPath`：打包后的主进程是 `bin/bun.exe`（launcher 拉起的
 * 子进程），注册表里写 bun.exe 会绕过 launcher 的更新 / 通道逻辑。开发态从源码
 * `bun run` 时同目录没有 launcher.exe，如实返回 null（界面提示不支持）。
 */
function launcherPath(): string | null {
  const exe = process.execPath;
  if (!exe) return null;
  const launcher = join(dirname(exe), "launcher.exe");
  return existsSync(launcher) ? launcher : null;
}

/**
 * 按设置对齐注册表。返回值用于界面提示（开发态会明确告知「当前方式无法自启」）。
 */
export function applyAutoLaunch(): { ok: boolean; enabled: boolean; error?: string } {
  if (!isAutoLaunchSupported()) return { ok: false, enabled: false, error: "unsupported" };
  const want = getSetting("AUTO_LAUNCH") === "1";

  if (!want) {
    if (readAutoLaunchEntry() != null) {
      const ok = regDeleteValue();
      logEvent({
        level: ok ? "info" : "warn",
        source: "app",
        event: ok ? "app.autolaunch.disabled" : "app.autolaunch.disable_failed",
        message: ok ? "已取消开机自启" : "取消开机自启失败（注册表删除未成功）",
        detail: { key: RUN_KEY_FULL, value: VALUE_NAME },
      });
    }
    return { ok: true, enabled: false };
  }

  const exe = launcherPath();
  if (!exe) {
    logEvent({
      level: "warn",
      source: "app",
      event: "app.autolaunch.unsupported",
      message: "当前运行方式没有可自启的宿主（开发态 bun run）",
      detail: { execPath: process.execPath },
    });
    return { ok: false, enabled: false, error: "当前运行方式无法写入开机自启（请使用打包版）" };
  }

  const command = `"${exe}"`;
  if (readAutoLaunchEntry() === command) return { ok: true, enabled: true };

  const ok = regWriteString(command);
  logEvent({
    level: ok ? "info" : "warn",
    source: "app",
    event: ok ? "app.autolaunch.enabled" : "app.autolaunch.enable_failed",
    message: ok ? "已写入开机自启" : "写入开机自启失败",
    detail: { command },
  });
  return ok ? { ok: true, enabled: true } : { ok: false, enabled: false, error: "注册表写入失败" };
}
