/**
 * Agent 图片编辑工具：让 Agent 能裁剪、缩放、格式转换、旋转图片。
 *
 * 为什么需要这个模块：
 * Agent 在处理图片时经常需要：裁剪截图的一部分、缩小大图以适合上传
 * 限制、把 PNG 转成 WebP 减小体积、旋转方向不对的图片。没有图片编辑
 * 工具时，Agent 只能用 bash 调用 sips / ImageMagick / ffmpeg——
 * 这些命令不是跨平台的，而且 Agent 需要记住命令语法。
 *
 * 设计：
 * - 使用项目已有的 Sharp 库（跨平台、原生、无外部依赖）；
 * - 操作：resize / crop / rotate / convert / blur / sharpen / grayscale / flatten，
 *   以及 remove_bg（走 Python rembg worker，产出带透明通道的 PNG，需先安装引擎）；
 * - 输入路径要过校验（工作区内或已授权目录）；
 * - 输出路径在工作区内（写操作受权限控制）。
 *
 * 安全：
 * - image_edit 是 gated tool（权限层要弹窗）：修改文件有副作用；
 * - 输入路径要过 assertReadable 校验；
 * - 输出路径要过 assertWritable 校验。
 */
import { existsSync, statSync } from "fs";
import path from "path";
import { Type } from "typebox";
import type { AgentToolResult } from "@earendil-works/pi-agent-core";

