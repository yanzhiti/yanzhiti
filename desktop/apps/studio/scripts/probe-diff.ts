/**
 * 一次性取证：像素级对比 用户剪贴板截图(PNG) 与 PrintWindow 重渲染(BMP)。
 * 输出按 16x9 网格的平均绝对差，定位内容陈旧/未铺满的区域。
 * 用法：bun probe-diff.ts <png> <bmp>
 */
import { readFileSync } from "fs";

const [, , pngPath, bmpPath] = process.argv;
if (!pngPath || !bmpPath) {
  console.error("usage: bun probe-diff.ts <png> <bmp>");
  process.exit(1);
}

// ---- sharp 在 bun 下可用性探测 ----
let sharp: any;
try {
  sharp = (await import("sharp")).default;
} catch (e) {
  console.log(JSON.stringify({ error: "sharp unavailable", message: String(e) }));
  process.exit(1);
}

const pngRaw = await sharp(pngPath).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
const pngW = pngRaw.info.width,
  pngH = pngRaw.info.height,
  pngCh = pngRaw.info.channels;

const bmpBuf = readFileSync(bmpPath);
const dataOffset = bmpBuf.readUInt32LE(10);
const bmpW = bmpBuf.readInt32LE(18),
  bmpH = bmpBuf.readInt32LE(22);
const bpp = bmpBuf.readUInt16LE(28);
const topDown = bmpH < 0;
const h = Math.abs(bmpH);
const rowBytes = Math.floor((bmpW * bpp + 31) / 32) * 4;

// 统一比较尺寸
const W = Math.min(pngW, bmpW),
  H = Math.min(pngH, h);
const GX = 12,
  GY = 8;
const grid = Array.from({ length: GY }, () => Array(GX).fill(0));
const cnt = Array.from({ length: GY }, () => Array(GX).fill(0));

for (let y = 0; y < H; y += 2) {
  const py = topDown ? y : h - 1 - y;
  const prow = dataOffset + py * rowBytes;
  const prow2 = y * pngW * pngCh;
  for (let x = 0; x < W; x += 2) {
    const po = prow + x * 4;
    const no = prow2 + x * pngCh;
    // BMP 是 BGR(A)
    const db = Math.abs(bmpBuf[po]! - pngRaw.data[no + 2]!);
    const dg = Math.abs(bmpBuf[po + 1]! - pngRaw.data[no + 1]!);
    const dr = Math.abs(bmpBuf[po + 2]! - pngRaw.data[no]!);
    const d = (db + dg + dr) / 3;
    grid[Math.floor((y / H) * GY)]![Math.floor((x / W) * GX)]! += d;
    cnt[Math.floor((y / H) * GY)]![Math.floor((x / W) * GX)]!++;
  }
}
console.log(
  JSON.stringify({
    png: { w: pngW, h: pngH },
    bmp: { w: bmpW, h, topDown },
    compared: { W, H },
    gridAvgDiff: grid.map((row, gy) => row.map((v, gx) => Math.round(v / cnt[gy]![gx]!))),
  }),
);
