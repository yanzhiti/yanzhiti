/**
 * 全局几何类 polyfill（Path2D / DOMMatrix / …），同时是 @napi-rs/canvas 的
 * 运行时入口（导出 canvasModule）。
 *
 * 必须用 createRequire(import.meta.url) 运行时解析，不能静态 import：
 *
 * - 打包产物里静态 import 会被内联成一份独立实例（下称 A）；
 * - 而 pdfjs（pdf.mjs 的 node_utils.js）在运行时用
 *   `process.getBuiltinModule("module").createRequire(import.meta.url)` 绕过
 *   打包器、按文件位置独立解析 electrobun.config.ts 复制到
 *   `bun/node_modules/@napi-rs/canvas` 的那份（下称 B）。
 *
 * A、B 是两份物理上不同的原生模块实例，Path2D / CanvasRenderingContext2D 的
 * 类互不认：pdfjs 拿它自己的 Path2D（B 或这里设进 globalThis 的 A）去 clip
 * 另一份实例创建的 canvas 时，skia 抛
 * `Value is non of these types `String`, `Path`` —— 所有 PDF 渲染
 * （文档 OCR、知识库入库）全部失败。用与 pdfjs 完全相同的解析方式取模块，
 * 打包内外拿到的都是同一份实例。
 */
function resolveCanvasModule(): typeof import("@napi-rs/canvas") {
  const nodeRequire = (
    process.getBuiltinModule("module") as unknown as {
      createRequire(url: string): (id: string) => unknown;
    }
  ).createRequire(import.meta.url);
  return nodeRequire("@napi-rs/canvas") as typeof import("@napi-rs/canvas");
}

export const canvasModule: typeof import("@napi-rs/canvas") = resolveCanvasModule();

const { Path2D, DOMMatrix, DOMPoint, DOMRect, ImageData } = canvasModule;

Object.assign(globalThis, { Path2D, DOMMatrix, DOMPoint, DOMRect, ImageData });
