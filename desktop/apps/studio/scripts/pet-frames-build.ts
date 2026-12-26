/**
 * 宠物精灵条后处理（B29 逐帧动画资产生成链）。
 *
 * 输入：AI 生成的横排 8 帧精灵条（6144×768 JPG，纯洋红底 #FF00FF，
 * E:\tmp\pet-frames-raw2）。输出：assets/frames/<kind>-<action>.png
 * （透明 PNG 条）+ manifest.ts（每条实际帧数）。
 *
 * 洋红键控是本链路的核心决策：四种兽的白/粉/青/红身体 g 通道都不低，
 * 唯独洋红（含其在洋红底上的暗色阴影、分隔线）满足 r、b 同时远高于 g
 * ——一个谓词连背景、内洞（盘龙圈的镂空）、阴影一起切干净，边缘用洋
 * 红度做 alpha 渐变 + 去溢色。白底方案（洪泛+阈值）在白泽奶油白身体上
 * 彻底失败后换成此方案，勿回退。
 *
 * 切帧不用均匀格：AI 画的角色经常比 768px 格宽、位置漂移，均匀切割会
 * 把角色切半。改为**连通域标记**（每个角色是一个 4 连通域，腿间隙不会
 * 切断；月亮/水漂石等悬浮小件是独立小域）→ 按 **x 区间重叠合并**（悬浮
 * 小件落在主人 x 范围内）→ 组即帧，按 x 排序成播放顺序。帧数不在可信
 * 区间时回退均匀切格兜底。
 *
 * 对齐：按同一种兽全部动作条的全局 union 尺寸统一缩放（各条独立缩放会
 * 让同一只兽忽大忽小），底部锚线对齐，合成透明 PNG 条 + manifest.ts
 * （运行时按 manifest 宣告的帧数播放）。
 *
 * 用法：bun run --cwd apps/studio scripts/pet-frames-build.ts [rawDir] [outDir]
 */

import { mkdirSync } from "node:fs";
import path from "node:path";
import sharp from "sharp";

const KINDS = ["baize", "jingwei", "kunpeng", "zhulong"] as const;
const ACTIONS = ["walk", "pounce", "hop", "stretch", "tail"] as const;

const FRAMES = 8;
const CELL = 768;
/** 洋红度 m = min(r-g, b-g)：≥ BG_M 一定是背景（含洋红底上的暗色阴影、
 * 分隔线）；EDGE_M..BG_M 之间是抗锯齿边缘 → alpha 渐变 + 去溢色。 */
const BG_M = 70;
const EDGE_M = 18;
/** 末格右下角「AI生成」水印：白字，中性偏亮 → 按背景清除。 */
const WM_X = 300;
const WM_Y = 80;
const WM_LUM = 170;
const WM_SPREAD = 25;
/** 组件下限：水印等碎片只有几千像素，真角色 ≥ 数万（格面积≈55万）。 */
const MIN_CONTENT_PIXELS = 6000;
/** 帧数量可信区间；分段结果超出则回退均匀切格。 */
const FRAME_MIN = 5;
const FRAME_MAX = 9;
/** 输出格尺寸与底部锚线（贴地线，落地帧的脚底都钉在这条线上）。 */
const OUT_CELL = 256;
const GROUND_Y = 248;

/** bbox 已裁好的帧。 */
interface Frame {
  w: number;
  h: number;
  rgba: Uint8Array;
}

const clamp255 = (v: number) => (v < 0 ? 0 : v > 255 ? 255 : Math.round(v));

/** 从源像素算（r,g,b,alpha），带去溢色与水印清除；返回 null 表示背景。 */
function pixel(data: Uint8Array, W: number, H: number, x: number, y: number) {
  const si = (y * W + x) * 3;
  let r = data[si]!;
  const g = data[si + 1]!;
  let b = data[si + 2]!;
  const m = Math.min(r - g, b - g);
  if (m >= BG_M) return null; // 背景 / 内洞 / 洋红底上的阴影
  let a = 255;
  if (m > EDGE_M) {
    // 抗锯齿边缘：洋红度越高越透明，并压掉洋红溢色。
    a = clamp255((255 * (BG_M - m)) / (BG_M - EDGE_M));
    r = g + (r - g) * 0.3;
    b = g + (b - g) * 0.3;
  }
  // 「AI生成」水印在右下角固定区域：中性偏亮的白字 → 按背景清除。
  if (x >= W - WM_X && y >= H - WM_Y) {
    const lum = (r + g + b) / 3;
    const spread = Math.max(r, g, b) - Math.min(r, g, b);
    if (lum > WM_LUM && spread <= WM_SPREAD) return null;
  }
  return { r: clamp255(r), g, b: clamp255(b), a };
}

