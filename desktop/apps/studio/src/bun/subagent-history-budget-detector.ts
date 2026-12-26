/**
 * 模型106-107：子代理历史上下文预算检测器（配对规则模型）
 *
 * 替代 agent.ts buildSubagentHistoryContext 的固定 MAX_ITEMS=5 + MAX_CHARS_PER_ITEM=500。
 *
 * 两个参数配对决定子代理拿到多少历史上下文：
 * - 事件少 → 少条数、每条长（珍贵上下文，展示完整）
 * - 事件多 → 多条数、每条短（广度优先，快速扫览）
 * - 事件很多 → 封顶条数、每条更短（避免上下文膨胀）
 */

const DEFAULT_ITEMS = 5;
const DEFAULT_CHARS = 500;

export function detectSubagentHistoryBudget(recentEventCount: number): {
  maxItems: number;
  maxCharsPerItem: number;
} {
  if (recentEventCount <= 3) return { maxItems: DEFAULT_ITEMS, maxCharsPerItem: 800 };
  if (recentEventCount <= 10) return { maxItems: DEFAULT_ITEMS, maxCharsPerItem: DEFAULT_CHARS };
  if (recentEventCount <= 20) return { maxItems: 8, maxCharsPerItem: 400 };
  return { maxItems: 10, maxCharsPerItem: 300 };
}
