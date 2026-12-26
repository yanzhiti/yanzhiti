/**
 * 文档导出总入口（主进程）：渲染 → 写下载目录 → 登记产出物。
 *
 * 三个前端入口（消息条 / 会话导出 / MD 编辑器）都走这里，保证文件名规则、
 * 图片内联、产物登记与失败日志只有一份实现。
 */
import { existsSync, mkdirSync, writeFileSync } from "fs";
import path from "path";
import { Utils } from "electrobun/bun";

import {
  exportFileName,
  isExportDocumentFormat,
  type ExportArtifact,
  type ExportDocumentParams,
  type ExportDocumentResult,
} from "../../shared/export-document";
import { logEvent } from "../app-log";
import { recordArtifact } from "../agent-artifacts";
import { getImagesBaseDir } from "../image-server";
import { safeBaseName } from "../path-safety";
import { setImagesBaseDirProvider } from "./build-document";
import { renderExport } from "./render";

// 只有主进程入口知道数据目录在哪；纯内核通过注入拿到，便于独立测试。
setImagesBaseDirProvider(getImagesBaseDir);

/** 同名文件不覆盖：加 " (1)" / " (2)"。 */
export function uniqueDownloadPath(dir: string, filename: string): string {
  const ext = path.extname(filename);
  const stem = path.basename(filename, ext);
  let dest = path.join(dir, filename);
  let i = 1;
  while (existsSync(dest) && i < 1000) {
    dest = path.join(dir, `${stem} (${i})${ext}`);
    i += 1;
  }
  return dest;
}

export async function exportDocument(params: ExportDocumentParams): Promise<ExportDocumentResult> {
  if (!isExportDocumentFormat(params.format)) {
    return { ok: false, error: "不支持的导出格式" };
  }
  if (typeof params.html !== "string" || !params.html.trim()) {
    return { ok: false, error: "导出内容为空" };
  }

  let rendered;
  try {
    rendered = await renderExport({
      html: params.html,
      title: params.title,
      format: params.format,
      showTitle: params.source !== "conversation",
    });
  } catch (e) {
    const error = e instanceof Error ? e.message : String(e);
    logEvent({
      level: "error",
      source: "export",
      event: "export.document.render_failed",
      message: `文档渲染失败：${error}`,
    });
    return { ok: false, error };
  }

  const filename = exportFileName(
    params.title,
    rendered.extension === "docx" ? "docx" : rendered.extension === "pdf" ? "pdf" : "html",
  );
  const safe = safeBaseName(filename);
  if (!safe) return { ok: false, error: "文件名无效" };

  try {
    const dir = Utils.paths.downloads;
    mkdirSync(dir, { recursive: true });
    const dest = uniqueDownloadPath(dir, safe);
    writeFileSync(dest, rendered.bytes);

    let artifact: ExportArtifact | undefined;
    if (typeof params.conversationId === "number" && params.conversationId > 0) {
      try {
        const item = recordArtifact({
          conversationId: params.conversationId,
          messageId: params.messageId ?? null,
          filePath: dest,
          workspace: dir,
          tool: "document-export",
        });
        artifact = item ?? undefined;
      } catch (e) {
        // 登记失败不影响文件本身：用户仍能拿到下载目录里的文件。
        logEvent({
          level: "warn",
          source: "export",
          event: "export.document.artifact_failed",
          message: `产物登记失败：${e instanceof Error ? e.message : String(e)}`,
        });
      }
    }

    logEvent({
      level: rendered.fallback ? "warn" : "info",
      source: "export",
      event: rendered.fallback ? "export.document.fallback" : "export.document.ok",
      message: rendered.fallback
        ? `PDF 引擎不可用，已降级导出 HTML：${dest}`
        : `导出 ${rendered.extension.toUpperCase()} 成功：${dest}`,
    });

    return {
      ok: true,
      path: dest,
      ...(artifact ? { artifactId: artifact.id, artifact } : {}),
      ...(rendered.fallback ? { fallback: true } : {}),
    };
  } catch (e) {
    const error = e instanceof Error ? e.message : String(e);
    logEvent({
      level: "error",
      source: "export",
      event: "export.document.write_failed",
      message: `文档写盘失败：${error}`,
    });
    return { ok: false, error };
  }
}
