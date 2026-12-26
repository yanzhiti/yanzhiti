/**
 * 前端导出服务：消息条 / 会话导出 / MD 编辑器共用的唯一入口。
 *
 * 负责：选区优先 → 用界面同款渲染器生成 HTML 片段 → 调 exportMarkdownDocument RPC
 * → 把产物塞进 store 并自动打开右侧预览。UI 只管按钮状态与提示文案。
 */
import { rpcClient } from "@lib/rpc";
import { useAgentStore } from "@stores/agent";
import { t } from "@stores/ui-lang";
import type {
  ExportDocumentFormat,
  ExportDocumentResult,
  ExportDocumentSource,
} from "../../shared/export-document";
import type { ArtifactItem } from "../../bun/agent-artifacts";
import { renderMarkdownToFragment, selectionFragment } from "./export-html";

export type ExportMarkdownOptions = {
  markdown: string;
  title: string;
  format: ExportDocumentFormat;
  conversationId?: number;
  messageId?: number;
  source?: ExportDocumentSource;
  /** 传了才启用「划选优先」；root 用来校验选区确实属于这条消息。 */
  selectionRoot?: Element | null;
};

export type ExportMarkdownOutcome = ExportDocumentResult & {
  /** 本次导出用的是选中片段还是全文。 */
  selection: boolean;
};

export function exportFormatLabelKey(format: ExportDocumentFormat): string {
  return `md.format.${format}`;
}

/**
 * 从 Markdown 里取一个像样的文档标题：第一个非空、非分隔线的标题/首句。
 * 用它当文件名与 HTML <title>，比「导出-1」有意义得多。
 */
export function titleFromMarkdown(markdown: string, fallback = "YANZHITI"): string {
  for (const line of markdown.split("\n")) {
    const cleaned = line
      .trim()
      .replace(/^#{1,6}\s+/, "")
      .replace(/^>\s*/, "")
      .replace(/^[-*+]\s+/, "")
      .replace(/[*_`]/g, "")
      .trim();
    if (!cleaned || /^[-=|:\s]{3,}$/.test(cleaned) || /^```/.test(cleaned)) continue;
    return cleaned.slice(0, 60);
  }
  return fallback;
}

/** 导出成功后把产物推到右侧面板（对齐 WorkBuddy「结果可验收」的交付方式）。 */
function revealArtifact(result: ExportDocumentResult): void {
  if (!result.ok || !result.artifact) return;
  const store = useAgentStore.getState();
  store.appendArtifact(result.artifact as unknown as ArtifactItem);
  store.setPanelOpen(true);
  store.setPreview({ source: "artifact", artifactId: result.artifact.id });
}

export async function exportMarkdownDocument(
  options: ExportMarkdownOptions,
): Promise<ExportMarkdownOutcome> {
  let html = "";
  let selection = false;
  try {
    if (options.selectionRoot !== undefined) {
      const picked = selectionFragment(options.selectionRoot);
      if (picked) {
        html = picked.html;
        selection = true;
      }
    }
    if (!html) html = await renderMarkdownToFragment(options.markdown);
    if (!html.trim()) {
      return { ok: false, error: t("chat.export.empty"), selection };
    }
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e), selection };
  }

  try {
    const result = await rpcClient.exportMarkdownDocument({
      html,
      title: options.title,
      format: options.format,
      ...(options.conversationId != null ? { conversationId: options.conversationId } : {}),
      ...(options.messageId != null ? { messageId: options.messageId } : {}),
      source: selection ? "selection" : (options.source ?? "message"),
    });
    if (result.ok) revealArtifact(result);
    return { ...result, selection };
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e), selection };
  }
}

/** 统一的失败提示：把原因钉在输入区上方的错误条（不会被自动淡掉）。 */
export function reportExportFailure(outcome: ExportMarkdownOutcome): void {
  if (outcome.ok) return;
  useAgentStore.getState().setRunError(t("chat.export.failed", { error: outcome.error ?? "" }));
}
