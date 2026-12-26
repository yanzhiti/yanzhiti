/**
 * 窗口几何取证脚本：枚举指定顶层窗口的子窗口层级，打印每个子窗口的
 * 类名 / 屏幕矩形 / 客户区，用于定位"窗口帧已最大化但 WebView2 内容
 * 没铺满"一类问题时，内容子窗口与窗口客户区的真实边界关系。
 *
 * 用法（在 apps/studio 下）：
 *   bun scripts/probe-webview-bounds.ts ["窗口标题"]
 *   bun scripts/probe-webview-bounds.ts "衍智体/YANZHITI" resize <w> <h> [x] [y]
 * resize 模式用 SetWindowPos 从外部改窗口尺寸（绕开 setFrame 路径），
 * 用于区分"ElectroBun setFrame 路径"与"系统真实 resize"两类内容同步行为。
 */
import { dlopen, ptr } from "bun:ffi";

const TITLE = process.argv[2] ?? "衍智体/YANZHITI";

type User32 = {
  symbols: {
    FindWindowW: (cls: null, title: Pointer) => Pointer;
    EnumChildWindows: (hwnd: Pointer, cb: Pointer, param: Pointer) => number;
    GetClassNameW: (hwnd: Pointer, buf: Pointer, max: number) => number;
    GetWindowRect: (hwnd: Pointer, rect: Pointer) => number;
    GetClientRect: (hwnd: Pointer, rect: Pointer) => number;
    IsWindowVisible: (hwnd: Pointer) => number;
    GetWindowLongW: (hwnd: Pointer, idx: number) => number;
    SetWindowPos: (
      hwnd: Pointer,
      after: null,
      x: number,
      y: number,
      w: number,
      h: number,
      flags: number,
    ) => number;
  };
};
type Pointer = any; // FFI 句柄（HWND/HDC/HBITMAP）：诊断脚本宽松承载，ptr() 只接收具体缓冲

const user32 = dlopen("user32.dll", {
  FindWindowW: { args: ["ptr", "ptr"], returns: "ptr" },
  EnumChildWindows: { args: ["ptr", "ptr", "ptr"], returns: "i32" },
  GetClassNameW: { args: ["ptr", "ptr", "i32"], returns: "i32" },
  GetWindowRect: { args: ["ptr", "ptr"], returns: "i32" },
  GetClientRect: { args: ["ptr", "ptr"], returns: "i32" },
  IsWindowVisible: { args: ["ptr"], returns: "i32" },
  GetWindowLongW: { args: ["ptr", "i32"], returns: "i32" },
  SetWindowPos: { args: ["ptr", "ptr", "i32", "i32", "i32", "i32", "u32"], returns: "i32" },
}) as unknown as User32;

function utf16(s: string): ArrayBuffer {
  const out = new ArrayBuffer(s.length * 2 + 2);
  const view = new Uint16Array(out);
  for (let i = 0; i < s.length; i++) view[i] = s.charCodeAt(i);
  return out;
}

function readUtf16(buf: ArrayBuffer, len: number): string {
  const view = new Uint16Array(buf, 0, len);
  return Array.from(view)
    .map((c) => String.fromCharCode(c))
    .join("");
}

function rectOf(fn: (h: Pointer, r: Pointer) => number, hwnd: Pointer) {
  const r = new Int32Array(4);
  if (!fn(hwnd, ptr(r))) return null;
  return { x: r[0]!, y: r[1]!, w: r[2]! - r[0]!, h: r[3]! - r[1]! };
}

const topHwnd = user32.symbols.FindWindowW(null, ptr(utf16(TITLE)));
if (!topHwnd) {
  console.log(JSON.stringify({ error: "top window not found", title: TITLE }));
  process.exit(1);
}

// resize 模式：外部 SetWindowPos 改窗口尺寸（绕开 setFrame 路径），用于复现内容层不同步
const mode = process.argv[3] ?? "";
if (mode === "resize") {
  const w = parseInt(process.argv[4] ?? "900", 10);
  const h = parseInt(process.argv[5] ?? "700", 10);
  const x = parseInt(process.argv[6] ?? "200", 10);
  const y = parseInt(process.argv[7] ?? "200", 10);
  const SWP_NOZORDER = 0x0004,
    SWP_NOACTIVATE = 0x0010;
  const ok = user32.symbols.SetWindowPos(topHwnd, null, x, y, w, h, SWP_NOZORDER | SWP_NOACTIVATE);
  console.log(JSON.stringify({ mode: "resize", ok: ok !== 0, frame: { x, y, w, h } }));
  process.exit(0);
}

const GWL_STYLE = -16;

const winRect = rectOf(user32.symbols.GetWindowRect, topHwnd);
const cliRect = rectOf(user32.symbols.GetClientRect, topHwnd);
const style = user32.symbols.GetWindowLongW(topHwnd, GWL_STYLE);
console.log(
  "TOP",
  JSON.stringify({ hwnd: String(topHwnd), winRect, cliRect, styleHex: (style >>> 0).toString(16) }),
);

const { JSCallback } = await import("bun:ffi");
const children: Pointer[] = [];
const cb = new JSCallback(
  (child: Pointer, _l: Pointer) => {
    children.push(child);
    return 1;
  },
  { args: ["ptr", "ptr"], returns: "i32" },
);
user32.symbols.EnumChildWindows(topHwnd, cb.ptr, ptr(new Int32Array(1)));

for (const hwnd of children) {
  const nameBuf = new ArrayBuffer(512);
  const n = user32.symbols.GetClassNameW(hwnd, ptr(nameBuf), 256);
  const cls = n > 0 ? readUtf16(nameBuf, n) : "?";
  const wr = rectOf(user32.symbols.GetWindowRect, hwnd);
  const cr = rectOf(user32.symbols.GetClientRect, hwnd);
  const vis = user32.symbols.IsWindowVisible(hwnd);
  const st = user32.symbols.GetWindowLongW(hwnd, GWL_STYLE);
  console.log(
    "CHILD",
    JSON.stringify({
      hwnd: String(hwnd),
      cls,
      vis: vis !== 0,
      winRect: wr,
      clientSize: cr,
      styleHex: (st >>> 0).toString(16),
    }),
  );
}
