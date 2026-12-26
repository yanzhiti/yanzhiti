/**
 * MoA 停滞判定参数自适应 — 规则模型
 *
 * 替代 agent-moa-rail.ts 的固定 STAGNATION_EPSILON=0.01 / TRAJECTORY_WINDOW=10 / ADVICE_MAX_CHARS=600。
 *
 * 核心思路：MoA 进度验证器在 ReAct 循环中判定停滞、咨询参考模型。不同阶段与预算下最优值不同：
 * - 停滞容差：早期小（严格判定），后期大（避免小波动触发不必要的参考调用）
 * - 轨迹窗口：步数多时大（需要更多上下文），步数少时小（不需要太多）
 * - 建议截断：参考调用剩余多时长（详细建议），剩余少时短（节省预算）
 *
 * 纯函数（每次评分调用一次，无需缓存）。
 */

/** 默认值（向后兼容的基线）。 */
export const DEFAULT_STAGNATION_EPSILON = 0.01;
export const DEFAULT_TRAJECTORY_WINDOW = 10;
export const DEFAULT_ADVICE_MAX_CHARS = 600;

/** 钳位区间。 */
const MIN_EPSILON = 0.001;
const MAX_EPSILON = 0.05;
const MIN_WINDOW = 3;
const MAX_WINDOW = 20;
const MIN_ADVICE = 200;
const MAX_ADVICE = 1200;

export interface MoaStagnationParams {
  stagnationEpsilon: number;
  trajectoryWindow: number;
  adviceMaxChars: number;
}

/**
 * 获取自适应 MoA 停滞判定参数。
 *
 * @param stepCount 当前步数（state.steps）
 * @param referenceCallsUsed 已用参考调用次数（state.referenceCalls）
 * @param referenceCallsMax 参考调用预算上限（moaMaxReferenceCalls()）
 */
export function getMoaStagnationParams(
  stepCount: number,
  referenceCallsUsed: number,
  referenceCallsMax: number,
): MoaStagnationParams {
  let stagnationEpsilon = DEFAULT_STAGNATION_EPSILON;
  let trajectoryWindow = DEFAULT_TRAJECTORY_WINDOW;
  let adviceMaxChars = DEFAULT_ADVICE_MAX_CHARS;

  // —— 停滞容差 ——
  // 步数多（>20）→ 容差大（后期小波动不该触发参考调用）
  if (stepCount > 20) {
    stagnationEpsilon = 0.02;
  }
  // 步数少（<5）→ 容差小（早期严格判定停滞）
  if (stepCount < 5) {
    stagnationEpsilon = 0.005;
  }
  // 参考调用已用多（>2）→ 容差大（已经多次停滞，避免频繁触发）
  if (referenceCallsUsed > 2) {
    stagnationEpsilon = Math.max(stagnationEpsilon, 0.02);
  }

  // —— 轨迹窗口 ——
  // 步数多（>30）→ 窗口大（后期需要更多上下文）
  if (stepCount > 30) {
    trajectoryWindow = 15;
  }
  // 步数少（<10）→ 窗口小（早期不需要太多）
  if (stepCount < 10) {
    trajectoryWindow = 5;
  }

  // —— 建议截断 ——
  const referenceCallsRemaining = referenceCallsMax - referenceCallsUsed;
  // 参考调用剩余少（<=1）→ 截断短（节省预算）
  if (referenceCallsRemaining <= 1) {
    adviceMaxChars = 400;
  }
  // 参考调用剩余多（>=3）→ 截断长（可以给更详细的建议）
  if (referenceCallsRemaining >= 3) {
    adviceMaxChars = 800;
  }

  // 钳位
  stagnationEpsilon = Math.min(MAX_EPSILON, Math.max(MIN_EPSILON, stagnationEpsilon));
  trajectoryWindow = Math.min(MAX_WINDOW, Math.max(MIN_WINDOW, Math.round(trajectoryWindow)));
  adviceMaxChars = Math.min(MAX_ADVICE, Math.max(MIN_ADVICE, Math.round(adviceMaxChars)));

  return { stagnationEpsilon, trajectoryWindow, adviceMaxChars };
}
