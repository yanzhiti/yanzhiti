/**
 * Agent OCR 工具：把现有的「识别提取」能力（PP-OCR / VLM OCR）接到 Agent 手里。
 *
 * 纯文本主模型读不了图，但可以先识别成文字：
 * - ocr_image     本地 PP-OCR，返回**行级文本框与置信度**（模型可据此定位画面文字）；
 * - ocr_document  视觉语言模型识别整份文档（PDF 多页由 runOcrVlm 内部转图），返回 markdown + 分页。
 *
 * 两个工具都只读工作区文件（越界要授权），不写工作区：
 * 识别记录进应用数据库，暂存图在 images/ocr/in（stageOcrImage）。
 */
import { existsSync } from "node:fs";
import path from "node:path";
import { Type } from "typebox";

import { logEvent } from "./app-log";
import { getSetting, updateSettings } from "./db/settings";
import { getOcrProviderConfig, runOcrVlm, stageOcrImage } from "./ocr";
import type { OcrResult } from "./ocr";
import { runPpOcr } from "./ppocr";
import {
  assertReadable,
  errorResult,
  resolvePath,
  textResult,
  type BuiltTool,
  type ToolContext,
} from "./agent-tools";

/** PP-OCRv6 自带识别模型只覆盖中英文；其它语言要如实提醒，别让模型以为识别过了就等于对了。 */
const PPOCR_SUPPORTED_LANGS = new Set(["", "auto", "zh", "ch", "cn", "en", "eng", "chi_sim"]);

export type OcrImageBox = { x: number; y: number; width: number; height: number };
export type OcrImageLine = { text: string; conf: number; box: OcrImageBox };

/** PP-OCR 结果 → 模型可直接消费的稳定形状（左上角原点 + 宽高）。 */
export function normalizeOcrLines(result: OcrResult): OcrImageLine[] {
  return result.lines.map((line) => ({
    text: line.text,
    conf: Math.round(line.conf * 1000) / 1000,
    box: {
      x: line.left,
      y: line.top,
      width: Math.max(0, line.right - line.left),
      height: Math.max(0, line.bottom - line.top),
    },
  }));
}

function displayPath(workspace: string, abs: string): string {
  const rel = path.relative(workspace, abs);
  return rel && !rel.startsWith("..") ? rel.replace(/\\/g, "/") : abs;
}

/** 工作区文件（图片 / PDF）→ images/ocr/in 下的暂存 ref（runPpOcr / runOcrVlm 只认这个）。 */
async function stageForOcr(abs: string): Promise<string> {
  const staged = await stageOcrImage([abs]);
  if (!staged.length) {
    throw new Error("不支持的文件类型（支持 png/jpg/webp/bmp/tiff/gif/heic/pdf）");
  }
  return staged[0]!.ref;
}

function resolveInput(
  ctx: ToolContext,
  toolCallId: string,
  raw: string | undefined,
  label: "图片" | "文件",
): { abs: string } | { error: string } {
  const value = raw?.trim();
  if (!value) return { error: `缺少 ${label} 路径。` };
  try {
    const abs = resolvePath(ctx.workspace, value);
    assertReadable(ctx, abs, toolCallId);
    if (!existsSync(abs)) {
      return {
        error: `${label}不存在：${value}。先用 list_dir / glob 确认路径，或把文件复制进工作区；不要原样重试。`,
      };
    }
    return { abs };
  } catch (e) {
    const msg = e instanceof Error ? e.message : String(e);
    return { error: `无法访问${label}：${msg}` };
  }
}

