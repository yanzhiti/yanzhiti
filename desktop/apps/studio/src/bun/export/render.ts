/**
 * 统一的「片段 → 文件字节」渲染层。不碰文件系统、不碰 electrobun，
 * 方便单测直接跑 HTML / DOCX 分支；PDF 与 DOCX 用动态 import 按需加载重依赖。
 */
import { EXPORT_EXTENSION, type ExportDocumentFormat } from "../../shared/export-document";
import { buildCanonicalDocument } from "./build-document";

export type RenderExportInput = {
  html: string;
  title: string;
  format: ExportDocumentFormat;
  showTitle?: boolean;
  subtitle?: string;
};

export type RenderedDocument = {
  bytes: Uint8Array;
  /** 实际产出的扩展名（PDF 降级时会变成 html）。 */
  extension: string;
  fallback: boolean;
  imageCount: number;
  droppedImages: number;
  /** 完整 HTML，PDF 失败降级时可直接复用。 */
  canonicalHtml: string;
};

export async function renderExport(input: RenderExportInput): Promise<RenderedDocument> {
  const doc = buildCanonicalDocument(input.html, {
    title: input.title,
    showTitle: input.showTitle,
    subtitle: input.subtitle,
  });
  const base = {
    imageCount: doc.imageCount,
    droppedImages: doc.droppedImages,
    canonicalHtml: doc.html,
  };

  if (input.format === "pdf") {
    try {
      const { renderPdf } = await import("./to-pdf");
      const bytes = await renderPdf(doc.html);
      return {
        ...base,
        bytes: new Uint8Array(bytes),
        extension: EXPORT_EXTENSION.pdf,
        fallback: false,
      };
    } catch {
      // 无头浏览器不可用时不让整个导出失败：先把内容以 HTML 交付，前端会明确提示。
      return {
        ...base,
        bytes: new TextEncoder().encode(doc.html),
        extension: EXPORT_EXTENSION.html,
        fallback: true,
      };
    }
  }

  if (input.format === "docx") {
    const { htmlToDocx } = await import("./to-docx");
    const bytes = await htmlToDocx(doc.bodyHtml);
    return { ...base, bytes, extension: EXPORT_EXTENSION.docx, fallback: false };
  }

  return {
    ...base,
    bytes: new TextEncoder().encode(doc.html),
    extension: EXPORT_EXTENSION.html,
    fallback: false,
  };
}
