/**
 * 翻译分块token预算自适应 — 规则模型
 *
 * 替代 translate.ts 的固定 CHUNK_TOKEN_BUDGET = 1800。
 *
 * 单块 token 预算。本地模型上下文小（4096）→ 保持保守；
 * 云端模型上下文大 → 提高预算（减少分块数与调用次数）；
 * Google 免费接口 → 保持保守（~5000 字符限制）。
 *
 * 返回整数，钳位 [800, 4000]。
 * 纯函数（每次翻译调用一次，无需缓存）。
 */

/** 默认token预算（向后兼容的基线）。 */
export const DEFAULT_CHUNK_TOKEN_BUDGET = 1800;

/**
 * 获取自适应翻译分块token预算。
 *
 * @param engine 翻译引擎（"model" | "google"）
 * @param serverMode 服务器模式（"local" | "remote" | …）
 * @param textLength 待翻译文本长度
 */
export function getChunkTokenBudget(
  engine: "model" | "google",
  serverMode: string,
  textLength: number,
): number {
  let budget = DEFAULT_CHUNK_TOKEN_BUDGET;

  if (engine === "model" && serverMode !== "local") {
    budget = Math.max(budget, 3000);
  }

  if (textLength > 50_000 && engine === "model" && serverMode !== "local") {
    budget = Math.max(budget, 3500);
  }

  return Math.max(800, Math.min(4000, Math.round(budget)));
}
