/**
 * 窗口截屏取证脚本：GDI 抓取指定窗口（PrintWindow，可拍到被遮挡窗口）或
 * 全屏（BitBlt）的位图，存为 BMP。配合 probe-webview-bounds.ts 定位
 * "窗口帧与内容尺寸不一致"一类渲染问题。
 *
 * 用法（在 apps/studio 下）：
 *   bun scripts/probe-capture.ts ["窗口标题"] [out.bmp]   # 标题传 "-" 抓全屏
 *
 * 实现 note：GetDIBits 在 bun 1.4.x FFI 下返回 0（原因未查明），改用
 * GetBitmapBits（DDB 32bpp、行序自上而下），写成 BI_RGB | 负高的标准 BMP。
 */
import { dlopen, ptr } from "bun:ffi";
import { writeFileSync } from "fs";

const TITLE = process.argv[2] && process.argv[2] !== "-" ? process.argv[2] : null;
const OUT = process.argv[3] ?? "probe-capture.bmp";

type Pointer = any; // FFI 句柄（HWND/HDC/HBITMAP）：诊断脚本宽松承载，ptr() 只接收具体缓冲
type User32 = {
  symbols: {
    FindWindowW: (cls: null, title: Pointer) => Pointer;
    GetWindowRect: (hwnd: Pointer, rect: Pointer) => number;
    GetDC: (hwnd: null) => Pointer;
    ReleaseDC: (hwnd: null, dc: Pointer) => number;
    PrintWindow: (hwnd: Pointer, dc: Pointer, flags: number) => number;
  };
};
type Gdi32 = {
  symbols: {
    CreateCompatibleDC: (dc: Pointer) => Pointer;
    CreateCompatibleBitmap: (dc: Pointer, w: number, h: number) => Pointer;
    SelectObject: (dc: Pointer, obj: Pointer) => Pointer;
    BitBlt: (
      dst: Pointer,
      dx: number,
      dy: number,
      w: number,
      h: number,
      src: Pointer,
      sx: number,
      sy: number,
      rop: number,
    ) => number;
    GetBitmapBits: (bmp: Pointer, bytes: number, bits: Pointer) => number;
    DeleteObject: (obj: Pointer) => number;
    DeleteDC: (dc: Pointer) => number;
  };
};

const user32 = dlopen("user32.dll", {
  FindWindowW: { args: ["ptr", "ptr"], returns: "ptr" },
  GetWindowRect: { args: ["ptr", "ptr"], returns: "i32" },
  GetDC: { args: ["ptr"], returns: "ptr" },
  ReleaseDC: { args: ["ptr", "ptr"], returns: "i32" },
  PrintWindow: { args: ["ptr", "ptr", "u32"], returns: "i32" },
}) as unknown as User32;
const gdi32 = dlopen("gdi32.dll", {
  CreateCompatibleDC: { args: ["ptr"], returns: "ptr" },
  CreateCompatibleBitmap: { args: ["ptr", "i32", "i32"], returns: "ptr" },
  SelectObject: { args: ["ptr", "ptr"], returns: "ptr" },
  BitBlt: { args: ["ptr", "i32", "i32", "i32", "i32", "ptr", "i32", "i32", "u32"], returns: "i32" },
  GetBitmapBits: { args: ["ptr", "i32", "ptr"], returns: "i32" },
  DeleteObject: { args: ["ptr"], returns: "i32" },
  DeleteDC: { args: ["ptr"], returns: "i32" },
}) as unknown as Gdi32;

function utf16(s: string): ArrayBuffer {
  const out = new ArrayBuffer(s.length * 2 + 2);
  const v = new Uint16Array(out);
  for (let i = 0; i < s.length; i++) v[i] = s.charCodeAt(i);
  return out;
}

let hwnd: Pointer | null = null;
let x = 0,
  y = 0,
  w = 1920,
  h = 1032;
if (TITLE) {
  hwnd = user32.symbols.FindWindowW(null, ptr(utf16(TITLE)));
  if (!hwnd) {
    console.log(JSON.stringify({ error: "window not found" }));
    process.exit(1);
  }
  const r = new Int32Array(4);
  user32.symbols.GetWindowRect(hwnd, ptr(r));
  x = r[0]!;
  y = r[1]!;
  w = r[2]! - r[0]!;
  h = r[3]! - r[1]!;
}

const SRCCOPY = 0x00cc0020;
const PW_RENDERFULLCONTENT = 0x00000002; // DirectComposition / WebView2 内容必须
const screenDC = user32.symbols.GetDC(null);
const memDC = gdi32.symbols.CreateCompatibleDC(screenDC);
const bmp = gdi32.symbols.CreateCompatibleBitmap(screenDC, w, h);
const old = gdi32.symbols.SelectObject(memDC, bmp);
const blt = hwnd
  ? user32.symbols.PrintWindow(hwnd, memDC, PW_RENDERFULLCONTENT)
  : gdi32.symbols.BitBlt(memDC, 0, 0, w, h, screenDC, x, y, SRCCOPY);
// GetBitmapBits 要求位图未被选入 DC，先取下来
gdi32.symbols.SelectObject(memDC, old);

const rowBytes = w * 4;
const pixels = new ArrayBuffer(rowBytes * h);
const got = gdi32.symbols.GetBitmapBits(bmp, pixels.byteLength, ptr(pixels));
if (got !== pixels.byteLength || !blt) {
  console.log(JSON.stringify({ error: "readback failed", blt, got, expected: pixels.byteLength }));
  process.exit(1);
}

// BMP：14 字节文件头 + 40 字节 INFOHEADER（负高 = 自上而下，与 DDB 行序一致）
const fileSize = 54 + rowBytes * h;
const file = new ArrayBuffer(fileSize);
const fv = new DataView(file);
fv.setUint8(0, 0x42);
fv.setUint8(1, 0x4d);
fv.setUint32(2, fileSize, true);
fv.setUint32(10, 54, true);
fv.setUint32(14, 40, true); // biSize
fv.setInt32(18, w, true); // biWidth
fv.setInt32(22, -h, true); // biHeight（负 = 自上而下）
fv.setUint16(26, 1, true); // biPlanes
fv.setUint16(28, 32, true); // biBitCount
fv.setUint32(30, 0, true); // biCompression = BI_RGB
fv.setUint32(34, rowBytes * h, true); // biSizeImage
new Uint8Array(file, 54).set(new Uint8Array(pixels));
writeFileSync(OUT, Buffer.from(file));

gdi32.symbols.DeleteObject(bmp);
gdi32.symbols.DeleteDC(memDC);
user32.symbols.ReleaseDC(null, screenDC);
console.log(JSON.stringify({ ok: true, out: OUT, x, y, w, h }));
