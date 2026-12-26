/**
 * 多页 OCR 结果的致命错误判定（纯函数）。
 *
 * 单页识别失败只应记录在该页的 error 里、继续识别其余页；只有**一页都没识别出文本**
 * 时才算整篇失败。历史上循环里写的是 `if (!pages[0]?.error) throw`，导致首页成功时
 * 任何后续页失败都会抛掉整篇结果（包括已经识别好的首页），与紧随其后的 `continue`
 * 意图完全相反。
 */

export interface OcrPageLike {
  text?: string;
  error?: string;
}

/** 返回整篇失败的错误信息；null 表示至少有一页识别出了文本，可以继续。 */
export function ocrFatalError(pages: readonly OcrPageLike[]): string | null {
  if (pages.some((p) => (p.text ?? "").trim())) return null;
  return pages.find((p) => p.error)?.error || "识别结果为空";
}