interface Comp {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
  pixels: number;
}

/** 连通域标记（4 连通）→ 按 x 区间重叠合并成帧组。 */
function segmentFrames(data: Uint8Array, W: number, H: number): Comp[] {
  const bg = new Uint8Array(W * H);
  for (let y = 0; y < H; y++) {
    for (let x = 0; x < W; x++) {
      if (!pixel(data, W, H, x, y)) bg[y * W + x] = 1;
    }
  }
  const compId = new Int32Array(W * H).fill(-1);
  const comps: Comp[] = [];
  const stack: number[] = [];
  for (let start = 0; start < W * H; start++) {
    if (bg[start] || compId[start]! >= 0) continue;
    const id = comps.length;
    const c: Comp = { x0: W, y0: H, x1: -1, y1: -1, pixels: 0 };
    compId[start] = id;
    stack.push(start);
    while (stack.length) {
      const idx = stack.pop()!;
      const x = idx % W;
      const y = (idx / W) | 0;
      c.pixels++;
      if (x < c.x0) c.x0 = x;
      if (y < c.y0) c.y0 = y;
      if (x > c.x1) c.x1 = x;
      if (y > c.y1) c.y1 = y;
      for (const [nx, ny] of [
        [x - 1, y],
        [x + 1, y],
        [x, y - 1],
        [x, y + 1],
      ] as const) {
        if (nx < 0 || ny < 0 || nx >= W || ny >= H) continue;
        const ni = ny * W + nx;
        if (!bg[ni] && compId[ni]! < 0) {
          compId[ni] = id;
          stack.push(ni);
        }
      }
    }
    comps.push(c);
  }
  const keep = comps.filter((c) => c.pixels >= MIN_CONTENT_PIXELS);
  // 按 x 区间重叠合并（悬浮小件如月亮/水漂石整个落在主人范围内）。门槛
  // 取较小组宽度的 35%：小件能并进去，而扑击帧的翼尖擦过相邻角色（重叠
  // 只有百分之十几）不会把两个角色连体。
  keep.sort((a, b) => a.x0 - b.x0);
  const groups: Comp[] = [];
  for (const c of keep) {
    const last = groups[groups.length - 1];
    if (last) {
      const overlap = Math.min(last.x1, c.x1) - Math.max(last.x0, c.x0) + 1;
      const smaller = Math.min(last.x1 - last.x0 + 1, c.x1 - c.x0 + 1);
      if (overlap >= smaller * 0.35) {
        last.x0 = Math.min(last.x0, c.x0);
        last.y0 = Math.min(last.y0, c.y0);
        last.x1 = Math.max(last.x1, c.x1);
        last.y1 = Math.max(last.y1, c.y1);
        last.pixels += c.pixels;
        continue;
      }
    }
    groups.push({ ...c });
  }
  return groups;
}

/** 从整条中提取一帧（bbox 裁好的 RGBA）。 */
function extractFrame(data: Uint8Array, W: number, H: number, c: Comp): Frame {
  const w = c.x1 - c.x0 + 1;
  const h = c.y1 - c.y0 + 1;
  const rgba = new Uint8Array(w * h * 4);
  for (let y = c.y0; y <= c.y1; y++) {
    for (let x = c.x0; x <= c.x1; x++) {
      const p = pixel(data, W, H, x, y);
      if (!p) continue;
      const di = ((y - c.y0) * w + (x - c.x0)) * 4;
      rgba[di] = p.r;
      rgba[di + 1] = p.g;
      rgba[di + 2] = p.b;
      rgba[di + 3] = p.a;
    }
  }
  return { w, h, rgba };
}

async function loadFrames(file: string): Promise<Frame[]> {
  const { data, info } = await sharp(file)
    .removeAlpha()
    .raw()
    .toBuffer({ resolveWithObject: true });
  if (info.width !== CELL * FRAMES || info.height !== CELL) {
    throw new Error(`${file}: expected ${CELL * FRAMES}x${CELL}, got ${info.width}x${info.height}`);
  }
  const W = info.width;
  const H = info.height;
  let groups = segmentFrames(data, W, H);
  if (groups.length < FRAME_MIN || groups.length > FRAME_MAX) {
    console.warn(
      `${path.basename(file)}: ${groups.length} frame groups, fallback to uniform slicing`,
    );
    groups = [];
    for (let f = 0; f < FRAMES; f++) {
      groups.push({ x0: f * CELL + 12, y0: 12, x1: (f + 1) * CELL - 12, y1: H - 12, pixels: 0 });
    }
  }
  const frames = groups.map((g) => extractFrame(data, W, H, g));
  console.log(
    `  ${path.basename(file)}: ${frames.length} frames, widths ${frames.map((f) => f.w).join(",")}`,
  );
  return frames;
}