import { logEvent } from "./app-log";
import {
  assertReadable,
  assertWritable,
  errorResult,
  resolvePath,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";

/**
 * 支持的输出格式。
 *
 * Sharp 原生支持这些格式的输出，不需要系统额外安装编解码器。
 */
const SUPPORTED_FORMATS = ["png", "jpeg", "jpg", "webp", "avif", "gif", "tiff"] as const;
type OutputFormat = (typeof SUPPORTED_FORMATS)[number];

function isSupportedFormat(ext: string): ext is OutputFormat {
  return (SUPPORTED_FORMATS as readonly string[]).includes(ext.toLowerCase());
}

// ---------------------------------------------------------------------------
// 操作实现
// ---------------------------------------------------------------------------

/**
 * 动态加载 Sharp。
 *
 * Sharp 是一个原生模块（包含 C++ 编译的 libvips），在某些环境下可能未安装。
 * 经变量 specifier 动态 import（打包器无法静态追踪，不会打进 bundle），
 * 在没装时给出明确错误信息。
 */
type SharpModule = {
  default: (input: string | Buffer) => SharpInstance;
};

type SharpInstance = {
  resize(
    width: number | null,
    height: number | null,
    opts?: { fit?: string; position?: string },
  ): SharpInstance;
  rotate(angle: number): SharpInstance;
  extract(opts: { left: number; top: number; width: number; height: number }): SharpInstance;
  blur(sigma?: number): SharpInstance;
  sharpen(sigma?: number): SharpInstance;
  grayscale(): SharpInstance;
  flatten(opts?: { background?: { r: number; g: number; b: number } }): SharpInstance;
  toFormat(format: string, opts?: { quality?: number }): SharpInstance;
  toFile(path: string): Promise<{ width: number; height: number; channels: number; size: number }>;
  metadata(): Promise<{ width: number; height: number; format: string; channels: number }>;
};

let sharpModule: SharpModule | null = null;

async function loadSharp(): Promise<SharpModule> {
  if (sharpModule) return sharpModule;
  try {
    // 经变量 specifier 动态 import：打包器无法静态追踪，运行时标准 ESM 解析。
    const specifier = "sharp";
    const mod = (await import(specifier)) as unknown;
    sharpModule = mod as unknown as SharpModule;
    return sharpModule;
  } catch {
    throw new Error(
      "Sharp 未安装。图片编辑功能需要 sharp 库。\n" + "请在应用目录执行：bun add sharp",
    );
  }
}

// ---------------------------------------------------------------------------
// 工具定义
// ---------------------------------------------------------------------------

/**
 * image_edit 工具：让 Agent 能编辑图片。
 *
 * 这是一个 gated tool（需要权限放行）：修改文件有副作用。
 *
 * 操作列表：
 * - resize: 缩放图片（指定宽高，保持比例可选）
 * - crop: 裁剪图片（指定起始坐标和宽高）
 * - rotate: 旋转图片（90/180/270 度）
 * - convert: 转换格式（png/jpeg/webp/avif/gif/tiff）
 * - blur: 高斯模糊
 * - sharpen: 锐化
 * - grayscale: 转灰度
 * - flatten: 合并透明通道（给背景色）
 */
export function createImageEditTool(ctx: ToolContext): BuiltTool {
  return {
    name: "image_edit",
    label: "Edit image",
    description:
      "Edit an image: resize, crop, rotate, convert format, blur, sharpen, or flatten.\n" +
      "Uses the Sharp library (cross-platform, no external dependencies).\n" +
      "Actions:\n" +
      "- resize: Scale the image to the given width and/or height. Use fit=cover to fill or fit=inside to preserve aspect ratio.\n" +
      "- crop: Extract a rectangular region (left, top, width, height).\n" +
      "- rotate: Rotate by 90, 180, or 270 degrees.\n" +
      "- convert: Convert the image to another format (png, jpeg, webp, avif).\n" +
      "- blur: Apply Gaussian blur (0.3-100 sigma).\n" +
      "- sharpen: Sharpen the image (0-3 sigma).\n" +
      "- grayscale: Convert to grayscale.\n" +
      "- flatten: Merge alpha channel onto a background color.\n" +
      "- remove_bg: Remove the background (background cutout) with the local rembg/u2net engine, " +
      "producing a transparent PNG. Requires the engine installed; call with action=rembg_status " +
      "or action=rembg_install first. Output should end in .png.\n" +
      "- rembg_status: Report whether Python/venv/rembg are ready (read-only).\n" +
      "- rembg_install: Install rembg[cpu] into the dedicated venv (long, one-time).\n\n" +
      "Output path must be inside the workspace.",
    parameters: Type.Object({
      action: Type.String({
        description:
          "The action: resize | crop | rotate | convert | blur | sharpen | grayscale | flatten | remove_bg | rembg_status | rembg_install",
      }),
      input: Type.String({
        description: "Path to the input image (relative to workspace or absolute).",
      }),
      output: Type.String({
        description: "Path for the output image (relative to workspace, must be inside it).",
      }),
      width: Type.Optional(Type.Number({ description: "Target width (for resize/crop)." })),
      height: Type.Optional(Type.Number({ description: "Target height (for resize/crop)." })),
      left: Type.Optional(Type.Number({ description: "Left offset (for crop)." })),
      top: Type.Optional(Type.Number({ description: "Top offset (for crop)." })),
      angle: Type.Optional(Type.Number({ description: "Rotation angle in degrees (for rotate)." })),
      format: Type.Optional(
        Type.String({
          description: "Output format (for convert): png, jpeg, webp, avif, gif, tiff.",
        }),
      ),
      quality: Type.Optional(
        Type.Number({
          description: "Output quality 1-100 (for convert to jpeg/webp/avif). Default 80.",
        }),
      ),
      sigma: Type.Optional(
        Type.Number({
          description: "Blur/sharpen sigma (for blur: 0.3-100, for sharpen: 0-3).",
        }),
      ),
      fit: Type.Optional(
        Type.String({
          description:
            "Resize fit: cover | contain | inside | outside (for resize). Default inside.",
        }),
      ),
      bg_r: Type.Optional(Type.Number({ description: "Background red 0-255 (for flatten)." })),
      bg_g: Type.Optional(Type.Number({ description: "Background green 0-255 (for flatten)." })),
      bg_b: Type.Optional(Type.Number({ description: "Background blue 0-255 (for flatten)." })),
    }),
    execute: async (
      _toolCallId,
      params: {
        action: string;
        input: string;
        output: string;
        width?: number;
        height?: number;
        left?: number;
        top?: number;
        angle?: number;
        format?: string;
        quality?: number;
        sigma?: number;
        fit?: string;
        bg_r?: number;
        bg_g?: number;
        bg_b?: number;
      },
      _signal?: AbortSignal,
    ): Promise<AgentToolResult<any>> => {
      try {
        const action = params.action?.trim();
        if (!action) return errorResult("image_edit 需要 action 参数。");

        // 先验证 action 是否有效（在文件检查之前，让参数错误先出来）
        const VALID_ACTIONS = new Set([
          "resize",
          "crop",
          "rotate",
          "convert",
          "blur",
          "sharpen",
          "grayscale",
          "flatten",
          "remove_bg",
          "rembg_status",
          "rembg_install",
        ]);
        if (!VALID_ACTIONS.has(action)) {
          return errorResult(
            `未知 action：${action}。可用：resize / crop / rotate / convert / blur / sharpen / grayscale / flatten / remove_bg / rembg_status / rembg_install`,
          );
        }

        // rembg 相关动作走 Python worker，不加载 Sharp、也不要求 input/output（状态/安装类）。
        if (action === "rembg_status" || action === "rembg_install") {
          const { rembgStatus, installRembg } = await import("./agent-rembg");
          if (action === "rembg_status") {
            const st = await rembgStatus();
            return textResult(
              `rembg 引擎状态：\nPython：${st.pythonFound ? st.pythonPath : "未找到"}\n` +
                `引擎已安装：${st.installed ? "是（" + st.venvPath + "）" : "否"}\n` +
                `模型目录：${st.modelHome}\n` +
                (st.installed
                  ? "可以直接用 remove_bg 抠图。"
                  : "请先执行 action=rembg_install 安装。"),
            );
          }
          const res = await installRembg();
          if (!res.ok) {
            return errorResult(`rembg 安装失败：${res.error}\n日志尾部：\n${res.log.slice(-1200)}`);
          }
          return textResult(`rembg 引擎安装完成。\n日志尾部：\n${res.log.slice(-1200)}`);
        }

        // 解析并校验输入路径
        const inputPath = resolvePath(ctx.workspace, params.input);
        assertReadable(ctx, inputPath, _toolCallId);
        if (!existsSync(inputPath)) return errorResult(`输入图片不存在：${inputPath}`);
        if (!statSync(inputPath).isFile()) return errorResult(`输入路径不是文件：${inputPath}`);

        // 解析并校验输出路径（必须在工作区内）
        const outputPath = resolvePath(ctx.workspace, params.output);
        assertWritable(ctx, outputPath, _toolCallId);

        // 确定输出格式
        const outExt = path.extname(outputPath).slice(1).toLowerCase();
        const format = params.format?.trim().toLowerCase() || outExt;
        if (!format) {
          return errorResult(
            "无法确定输出格式：请在 output 路径中包含扩展名（如 .png/.jpeg/.webp），或显式传 format 参数。",
          );
        }
        if (!isSupportedFormat(format)) {
          return errorResult(`不支持的输出格式：${format}。支持：${SUPPORTED_FORMATS.join(", ")}`);
        }

        logEvent({
          level: "info",
          source: "agent",
          event: "image_edit.action",
          message: `image_edit: ${action} → ${outputPath}`,
        });

        // 抠图走 Python rembg worker，产出带 alpha 的 PNG；不经过 Sharp 管线。
        if (action === "remove_bg") {
          if (format !== "png") {
            return errorResult(
              "remove_bg 必须输出 PNG（透明通道只有 PNG/WebP 支持，当前用 PNG）：请把 output 改成 .png。",
            );
          }
          const { removeBackground } = await import("./agent-rembg");
          const res = await removeBackground(inputPath, outputPath);
          if (!res.ok) return errorResult(`抠图失败：${res.error}`);
          return textResult(
            `抠图完成。\n输入：${inputPath}\n输出：${res.output}` +
              (res.seconds ? `\n耗时：${res.seconds}s` : "") +
              `\n（透明背景 PNG；可再用 image_edit 的 resize/crop 调整尺寸）`,
          );
        }

        // 参数预验证（在加载 Sharp 之前，避免无谓的重依赖加载）
        switch (action) {
          case "resize": {
            const w = params.width;
            const h = params.height;
            if (!w && !h) return errorResult("resize 需要 width 或 height 参数（至少一个）。");
            break;
          }
          case "crop": {
            const w = params.width;
            const h = params.height;
            if (!w || !h) return errorResult("crop 需要 width 和 height 参数。");
            const left = params.left ?? 0;
            const top = params.top ?? 0;
            if (left < 0 || top < 0 || w <= 0 || h <= 0) {
              return errorResult("crop 参数无效：left/top ≥ 0, width/height > 0。");
            }
            break;
          }
          case "rotate": {
            const angle = params.angle ?? 90;
            if (![90, 180, 270, -90, -180, -270].includes(angle)) {
              return errorResult("rotate 的 angle 只能是 90、180 或 270 度。");
            }
            break;
          }
          case "blur": {
            const sigma = params.sigma ?? 3;
            if (sigma < 0.3 || sigma > 100) {
              return errorResult("blur 的 sigma 范围：0.3-100。");
            }
            break;
          }
          case "sharpen": {
            const sigma = params.sigma ?? 1;
            if (sigma < 0 || sigma > 3) {
              return errorResult("sharpen 的 sigma 范围：0-3。");
            }
            break;
          }
        }

        // 加载 Sharp
        const sharpMod = await loadSharp();
        let pipeline = sharpMod.default(inputPath);

        const meta = await pipeline.metadata();

        switch (action) {
          case "resize": {
            const w = params.width;
            const h = params.height;
            const fit = (params.fit?.trim() || "inside") as string;
            pipeline = pipeline.resize(w ?? null, h ?? null, { fit });
            break;
          }
          case "crop": {
            const left = params.left ?? 0;
            const top = params.top ?? 0;
            const w = params.width!;
            const h = params.height!;
            if (left + w > meta.width || top + h > meta.height) {
              return errorResult(
                `裁剪区域超出图片尺寸（图片 ${meta.width}×${meta.height}，` +
                  `裁剪区域 ${left}+${w}×${top}+${h}）。`,
              );
            }
            pipeline = pipeline.extract({ left, top, width: w, height: h });
            break;
          }
          case "rotate": {
            pipeline = pipeline.rotate(params.angle ?? 90);
            break;
          }
          case "convert": {
            // 格式转换由输出路径扩展名或 format 参数决定
            break;
          }
          case "blur": {
            pipeline = pipeline.blur(params.sigma ?? 3);
            break;
          }
          case "sharpen": {
            pipeline = pipeline.sharpen(params.sigma ?? 1);
            break;
          }
          case "grayscale": {
            pipeline = pipeline.grayscale();
            break;
          }
          case "flatten": {
            const r = params.bg_r ?? 255;
            const g = params.bg_g ?? 255;
            const b = params.bg_b ?? 255;
            pipeline = pipeline.flatten({ background: { r, g, b } });
            break;
          }
        }

        // 设置输出格式和质量
        if (format) {
          const quality = params.quality ?? 80;
          if (format === "jpeg" || format === "webp" || format === "avif") {
            pipeline = pipeline.toFormat(format, { quality });
          } else {
            pipeline = pipeline.toFormat(format);
          }
        }

        const result = await pipeline.toFile(outputPath);

        return textResult(
          `图片编辑完成（${action}）。\n` +
            `输入：${inputPath}（${meta.width}×${meta.height}，${meta.format}）\n` +
            `输出：${outputPath}（${result.width}×${result.height}，${Math.round(result.size / 1024)}KB）`,
        );
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        logEvent({
          level: "warn",
          source: "agent",
          event: "image_edit.action.failed",
          message: `image_edit 失败：${msg}`,
        });
        return errorResult(`image_edit 失败：${msg}`);
      }
    },
  };
}

/** 图片编辑工具集。 */
export function buildImageEditTools(ctx: ToolContext): BuiltTool[] {
  return [createImageEditTool(ctx)];
}