function buildOcrImage(ctx: ToolContext): BuiltTool {
  return {
    name: "ocr_image",
    label: "识别图片文字",
    description:
      "Run local PaddleOCR (PP-OCRv6) on an image in the workspace and return every text line with " +
      "its bounding box and confidence. Use it to read on-screen text, screenshots, signs or scanned " +
      "images when the main model cannot take images directly. Coordinates are pixels, origin top-left. " +
      "PP-OCRv6 recognizes Chinese and English; for other languages prefer ocr_document (vision model). " +
      "If the local engine is not installed, the error tells you how to install it or which tool to use instead.",
    parameters: Type.Object({
      image: Type.String({ description: "Workspace-relative or absolute image path." }),
      lang: Type.Optional(
        Type.String({
          description: "Language hint (zh/en/auto). Recorded for context; PP-OCRv6 handles zh+en.",
        }),
      ),
      layout: Type.Optional(
        Type.Boolean({
          description: "Include per-line boxes (default true). Set false for plain text only.",
        }),
      ),
    }),
    execute: async (toolCallId, params: { image: string; lang?: string; layout?: boolean }) => {
      const input = resolveInput(ctx, toolCallId, params.image, "图片");
      if ("error" in input) return errorResult(input.error);

      const lang = (params.lang ?? "").trim();
      const notes: string[] = [];
      if (!PPOCR_SUPPORTED_LANGS.has(lang.toLowerCase())) {
        notes.push(
          `PP-OCRv6 内置模型只覆盖中文与英文，lang=${lang} 不会被单独加载；其它语言结果可能不准，` +
            "建议改用 ocr_document（视觉模型）或 Tesseract 引擎。",
        );
      }

      const previousEngine = getSetting("OCR_ENGINE");
      const switched = previousEngine !== "paddleocr";
      // 识别页的引擎设置是全局的：这里只在调用期间切换，结束后恢复用户的配置。
      if (switched) updateSettings({ OCR_ENGINE: "paddleocr" });
      try {
        const ref = await stageForOcr(input.abs);
        const result = await runPpOcr({ imageRef: ref });
        const layout = params.layout !== false;
        const payload: Record<string, unknown> = {
          ok: true,
          engine: result.engine,
          image: displayPath(ctx.workspace, input.abs),
          model: result.modelLabel,
          lineCount: result.lines.length,
          text: result.text,
        };
        if (layout) payload.lines = normalizeOcrLines(result);
        if (lang) payload.lang = lang;
        if (notes.length) payload.notes = notes;
        logEvent({
          level: "info",
          source: "agent",
          event: "agent.ocr.image",
          message: `识别图片 ${payload.image}（${result.lines.length} 行）`,
        });
        return textResult(JSON.stringify(payload));
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        return errorResult(
          `OCR 失败：${msg}。下一步：在「设置 → OCR」安装并下载 PaddleOCR 引擎与模型后重试；` +
            "如果暂时装不了引擎，可改用 ocr_document（mode=local 或 remote）交给视觉模型识别。",
        );
      } finally {
        if (switched) updateSettings({ OCR_ENGINE: previousEngine });
      }
    },
  };
}

function buildOcrDocument(ctx: ToolContext): BuiltTool {
  return {
    name: "ocr_document",
    label: "识别文档",
    description:
      "OCR a document (image or multi-page PDF) in the workspace with the vision language model and " +
      "return Markdown plus per-page text. PDF pages are converted to images internally. " +
      "mode: 'auto' (default) uses the configured remote OCR provider when one is set, otherwise the " +
      "local inference server; 'local' forces the local server; 'remote' forces the OCR page's cloud provider. " +
      "Use this for scanned documents, forms and PDFs; use ocr_image when you need line coordinates.",
    parameters: Type.Object({
      file: Type.String({ description: "Workspace-relative or absolute image / PDF path." }),
      mode: Type.Optional(
        Type.Union([Type.Literal("auto"), Type.Literal("local"), Type.Literal("remote")], {
          description: "Which endpoint to use. Defaults to auto.",
        }),
      ),
    }),
    execute: async (toolCallId, params: { file: string; mode?: "auto" | "local" | "remote" }) => {
      const input = resolveInput(ctx, toolCallId, params.file, "文件");
      if ("error" in input) return errorResult(input.error);

      const mode = params.mode ?? "auto";
      const provider = getOcrProviderConfig();
      const remoteConfigured = Boolean(provider.providerId && provider.model);
      const source: "local" | "remote" =
        mode === "remote"
          ? "remote"
          : mode === "local"
            ? "local"
            : remoteConfigured
              ? "remote"
              : "local";
      if (source === "remote" && !remoteConfigured) {
        return errorResult(
          "ocr_document 选择了远程模式，但 OCR 页还没有配置远程 OpenAI 兼容服务。" +
            "请在「设置 → OCR → 远程服务」选择厂商与模型（或把 mode 改为 local）后重试。",
        );
      }

      try {
        const ref = await stageForOcr(input.abs);
        const result = await runOcrVlm({ imageRef: ref, source });
        const payload = {
          ok: true,
          engine: result.engine,
          file: displayPath(ctx.workspace, input.abs),
          modelLabel: result.modelLabel,
          pageCount: result.pages.length,
          markdown: result.markdown,
          pages: result.pages.map((page, i) => ({
            page: i + 1,
            text: page.text,
            ...(page.error ? { error: page.error } : {}),
          })),
          ...(result.quality ? { quality: result.quality } : {}),
        };
        logEvent({
          level: "info",
          source: "agent",
          event: "agent.ocr.document",
          message: `识别文档 ${payload.file}（${payload.pageCount} 页，${source}）`,
        });
        return textResult(JSON.stringify(payload));
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        return errorResult(
          `文档识别失败（${source === "remote" ? "远程视觉模型" : "本地视觉模型"}）：${msg}。` +
            (source === "local"
              ? "请确认本地推理服务器已启动且当前模型支持图片输入；也可以先在「设置 → OCR」配置远程服务后改走 remote。"
              : "请检查 OCR 页配置的远程服务地址、密钥与模型名。"),
        );
      }
    },
  };
}

export function buildOcrTools(ctx: ToolContext): BuiltTool[] {
  return [buildOcrImage(ctx), buildOcrDocument(ctx)];
}