async function main() {
  const rawDir = process.argv[2] ?? "E:\\tmp\\pet-frames-raw2";
  const outDir =
    process.argv[3] ?? path.resolve(import.meta.dir, "../src/mainview/pet/assets/frames");
  mkdirSync(outDir, { recursive: true });

  // Pass 1：全部条切帧，按 kind 聚合全局 union（统一缩放的依据）。
  const jobs: Array<{ kind: string; action: string; frames: Frame[] }> = [];
  const kindUnion = new Map<string, { w: number; h: number }>();
  const framesOut = new Map<string, number>();
  for (const kind of KINDS) {
    let uw = 0;
    let uh = 0;
    for (const action of ACTIONS) {
      const frames = await loadFrames(path.join(rawDir, `${kind}-${action}.jpg`));
      framesOut.set(`${kind}-${action}`, frames.length);
      jobs.push({ kind, action, frames });
      for (const f of frames) {
        uw = Math.max(uw, f.w);
        uh = Math.max(uh, f.h);
      }
    }
    kindUnion.set(kind, { w: uw, h: uh });
    console.log(`${kind}: union frame ${uw}x${uh}`);
  }

  // Pass 2：按 kind 的 union 缩放（同一只兽所有动作一个尺度），底部锚线对齐。
  for (const { kind, action, frames } of jobs) {
    const { w: uw, h: uh } = kindUnion.get(kind)!;
    const scale = Math.min((OUT_CELL - 12) / uw, (GROUND_Y - 4) / uh);
    const count = frames.length;
    const out = Buffer.alloc(OUT_CELL * count * OUT_CELL * 4);
    for (let f = 0; f < count; f++) {
      const { w, h, rgba } = frames[f]!;
      const dw = Math.max(1, Math.round(w * scale));
      const dh = Math.max(1, Math.round(h * scale));
      // 最近邻缩放（源 ≈740px → ≤244px，缩小采样，最近邻足够且零依赖）。
      const scaled = new Uint8Array(dw * dh * 4);
      for (let y = 0; y < dh; y++) {
        const sy = Math.min(h - 1, Math.round((y + 0.5) / scale - 0.5));
        for (let x = 0; x < dw; x++) {
          const sx = Math.min(w - 1, Math.round((x + 0.5) / scale - 0.5));
          const si = (sy * w + sx) * 4;
          const di = (y * dw + x) * 4;
          scaled[di] = rgba[si]!;
          scaled[di + 1] = rgba[si + 1]!;
          scaled[di + 2] = rgba[si + 2]!;
          scaled[di + 3] = rgba[si + 3]!;
        }
      }
      // 底部中心锚到贴地线。
      const ox = f * OUT_CELL + Math.round((OUT_CELL - dw) / 2);
      const oy = GROUND_Y - dh;
      for (let y = 0; y < dh; y++) {
        for (let x = 0; x < dw; x++) {
          const si = (y * dw + x) * 4;
          const dx = ox + x;
          const dy = oy + y;
          if (dx < f * OUT_CELL || dx >= (f + 1) * OUT_CELL || dy < 0 || dy >= OUT_CELL) continue;
          const di = (dy * OUT_CELL * count + dx) * 4;
          out[di] = scaled[si]!;
          out[di + 1] = scaled[si + 1]!;
          out[di + 2] = scaled[si + 2]!;
          out[di + 3] = scaled[si + 3]!;
        }
      }
    }
    const outFile = path.join(outDir, `${kind}-${action}.png`);
    await sharp(out, { raw: { width: OUT_CELL * count, height: OUT_CELL, channels: 4 } })
      .png()
      .toFile(outFile);
    console.log(`wrote ${outFile} (${count} frames, scale ${scale.toFixed(3)})`);
  }

  // 帧数清单：运行时代码按这里宣告的帧数播放（AI 条图帧数不可靠）。
  const manifestLines = [
    "/**",
    " * 由 scripts/pet-frames-build.ts 生成——每张精灵条的实际帧数",
    " * （AI 生成的横排条偶尔少画一格，运行时按此播放，勿手改）。",
    " */",
    "export const PET_FRAME_STRIPS = {",
    ...[...framesOut.entries()].map(([k, n]) => `  "${k}": ${n},`),
    "} as const;",
    "",
  ];
  await Bun.write(path.join(outDir, "manifest.ts"), manifestLines.join("\n"));
  console.log("wrote manifest.ts");
}

await main();
