/**
 * 实测岛窗在 macOS 上的真实落点（CGWindowList，只读）。
 *
 * 用法（必须用 app 内嵌的 bun 1.4.0，系统 bun 1.3.14 的 FFI 在 CGWindowList
 * 上会 segfault at 0x10，见 island-anchor-spec.md §A5.6）：
 *
 *   APP=build/dev-macos-arm64/YANZHITI-dev.app
 *   "$APP/Contents/MacOS/bun" scripts/measure-island-bounds.ts [pid]
 *
 * 不传 pid 时：从 dev 日志取最新 pid。打印所有「疑似岛窗」尺寸
 * （宽 150~260、高 20~60）的窗口 bounds + owner pid，供视觉落点核对。
 * 判读：y=0 → 贴屏幕物理顶边；y≈30 → 被 AppKit 钳到菜单栏下沿（悬空）。
 */
import { dlopen } from "bun:ffi";
import { readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";

function resolvePid(): number | null {
  const arg = process.argv[2];
  if (arg && Number.isFinite(Number(arg))) return Number(arg);
  try {
    const log = readFileSync(
      join(homedir(), "Library/Application Support/com.xze.yanzhitidesk/dev/logs/app.log"),
      "utf8",
    );
    const m = log.match(/"pid":(\d+)/g);
    const last = m?.[m.length - 1];
    if (last) return Number(last.split(":")[1]);
  } catch {
    // 日志不可读时返回 null，脚本仍会列出全部候选窗口
  }
  return null;
}

const targetPid = resolvePid();

const objcBase = dlopen("/usr/lib/libobjc.A.dylib", {
  objc_getClass: { args: ["ptr"], returns: "ptr" },
  sel_registerName: { args: ["ptr"], returns: "ptr" },
});
const idMsg = dlopen("/usr/lib/libobjc.A.dylib", {
  objc_msgSend: { args: ["ptr", "ptr"], returns: "ptr" },
});
const idArgMsg = dlopen("/usr/lib/libobjc.A.dylib", {
  objc_msgSend: { args: ["ptr", "ptr", "ptr"], returns: "ptr" },
});
const cf = dlopen("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation", {
  CFArrayGetCount: { args: ["ptr"], returns: "i64" },
  CFArrayGetValueAtIndex: { args: ["ptr", "i32"], returns: "ptr" },
  CFGetTypeID: { args: ["ptr"], returns: "i64" },
  CFNumberGetTypeID: { args: [], returns: "i64" },
  CFDictionaryGetTypeID: { args: [], returns: "i64" },
  CFNumberGetValue: { args: ["ptr", "i64", "ptr"], returns: "bool" },
});
const cg = dlopen("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics", {
  CGWindowListCopyWindowInfo: { args: ["u32", "u32"], returns: "ptr" },
  CGRectMakeWithDictionaryRepresentation: { args: ["ptr", "ptr"], returns: "bool" },
});

const cstr = (s: string) => Buffer.from(`${s}\0`, "utf8");
const sel = (s: string) => objcBase.symbols.sel_registerName(cstr(s)) as unknown as number;
const msgId = idMsg.symbols.objc_msgSend as unknown as (id: number, s: number) => number;
const msgIdArg = idArgMsg.symbols.objc_msgSend as unknown as (
  id: number,
  s: number,
  a: number,
) => number;
const asPtr = (n: number) => n as unknown as bigint;
const cnt = (a: number) => Number(cf.symbols.CFArrayGetCount(asPtr(a)));
const at = (a: number, i: number) => cf.symbols.CFArrayGetValueAtIndex(asPtr(a), i) as unknown as number;
const tid = (o: number) => Number(cf.symbols.CFGetTypeID(asPtr(o)));
const TNUM = Number(cf.symbols.CFNumberGetTypeID());
const TDICT = Number(cf.symbols.CFDictionaryGetTypeID());
const numBuf = Buffer.alloc(8);
const rectBuf = Buffer.alloc(32);

const list = cg.symbols.CGWindowListCopyWindowInfo(0, 0) as unknown as number;
if (!list) {
  console.error("CGWindowListCopyWindowInfo returned null");
  process.exit(1);
}
const count = cnt(list);
const SEL_ALL_KEYS = sel("allKeys");
const SEL_OBJECT_FOR_KEY = sel("objectForKey:");

type Win = { pids: number[]; x: number; y: number; w: number; h: number };
const candidates: Win[] = [];
for (let i = 0; i < count; i += 1) {
  const dict = at(list, i);
  if (!dict) continue;
  const keys = msgId(dict, SEL_ALL_KEYS);
  if (!keys) continue;
  const kCount = cnt(keys);
  const numbers: number[] = [];
  let rect: { x: number; y: number; w: number; h: number } | null = null;
  for (let j = 0; j < kCount; j += 1) {
    const key = at(keys, j);
    if (!key) continue;
    const val = msgIdArg(dict, SEL_OBJECT_FOR_KEY, key);
    if (!val) continue;
    const t = tid(val);
    if (t === TNUM) {
      if (cf.symbols.CFNumberGetValue(val, BigInt(4), numBuf)) {
        numbers.push(Number(numBuf.readBigInt64LE(0)));
      }
    } else if (t === TDICT && !rect) {
      if (cg.symbols.CGRectMakeWithDictionaryRepresentation(asPtr(val), rectBuf)) {
        rect = {
          x: rectBuf.readDoubleLE(0),
          y: rectBuf.readDoubleLE(8),
          w: rectBuf.readDoubleLE(16),
          h: rectBuf.readDoubleLE(24),
        };
      }
    }
  }
  if (!rect || rect.w < 150 || rect.w > 260 || rect.h < 20 || rect.h > 60) continue;
  candidates.push({ pids: numbers, x: rect.x, y: rect.y, w: rect.w, h: rect.h });
}

console.log(`targetPid=${targetPid ?? "auto"} totalCGWindows=${count} islandCandidates=${candidates.length}`);
for (const w of candidates) {
  const mine = targetPid != null && w.pids.includes(targetPid);
  console.log(
    `${mine ? ">>> ISLAND" : "    other "} pids=[${w.pids.join(",")}] bounds=(${Math.round(w.x)},${Math.round(w.y)} ${Math.round(w.w)}x${Math.round(w.h)}) y=${Math.round(w.y)}`,
  );
}
const island = targetPid != null ? candidates.find((w) => w.pids.includes(targetPid)) : candidates[0];
if (island) {
  const y = Math.round(island.y);
  const verdict = y <= 2 ? "贴屏幕顶边（y=0，成功）" : y >= 24 && y <= 40 ? "被钳到菜单栏下沿（悬空，未贴边）" : "其他位置";
  console.log(`RESULT island_y=${y} → ${verdict}`);
} else {
  console.log("RESULT island window NOT FOUND（app 可能未运行 / 岛窗未创建）");
}
