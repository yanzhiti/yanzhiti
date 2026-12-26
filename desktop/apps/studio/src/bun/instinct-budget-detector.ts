/**
 * 模型90-91：本能块注入预算自适应（配对常量）。
 *
 * 原固定 INSTINCT_MAX_ITEMS=8 + INSTINCT_BUDGET_CHARS=600 一视同仁。
 * 但本能块与常驻记忆块共享提示区，预算应随活跃记忆数伸缩：
 * - 活跃记忆多 → 提示区拥挤，压缩本能块给常驻记忆让路
 * - 活跃记忆少 → 空间充裕，放大本能块让更多稳定偏好露面
 *
 * 规则：10-25 条活跃记忆时保持默认；超出/低于按档调整。夹紧 [3,16] 条 / [200,1200] 字符。
 */
export interface InstinctBudgetFeatures {
  /** 活跃记忆条数（不含已过期）。 */
  activeMemoryCount: number;
}

const DEFAULT_MAX_ITEMS = 8;
const DEFAULT_BUDGET_CHARS = 600;
const MIN_ITEMS = 3;
const MAX_ITEMS = 16;
const MIN_CHARS = 200;
const MAX_CHARS = 1200;

export function detectInstinctBudget(features: InstinctBudgetFeatures): {
  maxItems: number;
  budgetChars: number;
} {
  let maxItems = DEFAULT_MAX_ITEMS;
  let budgetChars = DEFAULT_BUDGET_CHARS;

  if (features.activeMemoryCount > 50) {
    maxItems -= 3;
    budgetChars -= 200;
  } else if (features.activeMemoryCount > 25) {
    maxItems -= 1;
    budgetChars -= 100;
  } else if (features.activeMemoryCount < 10) {
    maxItems += 4;
    budgetChars += 300;
  }

  return {
    maxItems: Math.max(MIN_ITEMS, Math.min(MAX_ITEMS, maxItems)),
    budgetChars: Math.max(MIN_CHARS, Math.min(MAX_CHARS, budgetChars)),
  };
}
