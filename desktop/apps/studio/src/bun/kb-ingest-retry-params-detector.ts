/**
 * KB 摄取重试参数自适应 — 规则模型
 *
 * 替代 kb-ingest.ts 的固定 MAX_ATTEMPTS=3 / RETRY_BASE_MS=2_000 / RETRY_MAX_MS=60_000。
 *
 * 核心思路：知识库摄取作业失败后的重试策略。不同失败率下最优值不同：
 * - 失败率高 → 多给机会（MAX_ATTEMPTS 大）+ 更长退避（BASE 大）
 * - 失败率低 → 快速放弃（MAX_ATTEMPTS 小）
 *
 * 纯函数（每次入队/重试调用一次，无需缓存）。
 */

/** 默认值（向后兼容的基线）。 */
export const DEFAULT_MAX_ATTEMPTS = 3;
export const DEFAULT_RETRY_BASE_MS = 2_000;
export const DEFAULT_RETRY_MAX_MS = 60_000;

/** 钳位区间。 */
const MIN_ATTEMPTS = 1;
const MAX_ATTEMPTS_CAP = 6;
const MIN_BASE = 500;
const MAX_BASE = 10_000;
const MIN_MAX_MS = 10_000;
const MAX_MAX_MS = 300_000;

export interface KbIngestRetryParams {
  maxAttempts: number;
  retryBaseMs: number;
  retryMaxMs: number;
}

/**
 * 获取自适应 KB 摄取重试参数。
 *
 * @param totalJobs 总作业数
 * @param failedJobs 失败作业数
 */
export function getKbIngestRetryParams(totalJobs: number, failedJobs: number): KbIngestRetryParams {
  let maxAttempts = DEFAULT_MAX_ATTEMPTS;
  let retryBaseMs = DEFAULT_RETRY_BASE_MS;
  let retryMaxMs = DEFAULT_RETRY_MAX_MS;

  const failureRate = totalJobs > 0 ? failedJobs / totalJobs : 0;

  // 失败率高（>30%）→ 多给机会 + 更长退避
  if (failureRate > 0.3) {
    maxAttempts = 5;
    retryBaseMs = 3_000;
  }
  // 失败率低（<5%）→ 快速放弃
  if (failureRate < 0.05 && totalJobs > 10) {
    maxAttempts = 2;
  }

  // 钳位
  maxAttempts = Math.min(MAX_ATTEMPTS_CAP, Math.max(MIN_ATTEMPTS, Math.round(maxAttempts)));
  retryBaseMs = Math.min(MAX_BASE, Math.max(MIN_BASE, retryBaseMs));
  retryMaxMs = Math.min(MAX_MAX_MS, Math.max(MIN_MAX_MS, retryMaxMs));

  return { maxAttempts, retryBaseMs, retryMaxMs };
}
