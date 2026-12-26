/**
 * 窗口 ex-style 外部修补 worker（B34）——由主进程在检测到样式漂移时以
 * `bun window-style-worker.ts <hwnd> <mode>` 独立进程方式 spawn。
 *
 * 为什么必须用独立进程：B30d/B34 实测，在主应用进程内经 bun:ffi 直调
 * user32!SetWindowLongPtrW 修改 ex-style 被系统拒绝（err=87，读写正常、
 * 独立进程与跨进程写入均成功、user32 代码页未被 hook、同进程跨线程写入
 * 也成功）——失败被收窄到「Electrobun 运行时进程内」这一种情形，根因在
 * 框架内部，无法在应用内修复。外部进程写入完全有效，且样式落定后框架
 * 不会改写（B34 实测 10 分钟+ 无漂移），所以「漂移时 spawn worker」是
 * 唯一被证实的修复路径。
 *
 * mode:
 * - island：清 APPWINDOW + LAYERED（B28：layered 通道的 alpha 快照会让
 *   resize 后的点击整体穿透），挂 TOOLWINDOW + NOACTIVATE。
 * - pet：清 APPWINDOW，挂 TOOLWINDOW + NOACTIVATE，**保留 LAYERED**
 *   （B28：宠物窗的抠图精灵依赖 per-pixel alpha 与桌面混合）。
 *
 * 成功判据（与 island-native 的健康检查同一套）：TOOLWINDOW 与 NOACTIVATE
 * 在位、APPWINDOW 不在位。退出码 0 = 已生效；1 = 写入或校验失败。
 */

import { dlopen, FFIType, type Pointer } from "bun:ffi";

const GWL_EXSTYLE = -20;
const WS_EX_TOOLWINDOW = 0x00000080;
const WS_EX_APPWINDOW = 0x00040000;
const WS_EX_LAYERED = 0x00080000;
const WS_EX_NOACTIVATE = 0x08000000;

const [hwndArg, modeArg] = process.argv.slice(2);
const hwndValue = hwndArg ? Number(BigInt(hwndArg)) : NaN;
const mode = modeArg === "pet" ? "pet" : "island";

function fail(reason: string, detail: Record<string, unknown> = {}): never {
  console.log(JSON.stringify({ ok: false, reason, ...detail }));
  process.exit(1);
}

if (!Number.isFinite(hwndValue) || hwndValue <= 0) fail("bad_hwnd", { hwndArg });

const user32 = dlopen("user32.dll", {
  GetWindowLongPtrW: { args: [FFIType.ptr, FFIType.i32], returns: FFIType.i64 },
  SetWindowLongPtrW: { args: [FFIType.ptr, FFIType.i32, FFIType.i64], returns: FFIType.i64 },
  SetWindowLongW: { args: [FFIType.ptr, FFIType.i32, FFIType.i32], returns: FFIType.i32 },
});

const h = hwndValue as unknown as Pointer;
const cur = Number(user32.symbols.GetWindowLongPtrW(h, GWL_EXSTYLE));
if (cur === 0) fail("read_failed", { hwnd: hwndArg });

// 目标样式：TOOLWINDOW + NOACTIVATE 在位、APPWINDOW 不在位；island 模式
// 额外清 LAYERED（pet 必须保留）。TOPMOST 等其余位一律原样保留。
const clearMask = mode === "island" ? WS_EX_APPWINDOW | WS_EX_LAYERED : WS_EX_APPWINDOW;
const target = (cur & ~clearMask) | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE;
if (target === cur) {
  // 已经健康：直接按校验结果退出（幂等，重复 spawn 无副作用）。
  console.log(JSON.stringify({ ok: true, reason: "already", ex: cur.toString(16) }));
  process.exit(0);
}

let wrote = Number(user32.symbols.SetWindowLongPtrW(h, GWL_EXSTYLE, BigInt(target)));
if (wrote === 0) {
  // Ptr 变体失败退回 W 变体（与 island-native.patchExStyle 同款回落）。
  wrote = Number(user32.symbols.SetWindowLongW(h, GWL_EXSTYLE, target));
}
if (wrote === 0)
  fail("write_failed", { hwnd: hwndArg, cur: cur.toString(16), target: target.toString(16) });

const now = Number(user32.symbols.GetWindowLongPtrW(h, GWL_EXSTYLE));
const healthy =
  (now & WS_EX_TOOLWINDOW) !== 0 && (now & WS_EX_NOACTIVATE) !== 0 && (now & WS_EX_APPWINDOW) === 0;
if (!healthy) fail("verify_failed", { target: target.toString(16), now: now.toString(16) });

console.log(JSON.stringify({ ok: true, ex: now.toString(16), prev: cur.toString(16) }));
process.exit(0);
