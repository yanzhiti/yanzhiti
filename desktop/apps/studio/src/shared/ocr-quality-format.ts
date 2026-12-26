/**
 * OCR 质检结论的前端视图与解析。
 *
 * 结论在 bun 侧以 OcrQuality JSON 字符串落库（documents.ocr_quality / pages.ocr_quality），
 * RPC 原样透传字符串；前端统一从这里解析，避免每个组件各写一份 try/JSON.parse。
 * 字段与 bun/ocr-quality-gate.ts 的 OcrQuality 对齐（仅取展示所需子集）。
 */
export type OcrQualityView = {
  enabled: boolean;
  evaluated: boolean;
  score: number;
  confidence: number;
  accept: boolean;
  needsReview: boolean;
  error?: string;
};

/** 解析质检结论 JSON；空值 / 非法内容 / 结构不符一律返回 null（调用方不渲染徽标）。 */
export function parseOcrQuality(json: string | null | undefined): OcrQualityView | null {
  if (!json) return null;
  try {
    const v = JSON.parse(json) as Partial<OcrQualityView> | null;
    if (!v || typeof v !== "object") return null;
    if (typeof v.evaluated !== "boolean" || typeof v.confidence !== "number") return null;
    return {
      enabled: v.enabled === true,
      evaluated: v.evaluated,
      score: typeof v.score === "number" ? v.score : 0,
      confidence: v.confidence,
      accept: v.accept === true,
      needsReview: v.needsReview === true,
      error: typeof v.error === "string" ? v.error : undefined,
    };
  } catch {
    return null;
  }
}

/** 置信度展示口径：0.83 → "83%"。 */
export function formatOcrConfidence(confidence: number): string {
  return `${Math.round(Math.min(1, Math.max(0, confidence)) * 100)}%`;
}
