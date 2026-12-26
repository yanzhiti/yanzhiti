/**
 * 提示自进化参数自适应 — 规则模型
 *
 * 替代 agent-prompt-evo.ts 的固定 AB_TEST_TASKS=5 / WIN_THRESHOLD=5 / MAX_HISTORY=5。
 *
 * 核心思路：提示自进化引擎的 A/B 测试任务数、候选胜出阈值、保留历史版本数。
 * 不同进化阶段下最优值不同：
 * - 历史版本多 → 更多测试任务（更可靠）+ 保留更多历史
 * - 历史版本少 → 更少测试任务（节省调用）
 * - 变异次数多 → 更低胜出阈值（更敏感，小幅提升也接受）
 * - 变异次数少 → 更高胜出阈值（保守，避免误采纳）
 *
 * 纯函数（每次进化调用一次，无需缓存）。
 */

/** 默认值（向后兼容的基线）。 */
export const DEFAULT_AB_TEST_TASKS = 5;
export const DEFAULT_WIN_THRESHOLD = 5;
export const DEFAULT_MAX_HISTORY = 5;

/** 钳位区间。 */
const MIN_TASKS = 2;
const MAX_TASKS = 10;
const MIN_WIN = 1;
const MAX_WIN = 15;
const MIN_HISTORY = 3;
const MAX_HISTORY = 20;

export interface PromptEvoParams {
  abTestTasks: number;
  winThreshold: number;
  maxHistory: number;
}

/**
 * 获取自适应提示自进化参数。
 *
 * @param totalVersions 历史版本总数
 * @param totalMutations 变异次数（非默认版本数）
 */
export function getPromptEvoParams(totalVersions: number, totalMutations: number): PromptEvoParams {
  let abTestTasks = DEFAULT_AB_TEST_TASKS;
  let winThreshold = DEFAULT_WIN_THRESHOLD;
  let maxHistory = DEFAULT_MAX_HISTORY;

  // 历史版本多（>20）→ 更多测试任务（更可靠）
  if (totalVersions > 20) {
    abTestTasks = 8;
  }
  // 历史版本少（<5）→ 更少测试任务（节省调用）
  if (totalVersions < 5) {
    abTestTasks = 3;
  }

  // 变异次数多（>10）→ 更低胜出阈值（更敏感，小幅提升也接受）
  if (totalMutations > 10) {
    winThreshold = 3;
  }
  // 变异次数少（<3）→ 更高胜出阈值（保守，避免误采纳）
  if (totalMutations < 3) {
    winThreshold = 8;
  }

  // 历史版本多（>20）→ 保留更多历史
  if (totalVersions > 20) {
    maxHistory = 10;
  }

  // 钳位
  abTestTasks = Math.min(MAX_TASKS, Math.max(MIN_TASKS, Math.round(abTestTasks)));
  winThreshold = Math.min(MAX_WIN, Math.max(MIN_WIN, Math.round(winThreshold)));
  maxHistory = Math.min(MAX_HISTORY, Math.max(MIN_HISTORY, Math.round(maxHistory)));

  return { abTestTasks, winThreshold, maxHistory };
}
