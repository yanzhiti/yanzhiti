/**
 * 图片元信息工具 —— 真能力（Sharp metadata）。
 *
 * 独立工具，让 Agent 能直接查图片尺寸/格式/通道/色彩空间，
 * 不必再靠 image_edit 的 resize 副产物"套"出宽高。
 */
import { existsSync } from "node:fs";
import { Type } from "typebox";

import {
  errorResult,
  resolvePath,
  assertReadable,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";

type SharpModule = {
  default: (input: string) => {
    metadata(): Promise<{
      width?: number;
      height?: number;
      format?: string;
      channels?: number;
      space?: string;
      hasAlpha?: boolean;
      orientation?: number;
      size?: number;
    }>;
  };
};

let sharpModule: SharpModule | null = null;
async function loadSharp(): Promise<SharpModule> {
  if (sharpModule) return sharpModule;
  try {
    // 经变量 specifier 动态 import：打包器无法静态追踪（不会把 sharp 打进 bundle），
    // 运行时仍走标准 ESM 解析 —— 与原先 eval('import(...)') 语义一致且不再用 eval。
    const specifier = "sharp";
    sharpModule = (await import(specifier) as unknown) as SharpModule;
    return sharpModule;
  } catch {
    throw new Error("Sharp 未安装。图片元信息读取需要 sharp 库。请在应用目录执行：bun add sharp");
  }
}

function buildTool(ctx: ToolContext): BuiltTool {
  return {
    name: "image_metadata",
    label: "查询图片信息",
    description:
      "Read image metadata: width, height, format, channels, color space, alpha channel, file size. " +
      "Use when the user asks an image's dimensions/format, or before cropping/resizing to decide parameters.",
    parameters: Type.Object({
      path: Type.String({ description: "Workspace-relative image path." }),
    }),
    execute: async (id, p: { path: string }) => {
      if (!p.path?.trim()) return errorResult("需要 path 参数（工作区内的图片路径）。");
      const abs = resolvePath(ctx.workspace, p.path.trim());
      assertReadable(ctx, abs, id);
      if (!existsSync(abs)) return errorResult(`图片不存在：${p.path}`);
      try {
        const sharp = await loadSharp();
        const m = await sharp.default(abs).metadata();
        return textResult(
          `图片信息：${p.path}\n` +
            `尺寸：${m.width ?? "?"}×${m.height ?? "?"}\n` +
            `格式：${m.format ?? "?"}\n` +
            `通道：${m.channels ?? "?"}\n` +
            `色彩空间：${m.space ?? "?"}\n` +
            `透明通道：${m.hasAlpha ? "有" : "无"}\n` +
            `文件大小：${m.size ?? "?"} 字节`,
        );
      } catch (e) {
        return errorResult(`读取图片信息失败：${e instanceof Error ? e.message : String(e)}`);
      }
    },
  };
}

export function buildImageMetadataTools(ctx: ToolContext): BuiltTool[] {
  return [buildTool(ctx)];
}
