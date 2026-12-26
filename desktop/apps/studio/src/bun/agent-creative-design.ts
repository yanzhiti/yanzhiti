/**
 * 创意设计 —— 产品化的海报/社媒封面/电商套图工具。
 *
 * 不是"描述怎么设计"，也不是再实现一遍生图：
 * - spec：按模板（社媒封面/海报/电商主图/横幅）产出可执行的设计规格与生图 prompt；
 * - compose：把底图（可由 generate_image 生成）与标题/副标题/CTA 真合成 PNG（Sharp + SVG 文字层）；
 * - variants：同一底图按多尺寸套图批量输出（1:1 / 9:16 / 16:9 / 3:4 等）。
 *
 * 文案排版用 SVG 文本层参与合成，产出的是真正的像素图，不是"模板说明"。
 */
import { existsSync, mkdirSync, writeFileSync } from "node:fs";
import path from "node:path";
import sharp from "sharp";
import { Type } from "typebox";

import {
  assertReadable,
  assertWritable,
  errorResult,
  resolvePath,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";

export type DesignTemplate = "social_post" | "story" | "poster" | "banner" | "product";
export type Palette = "warm" | "cool" | "minimal" | "bold";

type Size = { width: number; height: number };

const TEMPLATE_SIZES: Record<DesignTemplate, Size> = {
  social_post: { width: 1080, height: 1080 },
  story: { width: 1080, height: 1920 },
  poster: { width: 1200, height: 1600 },
  banner: { width: 1920, height: 1080 },
  product: { width: 1000, height: 1000 },
};

const VARIANT_SIZES: Record<string, Size> = {
  "1:1": { width: 1080, height: 1080 },
  "9:16": { width: 1080, height: 1920 },
  "16:9": { width: 1920, height: 1080 },
  "3:4": { width: 1200, height: 1600 },
  "4:3": { width: 1600, height: 1200 },
};

const PALETTES: Record<Palette, { bg: string; text: string; accent: string; mood: string }> = {
  warm: { bg: "#FFF4E6", text: "#4A2C10", accent: "#E8710A", mood: "温暖、亲切、生活化" },
  cool: { bg: "#EAF2FF", text: "#102A43", accent: "#1A73E8", mood: "专业、冷静、科技感" },
  minimal: { bg: "#F8F9FA", text: "#202124", accent: "#5F6368", mood: "极简、克制、高级" },
  bold: { bg: "#111827", text: "#FFFFFF", accent: "#FBBF24", mood: "强烈、醒目、年轻" },
};

const TEMPLATE_INTENT: Record<DesignTemplate, string> = {
  social_post: "社媒方形封面，中心主体突出，留白供标题排版",
  story: "竖版社媒故事/海报，主体居中偏上，底部留文案区",
  poster: "竖版宣传海报，视觉焦点在上三分之一，下方信息区",
  banner: "横版横幅，主体偏右，左侧大面积文案留白",
  product: "电商主图，商品主体居中占画面 60-70%，纯净背景",
};

/** 设计规格（纯规则，不联网）。 */
export function designSpec(params: {
  template: DesignTemplate;
  palette: Palette;
  title: string;
  subtitle?: string;
  cta?: string;
  subject: string;
}): {
  size: Size;
  palette: (typeof PALETTES)[Palette];
  imagePrompt: string;
  negativePrompt: string;
} {
  const size = TEMPLATE_SIZES[params.template];
  const palette = PALETTES[params.palette];
  const imagePrompt = [
    `${params.subject}`,
    TEMPLATE_INTENT[params.template],
    `${palette.mood}配色，主色 ${palette.accent}，背景 ${palette.bg}`,
    `画幅 ${size.width}x${size.height}，高清，商业设计质感`,
  ].join("；");
  const negativePrompt = "文字, 水印, logo, 变形的人手, 低清晰度, 杂乱背景";
  return { size, palette, imagePrompt, negativePrompt };
}

/** 把文案排成 SVG 文字层（XML 转义防注入），用 Sharp 盖到底图上。 */
export function textOverlaySvg(
  size: Size,
  palette: (typeof PALETTES)[Palette],
  text: { title: string; subtitle?: string; cta?: string },
  position: "top" | "bottom" | "center",
): string {
  const esc = (s: string) =>
    s
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&apos;");
  const pad = Math.round(size.width * 0.06);
  const blockH = 110 + (text.subtitle ? 46 : 0) + (text.cta ? 60 : 0);
  const y =
    position === "top"
      ? pad
      : position === "bottom"
        ? size.height - blockH - pad
        : Math.round((size.height - blockH) / 2);
  const fontSize = Math.round(size.width * 0.068);
  const subSize = Math.round(size.width * 0.036);
  const ctaSize = Math.round(size.width * 0.03);
  const parts: string[] = [
    `<svg xmlns="http://www.w3.org/2000/svg" width="${size.width}" height="${size.height}" viewBox="0 0 ${size.width} ${size.height}">`,
    `<rect x="${pad}" y="${y}" width="${size.width - pad * 2}" height="${blockH}" rx="16" fill="${palette.bg}" fill-opacity="0.88"/>`,
    `<text x="${pad + 24}" y="${y + fontSize + 14}" font-family="sans-serif" font-size="${fontSize}" font-weight="700" fill="${palette.text}">${esc(text.title)}</text>`,
  ];
  let cursor = y + fontSize + 14;
  if (text.subtitle?.trim()) {
    cursor += subSize + 18;
    parts.push(
      `<text x="${pad + 24}" y="${cursor}" font-family="sans-serif" font-size="${subSize}" fill="${palette.text}">${esc(text.subtitle)}</text>`,
    );
  }
  if (text.cta?.trim()) {
    cursor += ctaSize + 26;
    parts.push(
      `<rect x="${pad + 24}" y="${cursor - ctaSize}" width="${Math.max(160, text.cta.length * ctaSize + 40)}" height="${ctaSize + 20}" rx="${(ctaSize + 20) / 2}" fill="${palette.accent}"/>`,
    );
    parts.push(
      `<text x="${pad + 44}" y="${cursor + 6}" font-family="sans-serif" font-size="${ctaSize}" font-weight="600" fill="#FFFFFF">${esc(text.cta)}</text>`,
    );
  }
  parts.push("</svg>");
  return parts.join("\n");
}

async function composeImage(
  base: string,
  size: Size,
  palette: (typeof PALETTES)[Palette],
  text: { title: string; subtitle?: string; cta?: string },
  position: "top" | "bottom" | "center",
): Promise<Buffer> {
  const cover = await sharp(base)
    .resize(size.width, size.height, { fit: "cover", position: "attention" })
    .toBuffer();
  return sharp(cover)
    .composite([
      { input: Buffer.from(textOverlaySvg(size, palette, text, position)), top: 0, left: 0 },
    ])
    .png()
    .toBuffer();
}

function buildTool(ctx: ToolContext): BuiltTool {
  return {
    name: "creative_design",
    label: "创意设计（海报/封面/套图）",
    description:
      "Productized creative design: build a concrete design spec + image prompt (spec), " +
      "compose a real PNG from a base image with title/subtitle/CTA typography (compose), " +
      "or export a multi-size campaign set (variants). Use for social covers, posters, " +
      "banners and e-commerce main images. Generate the base image with generate_image first.",
    parameters: Type.Object({
      action: Type.Union([Type.Literal("spec"), Type.Literal("compose"), Type.Literal("variants")]),
      template: Type.Optional(
        Type.Union(
          [
            Type.Literal("social_post"),
            Type.Literal("story"),
            Type.Literal("poster"),
            Type.Literal("banner"),
            Type.Literal("product"),
          ],
          { description: "Design template (default social_post)." },
        ),
      ),
      palette: Type.Optional(
        Type.Union(
          [
            Type.Literal("warm"),
            Type.Literal("cool"),
            Type.Literal("minimal"),
            Type.Literal("bold"),
          ],
          { description: "Color palette (default minimal)." },
        ),
      ),
      subject: Type.Optional(Type.String({ description: "What the visual is about (for spec)." })),
      title: Type.Optional(Type.String({ description: "Headline text overlaid on the image." })),
      subtitle: Type.Optional(Type.String({ description: "Secondary line." })),
      cta: Type.Optional(Type.String({ description: "Call-to-action button text." })),
      textPosition: Type.Optional(
        Type.Union([Type.Literal("top"), Type.Literal("bottom"), Type.Literal("center")]),
      ),
      image: Type.Optional(
        Type.String({ description: "Workspace-relative base image path (compose/variants)." }),
      ),
      ratios: Type.Optional(
        Type.Array(Type.String(), {
          description: "Ratios for variants: 1:1 / 9:16 / 16:9 / 3:4 / 4:3.",
        }),
      ),
      output: Type.Optional(
        Type.String({
          description: "Workspace-relative output .png path (compose) or directory (variants).",
        }),
      ),
    }),
    execute: async (
      id,
      p: {
        action: "spec" | "compose" | "variants";
        template?: DesignTemplate;
        palette?: Palette;
        subject?: string;
        title?: string;
        subtitle?: string;
        cta?: string;
        textPosition?: "top" | "bottom" | "center";
        image?: string;
        ratios?: string[];
        output?: string;
      },
    ) => {
      try {
        const template = p.template ?? "social_post";
        const paletteName = p.palette ?? "minimal";
        const palette = PALETTES[paletteName];
        const text = {
          title: (p.title ?? "").trim(),
          subtitle: p.subtitle?.trim(),
          cta: p.cta?.trim(),
        };

        if (p.action === "spec") {
          if (!p.subject?.trim()) return errorResult("生成设计规格需要 subject 参数（内容主题）。");
          const spec = designSpec({
            template,
            palette: paletteName,
            subject: p.subject.trim(),
            ...text,
          });
          return textResult(
            `设计规格：${template} / ${paletteName}\n` +
              `尺寸：${spec.size.width}×${spec.size.height}\n` +
              `配色：主色 ${spec.palette.accent} / 背景 ${spec.palette.bg} / 文字 ${spec.palette.text}\n` +
              `生图 prompt：${spec.imagePrompt}\n` +
              `负面 prompt：${spec.negativePrompt}\n\n` +
              `下一步：用 generate_image（传上述 prompt 与尺寸）生成底图，再用 action=compose 排文字。`,
          );
        }

        if (!p.image?.trim())
          return errorResult("compose/variants 需要 image 参数（工作区内的底图路径）。");
        const base = resolvePath(ctx.workspace, p.image.trim());
        assertReadable(ctx, base, id);
        if (!existsSync(base)) return errorResult(`底图不存在：${p.image}`);
        if (!text.title) return errorResult("需要 title 参数（要排在图上的主文案）。");

        const position = p.textPosition ?? "bottom";
        if (p.action === "compose") {
          const rel = p.output?.trim();
          if (!rel) return errorResult("compose 需要 output 参数（工作区内的 .png 路径）。");
          if (!/\.png$/i.test(rel)) return errorResult("输出必须是 .png 文件。");
          const abs = resolvePath(ctx.workspace, rel);
          assertWritable(ctx, abs, id);
          mkdirSync(path.dirname(abs), { recursive: true });
          const size = TEMPLATE_SIZES[template];
          writeFileSync(abs, await composeImage(base, size, palette, text, position));
          return textResult(
            `已生成设计图：${rel}（${size.width}×${size.height}，${template}/${paletteName}）`,
          );
        }

        const ratios = p.ratios?.length ? p.ratios : ["1:1", "9:16", "16:9"];
        const dirRel = (p.output ?? "creative-set").trim();
        const dirAbs = resolvePath(ctx.workspace, dirRel);
        assertWritable(ctx, dirAbs, id);
        mkdirSync(dirAbs, { recursive: true });
        const made: string[] = [];
        for (const ratio of ratios) {
          const size = VARIANT_SIZES[ratio];
          if (!size)
            return errorResult(
              `不支持的比例：${ratio}（可选 ${Object.keys(VARIANT_SIZES).join(", ")}）`,
            );
          const file = path.join(dirAbs, `${ratio.replace(":", "x")}.png`);
          writeFileSync(file, await composeImage(base, size, palette, text, position));
          made.push(`${dirRel}/${path.basename(file)}（${size.width}×${size.height}）`);
        }
        return textResult(`已生成套图 ${made.length} 张：\n${made.join("\n")}`);
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        return errorResult(`创意设计失败：${msg}`);
      }
    },
  };
}

export function buildCreativeDesignTools(ctx: ToolContext): BuiltTool[] {
  return [buildTool(ctx)];
}
