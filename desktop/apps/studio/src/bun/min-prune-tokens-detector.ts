/**
 * 压缩修剪最低 token 数自适应 — 规则模型
 *
 * 替代 agent-compaction.ts 的固定 MIN_PRUNE_TOKENS=200。
 *
 * 核心思路：「按路径复用」工具结果替换的最低省 token 数。省下的量不到这个值就不值得动手
 * （占位文本自己也要花 token）。不同上下文规模下最优值不同：
 * - 消息多 / 总 token 多 → 门槛高（大窗口里 200 不算什么）
 * - 消息少 → 门槛低（小窗口里每一点都重要）
 * - 可替换条数多 → 门槛低（多条替换有规模效应）
 *
 * 纯函数（每次压缩调用一次，无需缓存）。
 */

/** 默认值（向后兼容的基线）。 */
export const DEFAULT_MIN_PRUNE_TOKENS = 200;

/** 钳位区间。 */
const MIN_PRUNE = 50;
const MAX_PRUNE = 500;

/**
 * 获取自适应最低修剪 token 数。
 *
 * @param messageCount 消息总数
 * @param replaceCount 可替换的条数（replaceAt.size）
 * @param totalTokens 消息总 token 数（压缩前）
 */
export function getMinPruneTokens(
  messageCount: number,
  replaceCount: number,
  totalTokens: number,
): number {
  let minPruneTokens = DEFAULT_MIN_PRUNE_TOKENS;

  // 消息很多（>50）→ 门槛高（大窗口里占位文本占比小）
  if (messageCount > 50) {
    minPruneTokens = 300;
  }
  // 消息很少（<10）→ 门槛低（小窗口里每一点都重要）
  if (messageCount < 10) {
    minPruneTokens = 100;
  }
  // 可替换条数多（>5）→ 门槛低（多条替换有规模效应）
  if (replaceCount > 5) {
    minPruneTokens = Math.min(minPruneTokens, 150);
  }
  // 总 token 多（>8000）→ 门槛高（大上下文里 200 不算什么）
  if (totalTokens > 8000) {
    minPruneTokens = Math.max(minPruneTokens, 300);
  }

  // 钳位
  return Math.min(MAX_PRUNE, Math.max(MIN_PRUNE, Math.round(minPruneTokens)));
}
